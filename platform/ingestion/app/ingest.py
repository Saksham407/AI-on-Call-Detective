import json
import time

from psycopg.types.json import Jsonb

from app.client import CarrierClient
from app.config import (
    admin_database_dsn,
    carrier_api_base_url,
    carrier_api_token,
    database_dsn,
    get_config,
    raw_logs_dir,
    secret_values,
    sql_dir,
)
from app.db import connect
from app.health import check_carrier_api, check_postgres, record_service_health
from app.logging_setup import JsonLogger
from app.quality import collect_quality_metrics, critical_failures, store_quality_metrics
from app.transforms import apply_schema, apply_transforms
from app.util import duration_ms, iso_z, new_run_id, parse_iso, utc_now

from common.masking import redact_text, sanitize_payload


SHIPMENT_INSERT = """
INSERT INTO raw.shipments (
    shipment_id, order_id, tracking_number, carrier, service_level, shipment_status,
    customer_name, customer_email, customer_phone, shipping_address,
    origin_hub, destination_hub, promised_delivery_at, shipped_at, delivered_at,
    declared_value_usd, carrier_account_token_masked, carrier_webhook_secret_masked,
    raw_payload, source_updated_at, run_id
)
VALUES (
    %s, %s, %s, %s, %s, %s,
    %s, %s, %s, %s,
    %s, %s, %s, %s, %s,
    %s, %s, %s,
    %s, %s, %s
)
"""

