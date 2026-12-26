import json
import re
import statistics

from agent.platform_profile import load_platform_profile
from agent.timeline import parse_timestamp


RETRY_TOKENS = ("retry", "retries", "retried", "retrying", "attempt", "attempts")
RETRY_CONFIG_TOKENS = (
    "max",
    "min",
    "limit",
    "backoff",
    "interval",
    "delay",
    "timeout",
    "seconds",
    "budget",
    "policy",
    "window",
    "count_limit",
)
DURATION_RATIO_THRESHOLD = 2.0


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


def _is_retry_config_name(name):
    lowered = str(name or "").lower()
    return any(token in lowered for token in RETRY_CONFIG_TOKENS)


def _find_retry_fields(record):
    found = {}
    flat = _flatten_numeric_fields(record)
    for name, value in flat.items():
        lowered = name.lower()
        if _is_retry_config_name(name):
            continue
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


def _duration_abnormal(comparison):
    if not comparison:
        return False
    ratio = comparison.get("ratio")
    if ratio is not None:
        return ratio >= DURATION_RATIO_THRESHOLD
    median = comparison.get("earlier_good_median")
    failed = comparison.get("failed")
    return median in (0, 0.0) and failed is not None and failed > 0


def _repeated_retries(retry_fields, retry_logs):
    if len(retry_logs) >= 2:
        return True
    for name, value in (retry_fields or {}).items():
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            continue
        lowered = str(name).lower()
        if "attempt" in lowered:
            if value >= 3:
                return True
        elif "retr" in lowered:
            if value >= 2:
                return True
    return False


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


def _pipeline_name(record):
    return str(
        record.get("pipeline_name") or record.get("pipeline") or record.get("service") or ""
    ).strip()


def _run_id(record):
    return str(record.get("run_id") or record.get("id") or "").strip()


def _run_evidence_ids(evidence_store, source, records):
    evidence_ids = []
    wanted = {json.dumps(record, sort_keys=True, default=str) for record in records}
    for evidence in (evidence_store or {}).values():
        if not isinstance(evidence, dict) or evidence.get("source") != source:
            continue
        if any(
            json.dumps(record, sort_keys=True, default=str) in wanted
            for record in _records(evidence)
        ):
            evidence_id = evidence.get("id")
            if evidence_id and evidence_id not in evidence_ids:
                evidence_ids.append(evidence_id)
    return evidence_ids


def _collect_log_chain(evidence_store, target_run_id):
    log_evidence_ids = []
    chain_by_key = {}
    for evidence in (evidence_store or {}).values():
        if not isinstance(evidence, dict) or evidence.get("source") != "logs":
            continue
        evidence_id = evidence.get("id")
        for record in _records(evidence):
            record_run_id = str(record.get("run_id") or "").strip()
            if target_run_id and record_run_id and record_run_id != target_run_id:
                continue
            if not record_run_id and target_run_id:
                continue
            key = _log_key(record)
            if key in chain_by_key:
                continue
            chain_by_key[key] = _compact_log(record, evidence_id)
            if evidence_id and evidence_id not in log_evidence_ids:
                log_evidence_ids.append(evidence_id)
    error_chain = sorted(
        chain_by_key.values(),
        key=lambda item: (
            str(item.get("timestamp") or ""),
            str(item.get("event") or ""),
            str(item.get("message") or ""),
        ),
    )
    return error_chain, log_evidence_ids


def _retry_info(primary, error_chain):
    retry_logs = [item for item in error_chain if _is_retry_log(item)]
    retry_fields = _find_retry_fields(primary)
    if isinstance(primary.get("details"), dict):
        for name, value in _find_retry_fields(primary.get("details")).items():
            retry_fields.setdefault(f"details.{name}", value)
    for index, item in enumerate(retry_logs):
        context = item.get("context")
        if isinstance(context, dict):
            for name, value in _find_retry_fields(context).items():
                retry_fields.setdefault(f"log{index}.{name}", value)
        message = str(item.get("message") or "")
        match = re.search(r"\b(attempt|retry)\s*#?\s*(\d+)", message, re.IGNORECASE)
        if match:
            token = "attempts" if match.group(1).lower() == "attempt" else "retry_count"
            retry_fields.setdefault(
                f"log{index}.{token}", float(match.group(2))
            )
    retries = {
        "log_count": len(retry_logs),
        "log_events": retry_logs,
        "run_fields": retry_fields,
    }
    if retry_fields:
        numeric_values = [
            value for value in retry_fields.values() if isinstance(value, (int, float))
        ]
        if numeric_values:
            retries["reported_count"] = max(numeric_values)
    retries["repeated"] = _repeated_retries(retry_fields, retry_logs)
    return retries


