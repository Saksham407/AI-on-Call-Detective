import json
import os
import time

from app.config import get_config, secret_values, status_file
from app.ingest import run_ingestion
from app.monitor import run_monitor
from app.util import duration_ms, iso_z, utc_now

from common.masking import redact_object, redact_text


def write_status(config, payload):
    path = status_file(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
    tmp.replace(path)


def run_once(config):
    started_perf = time.perf_counter()
    ingestion = run_ingestion(config)
    monitor = run_monitor(config)
    payload = {
        "status": "succeeded",
        "pipeline": config.get("pipeline", {}).get("name", "logistics-incident-platform"),
        "version": config.get("pipeline", {}).get("version", "unknown"),
        "updated_at": iso_z(),
        "duration_ms": duration_ms(started_perf),
        "ingestion": {
            "run_id": ingestion["run_id"],
            "shipments": ingestion["shipments"],
            "scans": ingestion["scans"],
            "summary_rows": ingestion["summary_rows"],
            "quality_metrics": ingestion["quality_metrics"],
            "pii_fields_masked": ingestion["pii_fields_masked"],
            "secret_fields_redacted": ingestion["secret_fields_redacted"],
        },
        "monitor": {
            "run_id": monitor["run_id"],
            "signals_emitted": monitor["signals_emitted"],
            "evaluated_points": monitor["evaluated_points"],
        },
        "checks": {
            "summary_populated": ingestion["summary_rows"] > 0,
            "weekday_aware_monitor": bool(config.get("monitor", {}).get("weekday_aware", True)),
        },
    }
    write_status(config, payload)
    return payload


def main():
    config = get_config()
    interval = int(
        os.environ.get(
            "PIPELINE_REFRESH_SECONDS",
            config.get("schedule", {}).get("refresh_seconds", 0),
        )
        or 0
    )
    try:
        payload = run_once(config)
    except Exception as exc:
        secrets = secret_values(config)
        error_payload = {
            "status": "failed",
            "updated_at": iso_z(),
            "error_type": type(exc).__name__,
            "error": redact_object({"message": redact_text(str(exc), secrets)}, secrets)["message"],
        }
        write_status(config, error_payload)
        raise SystemExit(1)
    if interval > 0:
        while True:
            time.sleep(interval)
            try:
                run_once(config)
            except Exception:
                pass
    while True:
        time.sleep(60)


if __name__ == "__main__":
    main()
