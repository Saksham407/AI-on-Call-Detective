from datetime import date
import json
import sys
import time

from psycopg.types.json import Jsonb

from app.client import CarrierClient
from app.config import (
    admin_database_dsn,
    artifacts_dir,
    carrier_api_base_url,
    carrier_api_token,
    database_dsn,
    get_config,
    secret_values,
    signals_file,
    sql_dir,
)
from app.db import connect
from app.health import check_carrier_api, check_postgres, record_service_health
from app.logging_setup import JsonLogger
from app.monitor_core import compute_operational_signals, compute_signals
from app.transforms import apply_schema
from app.util import duration_ms, iso_z, new_run_id, utc_now


def _load_operational_context(conn, config):
    latency_cfg = config.get("monitor", {}).get("operational", {}).get("latency", {})
    baseline_samples = int(latency_cfg.get("baseline_samples", 5))
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT run_id, status, started_at, finished_at, duration_ms,
                   rows_loaded_shipments, error_message
            FROM ops.pipeline_runs
            WHERE pipeline_name = 'ingestion'
            ORDER BY started_at DESC
            LIMIT 1
            """
        )
        latest_row = cur.fetchone()
        if not latest_row:
            cur.execute(
                """
                SELECT MAX(finished_at)
                FROM ops.pipeline_runs
                WHERE pipeline_name = 'ingestion' AND status = 'succeeded'
                """
            )
            success_row = cur.fetchone()
            return {
                "latest_ingestion_run": {},
                "latest_successful_run_at": iso_z(success_row[0])
                if success_row and success_row[0]
                else None,
                "prior_success_durations_ms": [],
                "failed_quality_metrics": [],
                "retry_events": 0,
            }
        run_id, status, started_at, finished_at, run_duration, rows_loaded, error_message = latest_row
        cur.execute(
            """
            SELECT MAX(finished_at)
            FROM ops.pipeline_runs
            WHERE pipeline_name = 'ingestion' AND status = 'succeeded'
            """
        )
        success_row = cur.fetchone()
        latest_successful_run_at = (
            iso_z(success_row[0]) if success_row and success_row[0] else None
        )
        cur.execute(
            """
            SELECT duration_ms
            FROM ops.pipeline_runs
            WHERE pipeline_name = 'ingestion'
              AND status = 'succeeded'
              AND run_id <> %s
              AND duration_ms IS NOT NULL
            ORDER BY started_at DESC
            LIMIT %s
            """,
            (run_id, baseline_samples),
        )
        prior_durations = [float(row[0]) for row in cur.fetchall()]
        cur.execute(
            """
            SELECT metric_name, metric_value, threshold
            FROM ops.data_quality_metrics
            WHERE run_id = %s AND passed = false
            ORDER BY metric_name
            """,
            (run_id,),
        )
        failed_metrics = [
            {
                "metric_name": row[0],
                "metric_value": float(row[1]) if row[1] is not None else None,
                "threshold": float(row[2]) if row[2] is not None else None,
            }
            for row in cur.fetchall()
        ]
        cur.execute(
            """
            SELECT count(*)
            FROM ops.pipeline_logs
            WHERE run_id = %s AND event = 'carrier_api_retry'
            """,
            (run_id,),
        )
        retry_events = int(cur.fetchone()[0])
    return {
        "latest_ingestion_run": {
            "run_id": run_id,
            "status": status,
            "started_at": iso_z(started_at) if started_at else None,
            "finished_at": iso_z(finished_at) if finished_at else None,
            "duration_ms": float(run_duration) if run_duration is not None else None,
            "rows_loaded_shipments": rows_loaded,
            "error_message": error_message,
        },
        "latest_successful_run_at": latest_successful_run_at,
        "prior_success_durations_ms": prior_durations,
        "failed_quality_metrics": failed_metrics,
        "retry_events": retry_events,
    }


def run_monitor(config=None):
    config = config or get_config()
    run_id = new_run_id("mon")
    started = utc_now()
    started_perf = time.perf_counter()
    logger = JsonLogger("monitor", run_id, secret_values(config), stream=sys.stderr)
    conn = None
    try:
        dsn = database_dsn(config)
        conn = connect(dsn, config.get("database", {}).get("statement_timeout_ms"))
        admin_conn = connect(
            admin_database_dsn(config), config.get("database", {}).get("statement_timeout_ms")
        )
        try:
            apply_schema(admin_conn, sql_dir(config))
        finally:
            admin_conn.close()
        version = config.get("pipeline", {}).get("version", "unknown")
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ops.pipeline_runs
                  (run_id, pipeline_name, status, started_at, config_version, seed)
                VALUES (%s, %s, %s, %s::timestamptz, %s, %s)
                """,
                (
                    run_id,
                    "monitor",
                    "running",
                    iso_z(started),
                    version,
                    int(config.get("synthetic", {}).get("seed", 0)),
                ),
            )
        conn.commit()
        logger.info(
            "monitor_started",
            "starting baseline and operational evaluation",
            {"weekday_aware": config.get("monitor", {}).get("weekday_aware", True)},
        )

        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    summary_date,
                    carrier,
                    service_level,
                    total_shipments,
                    on_time_rate,
                    exception_rate,
                    avg_delivery_hours,
                    p90_delivery_hours
                FROM marts.daily_delivery_summary
                ORDER BY summary_date, carrier, service_level
                """
            )
            rows = cur.fetchall()
        summary_rows = [
            {
                "summary_date": row[0],
                "carrier": row[1],
                "service_level": row[2],
                "total_shipments": row[3],
                "on_time_rate": row[4],
                "exception_rate": row[5],
                "avg_delivery_hours": row[6],
                "p90_delivery_hours": row[7],
            }
            for row in rows
        ]

        emitted_at = iso_z()
        volume_result = compute_signals(config, summary_rows, emitted_at=emitted_at)
        ops_context = _load_operational_context(conn, config)
        operational_result = compute_operational_signals(
            config, ops_context, emitted_at=emitted_at
        )
        signals = volume_result["signals"] + operational_result["signals"]
        signals.sort(key=lambda item: (item["name"], item["id"]))

        target = signals_file(config)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as handle:
            for signal in signals:
                handle.write(json.dumps(signal, sort_keys=True) + "\n")

        for signal in signals:
            sys.stdout.write(json.dumps(signal, sort_keys=True) + "\n")
        sys.stdout.flush()

        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE ops.monitor_signals")
            for signal in signals:
                labels = signal["labels"]
                attributes = signal["attributes"]
                baseline = attributes.get("baseline", {})
                deviation = attributes.get("deviation", {})
                summary_date_value = labels.get("summary_date")
                cur.execute(
                    """
                    INSERT INTO ops.monitor_signals (
                        signal_id, run_id, emitted_at, metric_name, service,
                        summary_date, carrier, service_level, value,
                        baseline_median, z_score, threshold, severity, signal
                    )
                    VALUES (
                        %s, %s, %s::timestamptz, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s, %s
                    )
                    ON CONFLICT (signal_id) DO UPDATE SET
                        run_id = EXCLUDED.run_id,
                        emitted_at = EXCLUDED.emitted_at,
                        metric_name = EXCLUDED.metric_name,
                        service = EXCLUDED.service,
                        summary_date = EXCLUDED.summary_date,
                        carrier = EXCLUDED.carrier,
                        service_level = EXCLUDED.service_level,
                        value = EXCLUDED.value,
                        baseline_median = EXCLUDED.baseline_median,
                        z_score = EXCLUDED.z_score,
                        threshold = EXCLUDED.threshold,
                        severity = EXCLUDED.severity,
                        signal = EXCLUDED.signal
                    """,
                    (
                        signal["id"],
                        run_id,
                        signal["ingested_at"],
                        signal["name"],
                        signal["service"],
                        date.fromisoformat(summary_date_value) if summary_date_value else None,
                        labels.get("carrier"),
                        labels.get("service_level"),
                        signal["value"],
                        baseline.get("median"),
                        deviation.get("z_score"),
                        deviation.get("threshold_abs"),
                        attributes.get("severity"),
                        Jsonb(signal),
                    ),
                )
        elapsed = duration_ms(started_perf)
        record_service_health(
            conn,
            run_id,
            "monitor",
            "healthy",
            elapsed,
            {
                "weekday_aware": config.get("monitor", {}).get("weekday_aware", True),
                "signals_emitted": len(signals),
                "volume_signals": volume_result["signals_emitted"],
                "operational_signals": operational_result["signals_emitted"],
                "evaluated_points": volume_result["evaluated_points"],
                "evaluation_dates": volume_result["evaluation_dates"],
            },
        )
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE ops.pipeline_runs
                SET status = %s,
                    finished_at = %s::timestamptz,
                    duration_ms = %s,
                    summary_rows = %s,
                    signals_emitted = %s,
                    details = %s
                WHERE run_id = %s
                """,
                (
                    "succeeded",
                    iso_z(),
                    elapsed,
                    len(summary_rows),
                    len(signals),
                    Jsonb(
                        {
                            "weekday_aware": config.get("monitor", {}).get("weekday_aware", True),
                            "evaluated_points": volume_result["evaluated_points"],
                            "skipped_low_baseline": volume_result["skipped_low_baseline"],
                            "skipped_small_volume": volume_result["skipped_small_volume"],
                            "evaluation_dates": volume_result["evaluation_dates"],
                            "volume_signals": volume_result["signals_emitted"],
                            "operational_signals": operational_result["signals_emitted"],
                            "signal_ids": [signal["id"] for signal in signals],
                        }
                    ),
                    run_id,
                ),
            )
        conn.commit()
        logger.info(
            "monitor_completed",
            "baseline and operational evaluation complete",
            {
                "signals_emitted": len(signals),
                "volume_signals": volume_result["signals_emitted"],
                "operational_signals": operational_result["signals_emitted"],
                "evaluated_points": volume_result["evaluated_points"],
                "skipped_low_baseline": volume_result["skipped_low_baseline"],
                "skipped_small_volume": volume_result["skipped_small_volume"],
                "evaluation_dates": volume_result["evaluation_dates"],
                "signals": [
                    {
                        "id": signal["id"],
                        "name": signal["name"],
                        "severity": signal["attributes"]["severity"],
                        "value": signal["value"],
                        "labels": signal["labels"],
                    }
                    for signal in signals
                ],
            },
        )
        logger.persist(conn)
        return {
            "run_id": run_id,
            "signals_emitted": len(signals),
            "volume_signals": volume_result["signals_emitted"],
            "operational_signals": operational_result["signals_emitted"],
            "evaluated_points": volume_result["evaluated_points"],
            "signals": signals,
        }
    except Exception as exc:
        logger.error(
            "monitor_failed",
            f"monitor failed: {type(exc).__name__}",
            {"error_type": type(exc).__name__, "error": str(exc)},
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
                        ("failed", iso_z(), duration_ms(started_perf), str(exc)[:1000], run_id),
                    )
                record_service_health(
                    conn,
                    run_id,
                    "monitor",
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
    run_monitor()
