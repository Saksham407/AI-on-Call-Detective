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
from app.monitor_core import compute_signals
from app.transforms import apply_schema
from app.util import duration_ms, iso_z, new_run_id, utc_now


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
        logger.info("monitor_started", "starting weekday-aware baseline evaluation", {"weekday_aware": config.get("monitor", {}).get("weekday_aware", True)})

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
        if not rows:
            raise RuntimeError("marts.daily_delivery_summary is empty; ingestion must run first")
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

        result = compute_signals(config, summary_rows, emitted_at=iso_z())
        signals = result["signals"]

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
                baseline = attributes["baseline"]
                deviation = attributes["deviation"]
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
                        date.fromisoformat(labels["summary_date"]),
                        labels["carrier"],
                        labels["service_level"],
                        signal["value"],
                        baseline["median"],
                        deviation["z_score"],
                        deviation["threshold_z"],
                        attributes["severity"],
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
                "evaluated_points": result["evaluated_points"],
                "evaluation_dates": result["evaluation_dates"],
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
                            "evaluated_points": result["evaluated_points"],
                            "skipped_low_baseline": result["skipped_low_baseline"],
                            "skipped_small_volume": result["skipped_small_volume"],
                            "evaluation_dates": result["evaluation_dates"],
                            "signal_ids": [signal["id"] for signal in signals],
                        }
                    ),
                    run_id,
                ),
            )
        conn.commit()
        logger.info(
            "monitor_completed",
            "baseline evaluation complete",
            {
                "signals_emitted": len(signals),
                "evaluated_points": result["evaluated_points"],
                "skipped_low_baseline": result["skipped_low_baseline"],
                "skipped_small_volume": result["skipped_small_volume"],
                "evaluation_dates": result["evaluation_dates"],
                "signals": [
                    {
                        "id": signal["id"],
                        "name": signal["name"],
                        "carrier": signal["labels"]["carrier"],
                        "service_level": signal["labels"]["service_level"],
                        "summary_date": signal["labels"]["summary_date"],
                        "weekday": signal["labels"]["weekday"],
                        "value": signal["value"],
                        "z_score": signal["attributes"]["deviation"]["z_score"],
                        "severity": signal["attributes"]["severity"],
                    }
                    for signal in signals
                ],
            },
        )
        logger.persist(conn)
        return {
            "run_id": run_id,
            "signals_emitted": len(signals),
            "evaluated_points": result["evaluated_points"],
            "signals": signals,
        }
    except Exception as exc:
        secrets = secret_values(config)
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
                record_service_health(conn, run_id, "monitor", "unhealthy", duration_ms(started_perf), {"error_type": type(exc).__name__})
                logger.persist(conn)
            except Exception:
                pass
        raise
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    run_monitor()
