from app.config import get_config
from app.monitor_core import compute_operational_signals


def test_operational_monitor_clean_context_emits_no_signals():
    config = get_config()
    context = {
        "latest_ingestion_run": {
            "run_id": "ing-clean-1",
            "status": "succeeded",
            "started_at": "2026-12-20T00:00:00Z",
            "finished_at": "2026-12-20T00:00:03Z",
            "duration_ms": 3000.0,
        },
        "prior_success_durations_ms": [2950.0, 3050.0],
        "failed_quality_metrics": [],
        "retry_events": 0,
    }
    result = compute_operational_signals(config, context)
    assert result["signals_emitted"] == 0
    assert result["signals"] == []


def test_operational_monitor_emits_generic_failure_quality_retry_latency_signals():
    config = get_config()
    context = {
        "latest_ingestion_run": {
            "run_id": "ing-failure-1",
            "status": "failed",
            "started_at": "2026-12-20T01:00:00Z",
            "finished_at": "2026-12-20T01:00:08Z",
            "duration_ms": 8000.0,
        },
        "prior_success_durations_ms": [3000.0, 3100.0, 3050.0],
        "failed_quality_metrics": [
            {"metric_name": "summary_shipment_reconciliation", "metric_value": 0, "threshold": 1}
        ],
        "retry_events": 3,
    }
    result = compute_operational_signals(config, context)
    names = {signal["name"] for signal in result["signals"]}
    assert names == {
        "pipeline.job_failure",
        "pipeline.data_quality_failures",
        "pipeline.api_retry_events",
        "pipeline.ingestion_duration_ms",
    }
    assert result["signals_emitted"] == 4
    for signal in result["signals"]:
        assert signal["schema_version"] == "1.0"
        assert signal["connector"] == "monitor"
        assert signal["id"].startswith("sig:monitor:")
        assert signal["attributes"]["severity"] in ("warning", "critical")
        assert "baseline" in signal["attributes"]
        assert "deviation" in signal["attributes"]
        assert signal["labels"]["run_id"] == "ing-failure-1"


def test_operational_monitor_skips_latency_alert_during_warmup():
    config = get_config()
    context = {
        "latest_ingestion_run": {
            "run_id": "ing-warmup-1",
            "status": "succeeded",
            "started_at": "2026-12-20T00:00:00Z",
            "finished_at": "2026-12-20T00:00:08Z",
            "duration_ms": 8000.0,
        },
        "prior_success_durations_ms": [3000.0, 3100.0],
        "failed_quality_metrics": [],
        "retry_events": 0,
    }
    result = compute_operational_signals(config, context)
    assert result["signals_emitted"] == 0
    assert result["signals"] == []


def test_operational_monitor_emits_generic_freshness_signal_when_output_is_stale():
    config = get_config()
    context = {
        "latest_ingestion_run": {
            "run_id": "ing-clean-2",
            "status": "succeeded",
            "started_at": "2026-12-20T00:00:00Z",
            "finished_at": "2026-12-20T00:00:03Z",
            "duration_ms": 3000.0,
        },
        "latest_successful_run_at": "2026-12-20T00:00:03Z",
        "now": "2026-12-20T02:30:00Z",
        "prior_success_durations_ms": [2950.0, 3050.0],
        "failed_quality_metrics": [],
        "retry_events": 0,
    }
    result = compute_operational_signals(config, context)
    names = {signal["name"] for signal in result["signals"]}
    assert names == {"pipeline.data_freshness_stale"}
    signal = result["signals"][0]
    assert signal["labels"]["metric"] == "data_freshness"
    assert signal["unit"] == "minutes"
    assert signal["value"] > 60
    assert signal["attributes"]["baseline"]["max_age_minutes"] == 60


def test_operational_monitor_emits_generic_stalled_run_signal():
    config = get_config()
    context = {
        "latest_ingestion_run": {
            "run_id": "ing-stalled-1",
            "status": "running",
            "started_at": "2026-12-20T00:00:00Z",
            "finished_at": None,
            "duration_ms": None,
        },
        "now": "2026-12-20T01:00:00Z",
        "prior_success_durations_ms": [3000.0],
        "failed_quality_metrics": [],
        "retry_events": 0,
    }
    result = compute_operational_signals(config, context)
    names = {signal["name"] for signal in result["signals"]}
    assert names == {"pipeline.stalled_run"}
    signal = result["signals"][0]
    assert signal["labels"]["metric"] == "stalled_run"
    assert signal["labels"]["run_id"] == "ing-stalled-1"
    assert signal["unit"] == "minutes"
    assert signal["value"] > 30


def test_operational_monitor_freshness_and_stalled_clean_baseline_emits_none():
    config = get_config()
    context = {
        "latest_ingestion_run": {
            "run_id": "ing-clean-3",
            "status": "succeeded",
            "started_at": "2026-12-20T00:00:00Z",
            "finished_at": "2026-12-20T00:00:03Z",
            "duration_ms": 3000.0,
        },
        "latest_successful_run_at": "2026-12-20T00:00:03Z",
        "now": "2026-12-20T00:10:00Z",
        "prior_success_durations_ms": [2950.0, 3050.0],
        "failed_quality_metrics": [],
        "retry_events": 0,
    }
    result = compute_operational_signals(config, context)
    assert result["signals_emitted"] == 0
    assert result["signals"] == []