def _duration_value(record, duration_key):
    value = _to_float(record.get(duration_key))
    if value is not None:
        return value
    started = parse_timestamp(record.get("started_at"))
    finished = parse_timestamp(record.get("finished_at"))
    if started is not None and finished is not None:
        return (finished - started).total_seconds() * 1000.0
    return None


def _earlier_good(runs, primary, pipeline_name, primary_time, allow_cross_pipeline=False):
    earlier = []
    for record in runs:
        if record is primary or not _is_good(record):
            continue
        if pipeline_name and _pipeline_name(record) != pipeline_name:
            continue
        record_time = _record_time(record)
        if primary_time is not None and record_time is not None and record_time > primary_time:
            continue
        earlier.append(record)
    if not earlier and allow_cross_pipeline:
        earlier = [
            record
            for record in runs
            if record is not primary and _is_good(record)
        ]
    return earlier


def _metrics_for_run(primary, earlier_good, profile):
    metrics = profile.run_history_metrics
    duration_key = metrics.get("duration") or "duration_ms"
    failed_duration = _duration_value(primary, duration_key)
    good_durations = [
        value
        for value in (_duration_value(record, duration_key) for record in earlier_good)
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
    return duration_comparison, volume_comparison


def _target_analysis(evidence_store, runs, primary, profile, allow_cross_pipeline=False):
    failed_run_id = _run_id(primary)
    pipeline_name = _pipeline_name(primary)
    run_evidence_ids = _run_evidence_ids(evidence_store, "run_history", [primary])
    error_chain, log_evidence_ids = _collect_log_chain(evidence_store, failed_run_id)
    retries = _retry_info(primary, error_chain)
    primary_time = _record_time(primary)
    earlier_good = _earlier_good(
        runs,
        primary,
        pipeline_name,
        primary_time,
        allow_cross_pipeline=allow_cross_pipeline,
    )
    duration_comparison, volume_comparison = _metrics_for_run(
        primary, earlier_good, profile
    )
    error_text = str(
        primary.get("error_message")
        or primary.get("error")
        or next((item.get("message") for item in reversed(error_chain) if item.get("message")), "")
        or ""
    ).strip()
    return {
        "run_id": failed_run_id,
        "pipeline_name": pipeline_name,
        "status": _status(primary),
        "error": error_text,
        "evidence_ids": [item for item in run_evidence_ids if item],
        "record": primary,
        "error_chain": error_chain,
        "log_evidence_ids": log_evidence_ids,
        "retries": retries,
        "duration_comparison": duration_comparison,
        "volume_comparison": volume_comparison,
        "earlier_good_run_count": len(earlier_good),
    }


def _summary_lines(run_analysis, run_label, anomalies=None):
    retries = run_analysis.get("retries") or {}
    duration_comparison = run_analysis.get("duration_comparison")
    volume_comparison = run_analysis.get("volume_comparison") or {}
    error_chain = run_analysis.get("error_chain") or []
    error_text = str(run_analysis.get("error") or "")
    if anomalies:
        first_line = (
            f"RUN_ANALYSIS: {run_label}_run_id={run_analysis.get('run_id') or 'unknown'} "
            f"pipeline={run_analysis.get('pipeline_name') or 'unknown'} "
            f"status={run_analysis.get('status') or 'unknown'} "
            f"anomalies={','.join(anomalies)}"
        )
    else:
        first_line = (
            f"RUN_ANALYSIS: {run_label}_run_id={run_analysis.get('run_id') or 'unknown'} "
            f"pipeline={run_analysis.get('pipeline_name') or 'unknown'} "
            f"status={run_analysis.get('status') or 'unknown'} "
            f"error={error_text[:300]}"
        )
    lines = [first_line]
    if error_chain:
        lines.append(
            "ERROR_CHAIN: "
            + " -> ".join(
                f"[{item.get('timestamp') or '?'}] {item.get('level') or '?'} "
                f"{item.get('event') or 'event'}: {str(item.get('message') or '')[:160]}"
                for item in error_chain[:12]
            )
        )
    lines.append(
        f"RETRIES: log_count={retries.get('log_count', 0)} "
        f"reported_count={retries.get('reported_count')} "
        f"run_fields={retries.get('run_fields') or {}}"
    )
    if duration_comparison:
        ratio = duration_comparison.get("ratio")
        lines.append(
            f"DURATION_COMPARISON: failed={duration_comparison['failed']} "
            f"earlier_good_median={duration_comparison['earlier_good_median']} "
            f"delta={duration_comparison['delta']} "
            f"ratio={round(ratio, 3) if ratio is not None else None} "
            f"n={duration_comparison['earlier_good_count']}"
        )
    for field, comparison in volume_comparison.items():
        ratio = comparison.get("ratio")
        lines.append(
            f"VOLUME_COMPARISON[{field}]: failed={comparison['failed']} "
            f"earlier_good_median={comparison['earlier_good_median']} "
            f"delta={comparison['delta']} "
            f"ratio={round(ratio, 3) if ratio is not None else None} "
            f"n={comparison['earlier_good_count']}"
        )
    return lines


def analyze_failed_run(evidence_store, profile=None):
    p = _profile(profile)
    runs = _evidence_records_by_source(evidence_store, "run_history")
    if not runs:
        return {}
    failed_runs = [record for record in runs if _is_failed(record)]
    if failed_runs:
        failed_runs.sort(
            key=lambda record: (
                _record_time(record) is not None,
                _record_time(record).isoformat() if _record_time(record) else "",
            ),
            reverse=True,
        )
        primary = failed_runs[0]
        analysis = _target_analysis(
            evidence_store,
            runs,
            primary,
            p,
            allow_cross_pipeline=True,
        )
        analysis["incident_kind"] = "failed_run"
        analysis["failed_run"] = {
            "run_id": analysis["run_id"],
            "pipeline_name": analysis["pipeline_name"],
            "status": analysis["status"],
            "error": analysis["error"],
            "evidence_ids": analysis["evidence_ids"],
            "record": primary,
        }
        analysis["summary"] = "\n".join(
            _summary_lines(analysis, "failed")
        )
        return analysis
    degraded = detect_degraded_runs(evidence_store, profile=p)
    if not degraded:
        return {}
    candidate = degraded[0]
    primary = candidate["record"]
    analysis = _target_analysis(
        evidence_store,
        runs,
        primary,
        p,
        allow_cross_pipeline=False,
    )
    analysis["incident_kind"] = "degraded_run"
    analysis["anomalies"] = list(candidate.get("anomalies") or [])
    degraded_entry = {
        "run_id": analysis["run_id"],
        "pipeline_name": analysis["pipeline_name"],
        "status": analysis["status"],
        "severity_hint": "low",
        "anomalies": list(analysis["anomalies"]),
        "evidence_ids": analysis["evidence_ids"],
        "record": primary,
    }
    analysis["degraded_run"] = degraded_entry
    analysis["summary"] = "\n".join(
        _summary_lines(analysis, "degraded", anomalies=analysis["anomalies"])
    )
    return analysis


def _latest_good_by_pipeline(runs):
    latest = {}
    order = {}
    for index, record in enumerate(runs):
        if not _is_good(record):
            continue
        pipeline = _pipeline_name(record) or "pipeline"
        stamp = _record_time(record)
        timestamp = stamp.timestamp() if stamp else -index
        if pipeline not in latest or timestamp > latest[pipeline][0]:
            latest[pipeline] = (timestamp, record)
            order[pipeline] = index
    return [
        latest[pipeline][1]
        for pipeline in sorted(latest, key=lambda name: latest[name][0], reverse=True)
    ]


def detect_degraded_runs(evidence_store, profile=None):
    p = _profile(profile)
    runs = _evidence_records_by_source(evidence_store, "run_history")
    if not runs or any(_is_failed(record) for record in runs):
        return []
    candidates = _latest_good_by_pipeline(runs)
    results = []
    for primary in candidates:
        pipeline_name = _pipeline_name(primary)
        run_id = _run_id(primary)
        error_chain, log_evidence_ids = _collect_log_chain(evidence_store, run_id)
        retries = _retry_info(primary, error_chain)
        primary_time = _record_time(primary)
        earlier_good = _earlier_good(
            runs,
            primary,
            pipeline_name,
            primary_time,
            allow_cross_pipeline=False,
        )
        duration_comparison, _volume_comparison = _metrics_for_run(
            primary, earlier_good, p
        )
        anomalies = []
        if retries.get("repeated"):
            anomalies.append("repeated_retries")
        if _duration_abnormal(duration_comparison):
            anomalies.append("abnormal_duration")
        if not anomalies:
            continue
        run_evidence_ids = _run_evidence_ids(evidence_store, "run_history", [primary])
        results.append(
            {
                "run_id": run_id,
                "pipeline_name": pipeline_name,
                "status": _status(primary),
                "severity_hint": "low",
                "anomalies": anomalies,
                "evidence_id": run_evidence_ids[0] if run_evidence_ids else None,
                "evidence_ids": run_evidence_ids,
                "log_evidence_ids": log_evidence_ids,
                "retries": retries,
                "duration_comparison": duration_comparison,
                "record": primary,
            }
        )
    return results
