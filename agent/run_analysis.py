import json
import statistics

from agent.platform_profile import load_platform_profile
from agent.timeline import parse_timestamp


RETRY_TOKENS = ("retry", "retries", "attempt", "attempts")


def _profile(profile):
    return profile if profile is not None else load_platform_profile()


def _records(evidence):
    if not isinstance(evidence, dict):
        return []
    payload = evidence.get("masked_content", evidence.get("content"))
    if isinstance(payload, dict) and payload.get("trust") == "untrusted" and "data" in payload:
        payload = payload["data"]
    if not isinstance(payload, dict):
        return []
    records = payload.get("records")
    return [item for item in records if isinstance(item, dict)] if isinstance(records, list) else []


def _evidence_records_by_source(evidence_store, source):
    records = []
    seen = set()
    for evidence in (evidence_store or {}).values():
        if not isinstance(evidence, dict) or evidence.get("source") != source:
            continue
        for record in _records(evidence):
            key = json.dumps(record, sort_keys=True, default=str)
            if key in seen:
                continue
            seen.add(key)
            records.append(record)
    return records


def _to_float(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def _status(record):
    return str(record.get("status") or record.get("state") or "").strip().lower()


def _is_failed(record):
    if _status(record) in {"failed", "failure", "error", "aborted", "crashed"}:
        return True
    return bool(record.get("error_message") or record.get("error"))


def _is_good(record):
    return _status(record) in {"succeeded", "success", "ok", "completed"} and not _is_failed(record)


def _record_time(record, keys=("started_at", "finished_at", "timestamp", "ts")):
    for key in keys:
        parsed = parse_timestamp(record.get(key))
        if parsed is not None:
            return parsed
    return None


def _flatten_numeric_fields(value, prefix=""):
    result = {}
    if isinstance(value, dict):
        for key, item in value.items():
            name = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(item, (int, float)) and not isinstance(item, bool):
                result[name] = float(item)
            elif isinstance(item, dict):
                result.update(_flatten_numeric_fields(item, name))
    return result


def _find_retry_fields(record):
    found = {}
    flat = _flatten_numeric_fields(record)
    for name, value in flat.items():
        lowered = name.lower()
        if any(token in lowered for token in RETRY_TOKENS):
            found[name] = value
    return found


def _is_retry_log(record):
    event = str(record.get("event") or record.get("event_type") or "").lower()
    message = str(record.get("message") or "").lower()
    if any(token in event for token in RETRY_TOKENS):
        return True
    if any(token in message for token in RETRY_TOKENS) and any(
        cue in message
        for cue in ("attempt", "scheduled", "starting", "will", "again", "backoff")
    ):
        return True
    return False


def _is_error_log(record):
    level = str(record.get("level") or "").strip().lower()
    event = str(record.get("event") or record.get("event_type") or "").lower()
    return level in {"error", "critical", "fatal", "warn", "warning"} or any(
        token in event for token in ("error", "fail", "retry", "exception")
    )


def _compare_metric(failed_value, good_values):
    if failed_value is None or not good_values:
        return None
    median = statistics.median(good_values)
    delta = failed_value - median
    ratio = (failed_value / median) if median not in (0, 0.0) else None
    return {
        "failed": failed_value,
        "earlier_good_median": median,
        "earlier_good_count": len(good_values),
        "delta": delta,
        "ratio": ratio,
    }


def _compact_log(record, evidence_id=None):
    return {
        "evidence_id": evidence_id,
        "timestamp": record.get("timestamp")
        or record.get("ts")
        or record.get("event_time"),
        "level": record.get("level"),
        "event": record.get("event") or record.get("event_type"),
        "message": record.get("message"),
        "context": record.get("context"),
    }


def _log_key(record):
    return (
        str(record.get("timestamp") or record.get("ts") or record.get("event_time") or ""),
        str(record.get("level") or ""),
        str(record.get("event") or record.get("event_type") or ""),
        str(record.get("message") or ""),
        json.dumps(record.get("context"), sort_keys=True, default=str),
    )


def analyze_failed_run(evidence_store, profile=None):
    p = _profile(profile)
    runs = _evidence_records_by_source(evidence_store, "run_history")
    if not runs:
        return {}
    failed_runs = [record for record in runs if _is_failed(record)]
    if not failed_runs:
        return {}
    failed_runs.sort(
        key=lambda record: (
            _record_time(record) is not None,
            _record_time(record).isoformat() if _record_time(record) else "",
        ),
        reverse=True,
    )
    primary = failed_runs[0]
    failed_run_id = str(primary.get("run_id") or primary.get("id") or "").strip()
    pipeline_name = str(
        primary.get("pipeline_name") or primary.get("pipeline") or primary.get("service") or ""
    ).strip()

    run_evidence_ids = []
    for evidence in (evidence_store or {}).values():
        if not isinstance(evidence, dict) or evidence.get("source") != "run_history":
            continue
        if primary in _records(evidence):
            run_evidence_ids.append(evidence.get("id"))

    log_evidence_ids = []
    chain_by_key = {}
    for evidence in (evidence_store or {}).values():
        if not isinstance(evidence, dict) or evidence.get("source") != "logs":
            continue
        evidence_id = evidence.get("id")
        for record in _records(evidence):
            record_run_id = str(record.get("run_id") or "").strip()
            if failed_run_id and record_run_id and record_run_id != failed_run_id:
                continue
            if not record_run_id and failed_run_id:
                continue
            key = _log_key(record)
            if key in chain_by_key:
                continue
            chain_by_key[key] = _compact_log(record, evidence_id)
            if evidence_id and evidence_id not in log_evidence_ids:
                log_evidence_ids.append(evidence_id)
    error_chain = sorted(
        chain_by_key.values(),
        key=lambda item: (str(item.get("timestamp") or ""), str(item.get("event") or ""), str(item.get("message") or "")),
    )
    retry_logs = [item for item in error_chain if _is_retry_log(item)]
    retry_fields = _find_retry_fields(primary)
    if isinstance(primary.get("details"), dict):
        retry_fields.update(_find_retry_fields(primary.get("details")))
    retries = {
        "log_count": len(retry_logs),
        "log_events": retry_logs,
        "run_fields": retry_fields,
    }
    if retry_fields:
        numeric_values = [value for value in retry_fields.values() if isinstance(value, (int, float))]
        if numeric_values:
            retries["reported_count"] = max(numeric_values)

    primary_time = _record_time(primary)
    earlier_good = []
    for record in runs:
        if record is primary or not _is_good(record):
            continue
        if pipeline_name and str(
            record.get("pipeline_name") or record.get("pipeline") or record.get("service") or ""
        ).strip() != pipeline_name:
            continue
        record_time = _record_time(record)
        if primary_time is not None and record_time is not None and record_time > primary_time:
            continue
        earlier_good.append(record)
    if not earlier_good:
        earlier_good = [
            record
            for record in runs
            if record is not primary and _is_good(record)
        ]

    metrics = p.run_history_metrics
    duration_key = metrics.get("duration") or "duration_ms"
    failed_duration = _to_float(primary.get(duration_key))
    if failed_duration is None:
        started = parse_timestamp(primary.get("started_at"))
        finished = parse_timestamp(primary.get("finished_at"))
        if started is not None and finished is not None:
            failed_duration = (finished - started).total_seconds() * 1000.0
    good_durations = [
        value
        for value in (_to_float(record.get(duration_key)) for record in earlier_good)
        if value is not None
    ]
    duration_comparison = _compare_metric(failed_duration, good_durations)

    volume_comparison = {}
    for field in metrics.get("volume") or []:
        failed_value = _to_float(primary.get(field))
        good_values = [
            value
            for value in (_to_float(record.get(field)) for record in earlier_good)
            if value is not None
        ]
        comparison = _compare_metric(failed_value, good_values)
        if comparison is not None:
            volume_comparison[field] = comparison

    error_text = str(
        primary.get("error_message")
        or primary.get("error")
        or next((item.get("message") for item in reversed(error_chain) if item.get("message")), "")
        or ""
    ).strip()
    summary_lines = [
        f"RUN_ANALYSIS: failed_run_id={failed_run_id or 'unknown'} "
        f"pipeline={pipeline_name or 'unknown'} status={_status(primary) or 'unknown'} "
        f"error={error_text[:300]}"
    ]
    if error_chain:
        summary_lines.append(
            "ERROR_CHAIN: "
            + " -> ".join(
                f"[{item.get('timestamp') or '?'}] {item.get('level') or '?'} "
                f"{item.get('event') or 'event'}: {str(item.get('message') or '')[:160]}"
                for item in error_chain[:12]
            )
        )
    summary_lines.append(
        f"RETRIES: log_count={retries['log_count']} "
        f"reported_count={retries.get('reported_count')} "
        f"run_fields={retry_fields}"
    )
    if duration_comparison:
        ratio = duration_comparison.get("ratio")
        summary_lines.append(
            f"DURATION_COMPARISON: failed={duration_comparison['failed']} "
            f"earlier_good_median={duration_comparison['earlier_good_median']} "
            f"delta={duration_comparison['delta']} "
            f"ratio={round(ratio, 3) if ratio is not None else None} "
            f"n={duration_comparison['earlier_good_count']}"
        )
    for field, comparison in volume_comparison.items():
        ratio = comparison.get("ratio")
        summary_lines.append(
            f"VOLUME_COMPARISON[{field}]: failed={comparison['failed']} "
            f"earlier_good_median={comparison['earlier_good_median']} "
            f"delta={comparison['delta']} "
            f"ratio={round(ratio, 3) if ratio is not None else None} "
            f"n={comparison['earlier_good_count']}"
        )
    return {
        "failed_run": {
            "run_id": failed_run_id,
            "pipeline_name": pipeline_name,
            "status": _status(primary),
            "error": error_text,
            "evidence_ids": [item for item in run_evidence_ids if item],
            "record": primary,
        },
        "error_chain": error_chain,
        "log_evidence_ids": log_evidence_ids,
        "retries": retries,
        "duration_comparison": duration_comparison,
        "volume_comparison": volume_comparison,
        "earlier_good_run_count": len(earlier_good),
        "summary": "\n".join(summary_lines),
    }