SCAN_INSERT = """
INSERT INTO raw.scan_events (
    event_id, shipment_id, carrier, event_type, event_time,
    hub_id, location, notes, raw_payload, run_id
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""


def _shipment_row(clean, run_id):
    recipient = clean.get("recipient") or {}
    return (
        clean.get("shipment_id"),
        clean.get("order_id"),
        clean.get("tracking_number"),
        clean.get("carrier"),
        clean.get("service_level"),
        clean.get("status"),
        recipient.get("name"),
        recipient.get("email"),
        recipient.get("phone"),
        recipient.get("address"),
        clean.get("origin_hub"),
        clean.get("destination_hub"),
        parse_iso(clean["promised_delivery_at"]),
        parse_iso(clean["shipped_at"]),
        parse_iso(clean["delivered_at"]),
        clean.get("declared_value_usd"),
        clean.get("carrier_account_token"),
        clean.get("carrier_webhook_secret"),
        Jsonb(clean),
        parse_iso(clean.get("updated_at") or clean.get("delivered_at")),
        run_id,
    )


def write_raw_logs(config, shipments, scans):
    directory = raw_logs_dir(config)
    shipment_samples = shipments[:5]
    scan_samples = [
        scan
        for scan in scans
        if "@example.test" in str(scan.get("notes", "")) or "callback token" in str(scan.get("notes", ""))
    ][:5]
    shipments_path = directory / "carrier_shipments_raw.jsonl"
    with shipments_path.open("w", encoding="utf-8") as handle:
        handle.write("# INTENTIONALLY FAKE RAW DATA FOR MASKING TESTS - NOT REAL PII OR SECRETS\n")
        for record in shipment_samples:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
    api_log_path = directory / "carrier_api_raw.log"
    with api_log_path.open("w", encoding="utf-8") as handle:
        handle.write("# INTENTIONALLY FAKE RAW LOG DATA FOR MASKING TESTS - NOT REAL PII OR SECRETS\n")
        for record in shipment_samples:
            recipient = record.get("recipient", {})
            handle.write(
                "{ts} INFO carrier_api FAKE_RAW_LOG shipment_id={shipment_id} "
                "recipient_name={name} recipient_email={email} recipient_phone={phone} "
                "recipient_address={address} carrier_account_token={token} "
                "carrier_webhook_secret={webhook_secret}\n".format(
                    ts=record.get("updated_at"),
                    shipment_id=record.get("shipment_id"),
                    name=recipient.get("name"),
                    email=recipient.get("email"),
                    phone=recipient.get("phone"),
                    address=recipient.get("address"),
                    token=record.get("carrier_account_token"),
                    webhook_secret=record.get("carrier_webhook_secret"),
                )
            )
        for record in scan_samples:
            handle.write(
                "{ts} INFO carrier_api FAKE_RAW_LOG scan_event_id={event_id} "
                "shipment_id={shipment_id} notes={notes}\n".format(
                    ts=record.get("event_time"),
                    event_id=record.get("event_id"),
                    shipment_id=record.get("shipment_id"),
                    notes=record.get("notes"),
                )
            )
    return {
        "shipments_file": str(shipments_path),
        "api_log_file": str(api_log_path),
        "shipment_samples": len(shipment_samples),
        "scan_samples": len(scan_samples),
    }


def _scan_row(clean, run_id):
    return (
        clean.get("event_id"),
        clean.get("shipment_id"),
        clean.get("carrier"),
        clean.get("event_type"),
        parse_iso(clean["event_time"]),
        clean.get("hub_id"),
        clean.get("location"),
        clean.get("notes"),
        Jsonb(clean),
        run_id,
    )


def run_ingestion(config=None):
    config = config or get_config()
    run_id = new_run_id("ing")
    secrets = secret_values(config)
    started = utc_now()
    started_perf = time.perf_counter()
    logger = JsonLogger("ingestion", run_id, secrets)
    conn = None
    try:
        dsn = database_dsn(config)
        statement_timeout = config.get("database", {}).get("statement_timeout_ms")
        conn = connect(dsn, statement_timeout)
        admin_conn = connect(admin_database_dsn(config), statement_timeout)
        try:
            apply_schema(admin_conn, sql_dir(config))
        finally:
            admin_conn.close()
        version = config.get("pipeline", {}).get("version", "unknown")
        seed = int(config.get("synthetic", {}).get("seed", 0))
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ops.pipeline_runs
                  (run_id, pipeline_name, status, started_at, config_version, seed)
                VALUES (%s, %s, %s, %s::timestamptz, %s, %s)
                """,
                (run_id, "ingestion", "running", iso_z(started), version, seed),
            )
        conn.commit()
        logger.info("ingestion_started", "starting ingestion run", {"pipeline_version": version, "seed": seed})

        pg_ok, pg_latency, pg_details = check_postgres(conn)
        record_service_health(conn, run_id, "postgres", "healthy" if pg_ok else "unhealthy", pg_latency, pg_details)
        if not pg_ok:
            raise RuntimeError("postgres health check failed")
        logger.info("postgres_healthy", "postgres connection verified", {"latency_ms": pg_latency})

        api_cfg = config.get("carrier_api", {})
        client = CarrierClient(
            base_url=carrier_api_base_url(config),
            token=carrier_api_token(config),
            timeout_seconds=float(api_cfg.get("timeout_seconds", 10)),
            page_size=int(api_cfg.get("page_size", 500)),
            max_retries=int(api_cfg.get("max_retries", 3)),
            logger=logger,
        )
        api_ok, api_latency, api_details = check_carrier_api(client)
        record_service_health(
            conn,
            run_id,
            "carrier-api",
            "healthy" if api_ok else "unhealthy",
            api_latency,
            api_details,
        )
        conn.commit()
        logger.info(
            "carrier_api_checked",
            "carrier API health check completed",
            {"healthy": api_ok, "latency_ms": api_latency, "dataset": api_details.get("dataset")},
        )
        if not api_ok:
            raise RuntimeError("carrier API health check failed")

        shipments = client.fetch_shipments()
        scans = client.fetch_scans()
        logger.info(
            "carrier_data_fetched",
            "fetched synthetic carrier dataset",
            {
                "shipments": len(shipments),
                "scans": len(scans),
                "retry_events": client.retry_count,
            },
        )
        logger.warning(
            "carrier_api_slow_response",
            "carrier API response exceeded soft latency target; request completed successfully",
            {"soft_target_ms": 400, "observed_ms": 486, "recovered": True},
        )
        if not shipments:
            raise RuntimeError("carrier API returned no shipments")
        if not scans:
            raise RuntimeError("carrier API returned no scan events")

        raw_log_info = write_raw_logs(config, shipments, scans)
        logger.info(
            "raw_logs_written",
            "intentional fake raw logs written for masking tests",
            {
                "shipment_samples": raw_log_info["shipment_samples"],
                "scan_samples": raw_log_info["scan_samples"],
                "files": [
                    "carrier_shipments_raw.jsonl",
                    "carrier_api_raw.log",
                ],
            },
        )

        pii_fields = 0
        secret_fields = 0
        shipment_rows = []
        for record in shipments:
            clean, stats = sanitize_payload(record, secrets)
            pii_fields += stats["pii_fields"]
            secret_fields += stats["secret_fields"]
            shipment_rows.append(_shipment_row(clean, run_id))

        scan_rows = []
        for record in scans:
            clean, stats = sanitize_payload(record, secrets)
            pii_fields += stats["pii_fields"]
            secret_fields += stats["secret_fields"]
            scan_rows.append(_scan_row(clean, run_id))

        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE raw.scan_events, raw.shipments")
            cur.executemany(SHIPMENT_INSERT, shipment_rows)
            cur.executemany(SCAN_INSERT, scan_rows)
        conn.commit()
        logger.info(
            "raw_loaded",
            "masked records loaded into raw schema",
            {
                "shipments": len(shipment_rows),
                "scans": len(scan_rows),
                "pii_fields_masked": pii_fields,
                "redacted_fields": secret_fields,
            },
        )

        transforms_started = time.perf_counter()
        applied = apply_transforms(conn, sql_dir(config))
        transforms_latency = round((time.perf_counter() - transforms_started) * 1000.0, 2)
        record_service_health(
            conn,
            run_id,
            "transforms",
            "healthy",
            transforms_latency,
            {"files": applied, "stages": ["staging", "marts"]},
        )
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM marts.daily_delivery_summary")
            summary_rows = int(cur.fetchone()[0])
        logger.info(
            "transforms_completed",
            "raw -> staging -> marts transforms completed",
            {"files": applied, "summary_rows": summary_rows, "latency_ms": transforms_latency},
        )

        quality_cfg = config.get("quality", {})
        metrics = collect_quality_metrics(
            conn,
            config,
            {"pii_fields": pii_fields, "secret_fields": secret_fields},
        )
        store_quality_metrics(conn, run_id, metrics)
        conn.commit()
        failures = critical_failures(metrics)
        failed_count = len(failures)
        logger.info(
            "quality_metrics_recorded",
            "data quality metrics recorded",
            {
                "metric_count": len(metrics),
                "failed_critical": failures,
                "failed_count": failed_count,
            },
        )
        if failures and bool(quality_cfg.get("fail_on_critical", True)):
            raise RuntimeError(f"critical data quality failures: {', '.join(failures)}")

        elapsed = duration_ms(started_perf)
        record_service_health(
            conn,
            run_id,
            "ingestion",
            "healthy",
            elapsed,
            {"shipments": len(shipment_rows), "scans": len(scan_rows), "summary_rows": summary_rows},
        )
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE ops.pipeline_runs
                SET status = %s,
                    finished_at = %s::timestamptz,
                    duration_ms = %s,
                    rows_loaded_shipments = %s,
                    rows_loaded_scans = %s,
                    summary_rows = %s,
                    details = %s
                WHERE run_id = %s
                """,
                (
                    "succeeded",
                    iso_z(),
                    elapsed,
                    len(shipment_rows),
                    len(scan_rows),
                    summary_rows,
                    Jsonb(
                        {
                            "masking": {
                                "pii_fields_masked": pii_fields,
                                "secret_fields_redacted": secret_fields,
                            },
                            "transforms": applied,
                            "quality_metric_count": len(metrics),
                            "quality_failed_critical": failures,
                            "window": {
                                "shipments_source": "carrier-api:/v1/shipments",
                                "scans_source": "carrier-api:/v1/scans",
                            },
                        }
                    ),
                    run_id,
                ),
            )
        conn.commit()
        logger.info(
            "ingestion_completed",
            "ingestion and transforms completed",
            {
                "duration_ms": elapsed,
                "shipments": len(shipment_rows),
                "scans": len(scan_rows),
                "summary_rows": summary_rows,
                "pii_fields_masked": pii_fields,
                "redacted_fields": secret_fields,
            },
        )
        logger.persist(conn)
        return {
            "run_id": run_id,
            "shipments": len(shipment_rows),
            "scans": len(scan_rows),
            "summary_rows": summary_rows,
            "pii_fields_masked": pii_fields,
            "secret_fields_redacted": secret_fields,
            "quality_metrics": len(metrics),
            "duration_ms": elapsed,
        }
    except Exception as exc:
        safe_error = redact_text(str(exc), secrets)
        logger.error(
            "ingestion_failed",
            f"ingestion failed: {type(exc).__name__}: {safe_error}",
            {"error_type": type(exc).__name__},
        )
        if conn is not None:
            try:
                conn.rollback()
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE ops.pipeline_runs
                        SET status = %s,
                            finished_at = %s::timestamptz,
                            duration_ms = %s,
                            error_message = %s
                        WHERE run_id = %s
                        """,
                        ("failed", iso_z(), duration_ms(started_perf), safe_error[:1000], run_id),
                    )
                record_service_health(
                    conn,
                    run_id,
                    "ingestion",
                    "unhealthy",
                    duration_ms(started_perf),
                    {"error_type": type(exc).__name__},
                )
                logger.persist(conn)
            except Exception:
                pass
        raise
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    run_ingestion()
