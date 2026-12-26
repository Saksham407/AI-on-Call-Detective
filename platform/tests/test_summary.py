import copy
import json
import os
from datetime import date

import psycopg
import pytest
import requests
import yaml

from app.config import (
    database_dsn,
    get_config,
    masking_fixtures_file,
    raw_logs_dir,
    signals_file,
)
from app.monitor_core import compute_signals
from app.util import parse_iso
from common.masking import sanitize_payload
from common.synthetic import generate_dataset


@pytest.fixture(scope="module")
def config():
    return get_config()


@pytest.fixture(scope="module")
def db(config):
    with psycopg.connect(database_dsn(config)) as conn:
        yield conn


def _one(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        return cur.fetchone()


def _all(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        return cur.fetchall()


def _summarize_dataset(dataset):
    groups = {}
    exception_shipments = {
        scan["shipment_id"] for scan in dataset["scans"] if scan["event_type"] == "EXCEPTION"
    }
    for shipment in dataset["shipments"]:
        shipped = parse_iso(shipment["shipped_at"])
        delivered = parse_iso(shipment["delivered_at"])
        promised = parse_iso(shipment["promised_delivery_at"])
        key = (shipped.date().isoformat(), shipment["carrier"], shipment["service_level"])
        groups.setdefault(key, []).append(
            (
                delivered <= promised,
                (delivered - shipped).total_seconds() / 3600.0,
                shipment["shipment_id"] in exception_shipments,
            )
        )
    rows = []
    for (summary_date, carrier, service_level), values in sorted(groups.items()):
        total = len(values)
        on_time = sum(1 for is_on_time, _, _ in values if is_on_time)
        exceptions = sum(1 for _, _, has_exception in values if has_exception)
        avg_hours = sum(hours for _, hours, _ in values) / total
        rows.append(
            {
                "summary_date": summary_date,
                "carrier": carrier,
                "service_level": service_level,
                "total_shipments": total,
                "on_time_rate": round(on_time / total, 4),
                "exception_rate": round(exceptions / total, 4),
                "avg_delivery_hours": round(avg_hours, 2),
                "p90_delivery_hours": 0,
            }
        )
    return rows


def test_summary_table_is_populated_and_healthy(config, db):
    row = _one(
        db,
        """
        SELECT count(*), count(DISTINCT summary_date), count(DISTINCT carrier),
               COALESCE(sum(total_shipments), 0),
               COALESCE(sum(on_time_count), 0), COALESCE(sum(delivered_count), 0),
               COALESCE(sum(exception_count), 0),
               min(on_time_rate), max(on_time_rate),
               min(exception_rate), max(exception_rate)
        FROM marts.daily_delivery_summary
        """,
    )
    (
        row_count,
        date_count,
        carrier_count,
        shipment_total,
        on_time_total,
        delivered_total,
        exception_total,
        min_ot,
        max_ot,
        min_ex,
        max_ex,
    ) = row
    assert row_count >= config["quality"]["min_summary_rows"]
    assert date_count == config["synthetic"]["days"]
    assert carrier_count == config["quality"]["expected_carriers"]
    assert shipment_total > 1000
    assert 0 <= min_ot <= max_ot <= 1
    assert 0 <= min_ex <= max_ex <= 1
    assert on_time_total / delivered_total > 0.88
    assert exception_total / shipment_total < 0.10
    assert max_ex < 0.5

    null_summary_dates = _one(
        db, "SELECT count(*) FROM marts.daily_delivery_summary WHERE summary_date IS NULL"
    )[0]
    assert null_summary_dates == 0



def test_clean_monitor_emits_zero_signals(config, db):
    signal_count = _one(db, "SELECT count(*) FROM ops.monitor_signals")[0]
    assert signal_count == 0

    monitor_run = _one(
        db,
        """
        SELECT run_id, status, summary_rows, signals_emitted
        FROM ops.pipeline_runs
        WHERE pipeline_name = 'monitor' AND status = 'succeeded'
        ORDER BY started_at DESC
        LIMIT 1
        """,
    )
    assert monitor_run is not None
    assert monitor_run[1] == "succeeded"
    assert monitor_run[2] == _one(db, "SELECT count(*) FROM marts.daily_delivery_summary")[0]
    assert monitor_run[3] == 0

    path = signals_file(config)
    assert path.is_file()
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert lines == []

    rows = _all(
        db,
        """
        SELECT summary_date, carrier, service_level, total_shipments, on_time_rate,
               exception_rate, avg_delivery_hours, p90_delivery_hours
        FROM marts.daily_delivery_summary
        ORDER BY summary_date, carrier, service_level
        """,
    )
    summary_rows = [
        {
            "summary_date": row[0],
            "carrier": row[1],
            "service_level": row[2],
            "total_shipments": row[3],
            "on_time_rate": float(row[4]),
            "exception_rate": float(row[5]),
            "avg_delivery_hours": float(row[6]),
            "p90_delivery_hours": float(row[7]),
        }
        for row in rows
    ]
    result = compute_signals(config, summary_rows)
    assert result["signals_emitted"] == 0


def test_weekday_baseline_and_anomaly_detection_unit(config, db):
    rows = _all(
        db,
        """
        SELECT summary_date, carrier, service_level, total_shipments, on_time_rate,
               exception_rate, avg_delivery_hours, p90_delivery_hours
        FROM marts.daily_delivery_summary
        ORDER BY summary_date, carrier, service_level
        """,
    )
    clean_rows = [
        {
            "summary_date": row[0],
            "carrier": row[1],
            "service_level": row[2],
            "total_shipments": row[3],
            "on_time_rate": float(row[4]),
            "exception_rate": float(row[5]),
            "avg_delivery_hours": float(row[6]),
            "p90_delivery_hours": float(row[7]),
        }
        for row in rows
    ]
    assert compute_signals(config, clean_rows)["signals_emitted"] == 0

    target_date = date(2026, 12, 18)
    target_carrier = "ORBIT_FREIGHT"
    anomaly_rows = copy.deepcopy(clean_rows)
    for row in anomaly_rows:
        if (
            row["summary_date"] == target_date
            and row["carrier"] == target_carrier
            and row["service_level"] == "standard"
        ):
            row["total_shipments"] = max(int(row["total_shipments"]), 20)
            row["on_time_rate"] = 0.15
            row["exception_rate"] = 0.85
            row["avg_delivery_hours"] = float(row["avg_delivery_hours"]) + 40.0
    result = compute_signals(config, anomaly_rows)

    assert result["signals_emitted"] > 0
    names = {signal["name"] for signal in result["signals"]}
    assert "delivery.on_time_rate" in names
    assert "delivery.exception_rate" in names
    assert "delivery.avg_delivery_hours" in names
    for signal in result["signals"]:
        assert signal["labels"]["summary_date"] == target_date.isoformat()
        assert signal["labels"]["carrier"] == target_carrier
        assert signal["labels"]["weekday"] == "Friday"
        assert signal["attributes"]["baseline"]["method"] == "same_weekday_median_mad"
        assert signal["attributes"]["baseline"]["samples"] == config["monitor"]["min_baseline_samples"]
        assert signal["attributes"]["deviation"]["direction"] in (
            "lower_is_bad",
            "higher_is_bad",
            "both",
        )


def test_run_history_quality_logs_and_health(config, db):
    run = _one(
        db,
        """
        SELECT run_id, status, rows_loaded_shipments, rows_loaded_scans, summary_rows, duration_ms
        FROM ops.pipeline_runs
        WHERE pipeline_name = 'ingestion' AND status = 'succeeded'
        ORDER BY started_at DESC
        LIMIT 1
        """,
    )
    assert run is not None
    run_id, status, ships, scans, summary_rows, duration = run
    assert status == "succeeded"
    assert ships > 1000 and scans > ships
    summary_count = _one(db, "SELECT count(*) FROM marts.daily_delivery_summary")[0]
    assert summary_rows == summary_count
    assert duration is not None

    failed = _all(
        db,
        "SELECT metric_name FROM ops.data_quality_metrics WHERE run_id = %s AND passed = false",
        (run_id,),
    )
    assert failed == []
    names = {
        row[0]
        for row in _all(
            db,
            "SELECT metric_name FROM ops.data_quality_metrics WHERE run_id = %s",
            (run_id,),
        )
    }
    for expected in (
        "raw_shipments_loaded",
        "raw_scan_events_loaded",
        "orphan_scan_count",
        "unmasked_pii_field_count",
        "unmasked_secret_pattern_count",
        "summary_populated",
        "summary_shipment_reconciliation",
        "pii_fields_masked",
        "secret_fields_redacted",
    ):
        assert expected in names

    logs = _all(
        db,
        "SELECT event, message, context, level FROM ops.pipeline_logs WHERE run_id = %s ORDER BY id",
        (run_id,),
    )
    assert len(logs) >= 5
    assert any(event == "ingestion_completed" for event, _, _, _ in logs)
    assert any(event == "raw_logs_written" for event, _, _, _ in logs)
    assert any(event == "carrier_api_slow_response" for event, _, _, _ in logs)
    assert any(level == "WARNING" for _, _, _, level in logs)
    for _, _, context, _ in logs:
        assert isinstance(context, dict)

    latest_health = _all(
        db,
        """
        SELECT DISTINCT ON (service) service, status
        FROM ops.service_health
        ORDER BY service, checked_at DESC, id DESC
        """,
    )
    statuses = dict(latest_health)
    for service in ("postgres", "carrier-api", "ingestion", "transforms", "monitor"):
        assert statuses.get(service) == "healthy", service


def test_masking_protects_database_logs_but_raw_fixtures_remain_unmasked(config, db):
    dataset = generate_dataset(config)
    sample = dataset["shipments"][0]
    raw_email = sample["recipient"]["email"]
    raw_phone = sample["recipient"]["phone"]
    raw_name = sample["recipient"]["name"]
    raw_token = sample["carrier_account_token"]
    raw_secret = sample["carrier_webhook_secret"]

    clean, stats = sanitize_payload(sample)
    assert raw_email not in json.dumps(clean)
    assert raw_phone not in json.dumps(clean)
    assert raw_name not in json.dumps(clean)
    assert raw_token not in json.dumps(clean)
    assert raw_secret not in json.dumps(clean)
    assert clean["carrier_account_token"] == "[REDACTED_SECRET]"
    assert clean["carrier_webhook_secret"] == "[REDACTED_SECRET]"
    assert stats["pii_fields"] == 4
    assert stats["secret_fields"] == 2

    shipment_blob = _one(
        db,
        """
        SELECT string_agg(concat_ws(' ', shipment_id, customer_name, customer_email,
            customer_phone, shipping_address, carrier_account_token_masked,
            carrier_webhook_secret_masked, raw_payload::text), ' ')
        FROM raw.shipments
        """,
    )[0]
    scan_blob = _one(
        db,
        "SELECT string_agg(concat_ws(' ', notes, raw_payload::text), ' ') FROM raw.scan_events",
    )[0]
    log_blob = _one(
        db,
        "SELECT COALESCE(string_agg(concat_ws(' ', message, context::text), ' '), '') FROM ops.pipeline_logs",
    )[0]
    combined = " ".join([shipment_blob or "", scan_blob or "", log_blob])

    assert raw_email not in combined
    assert raw_phone not in combined
    assert raw_token not in combined
    assert raw_secret not in combined
    assert "carrier_api_fake_" not in combined
    assert "whsec_fake_" not in combined
    assert "[REDACTED_SECRET]" in shipment_blob

    masking_metrics = dict(
        _all(
            db,
            """
            SELECT metric_name, metric_value
            FROM ops.data_quality_metrics
            WHERE run_id = (
              SELECT run_id FROM ops.pipeline_runs
              WHERE pipeline_name = 'ingestion' AND status = 'succeeded'
              ORDER BY started_at DESC LIMIT 1
            )
              AND metric_name IN ('pii_fields_masked', 'secret_fields_redacted')
            """,
        )
    )
    assert masking_metrics["pii_fields_masked"] > 0
    assert masking_metrics["secret_fields_redacted"] > 0

    raw_dir = raw_logs_dir(config)
    raw_shipments = (raw_dir / "carrier_shipments_raw.jsonl").read_text(encoding="utf-8")
    raw_api_log = (raw_dir / "carrier_api_raw.log").read_text(encoding="utf-8")
    assert "FAKE RAW DATA FOR MASKING TESTS" in raw_shipments
    assert "FAKE RAW LOG DATA FOR MASKING TESTS" in raw_api_log
    assert raw_email in raw_shipments
    assert raw_token in raw_shipments
    assert raw_email in raw_api_log
    assert raw_phone in raw_api_log
    assert raw_token in raw_api_log
    assert raw_secret in raw_api_log
    assert "+1-555-" in raw_api_log

    fixtures_path = masking_fixtures_file(config)
    assert fixtures_path.is_file()
    fixtures_text = fixtures_path.read_text(encoding="utf-8")
    fixtures = yaml.safe_load(fixtures_text)
    assert "FAKE TEST DATA" in fixtures["fixture_notice"]
    assert fixtures["fake_personal_data"]["customer_email"] == "avery.fakerson@example.test"
    assert fixtures["fake_secrets"]["carrier_api_token"].startswith("carrier_api_fake_")
    assert "avery.fakerson@example.test" in fixtures_text
    assert "avery.fakerson@example.test" not in combined

    base_url = os.environ.get(
        config["carrier_api"].get("base_url_env", "CARRIER_API_BASE_URL"),
        config["carrier_api"].get("default_base_url", "http://carrier-api:8000"),
    ).rstrip("/")
    token = os.environ[config["carrier_api"].get("token_env", "CARRIER_API_TOKEN")]
    unauth = requests.get(f"{base_url}/v1/shipments", timeout=5)
    assert unauth.status_code == 401
    auth = requests.get(
        f"{base_url}/v1/shipments",
        headers={"Authorization": f"Bearer {token}"},
        timeout=5,
    )
    assert auth.status_code == 200
    first = auth.json()["items"][0]
    assert first["recipient"]["email"].endswith("@example.test")
    assert first["carrier_account_token"].startswith("carrier_api_fake_")
