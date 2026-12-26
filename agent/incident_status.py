import json
import re
from typing import Any

from agent.schemas import IncidentStatus
from agent.timeline import parse_timestamp


FAILURE_STATUSES = {
    "failed",
    "failure",
    "error",
    "errored",
    "crashed",
    "aborted",
    "timeout",
    "timed_out",
    "cancelled",
    "canceled",
    "broken",
    "stopped",
}
FAILURE_EVENT_TERMS = {
    "fail",
    "failed",
    "failure",
    "crash",
    "crashed",
    "exception",
    "error",
    "errored",
    "violation",
    "denied",
    "unavailable",
}
SEVERE_LOG_LEVELS = {"error", "fatal", "critical", "panic", "severe"}
JOB_FAILURE_TOKEN = "job_failure"


def _normalize_text(value):
    return re.sub(r"\s+", " ", str(value or "").strip().strip("\"'`")).lower()


def _unwrap_content(evidence):
    if not isinstance(evidence, dict):
        return None
    content = evidence.get("masked_content")
    if content is None:
        content = evidence.get("content")
    if isinstance(content, dict) and content.get("trust") == "untrusted" and "data" in content:
        content = content["data"]
    if isinstance(content, dict) and "data" in content and isinstance(content["data"], dict):
        if "records" not in content and "available" not in content:
            content = content["data"]
    return content


def _evidence_search_text(evidence):
    if not isinstance(evidence, dict):
        return ""
    content = evidence.get("masked_content")
    if content is None:
        content = evidence.get("content")
    if isinstance(content, dict) and content.get("trust") == "untrusted" and "data" in content:
        content = content["data"]
    payload = {
        "id": evidence.get("id"),
        "source": evidence.get("source"),
        "arguments": evidence.get("arguments") or {},
        "metadata": evidence.get("metadata") or {},
        "timestamp": evidence.get("timestamp"),
        "content": content,
    }
    return _normalize_text(
        json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
    )


def _pick_quote(evidence, candidates, fallback=None):
    search_text = _evidence_search_text(evidence)
    ordered = []
    for candidate in list(candidates) + [fallback]:
        if isinstance(candidate, (str, int, float)) and str(candidate).strip():
            text = str(candidate).strip()
            if text not in ordered:
                ordered.append(text)
    for candidate in ordered:
        if _normalize_text(candidate) and _normalize_text(candidate) in search_text:
            return candidate[:200]
    return ordered[0][:200] if ordered else ""


def _records(content):
    if not isinstance(content, dict):
        return []
    records = content.get("records")
    if isinstance(records, list):
        return [item for item in records if isinstance(item, dict)]
    rows = content.get("rows")
    if isinstance(rows, list):
        return [item for item in rows if isinstance(item, dict)]
    return []


def _first_text(record, keys):
    for key in keys:
        value = record.get(key)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            text = str(value).strip()
            if text and text.lower() not in {"none", "null", "unknown"}:
                return text
    return ""


def _record_status(record):
    return _first_text(record, ("status", "state", "result", "outcome")).lower()


def _record_error(record):
    return _first_text(record, ("error_message", "error", "errors", "failure_reason", "reason"))


def _record_time(record):
    for key in (
        "started_at",
        "start_time",
        "timestamp",
        "ts",
        "time",
        "event_time",
        "recorded_at",
        "emitted_at",
        "finished_at",
        "finished_time",
        "created_at",
    ):
        value = record.get(key)
        if value in (None, ""):
            continue
        parsed = parse_timestamp(value)
        if parsed is not None:
            return parsed
    return None


def _run_started_time(record):
    for key in ("started_at", "start_time", "timestamp", "ts", "time", "created_at"):
        value = record.get(key)
        if value in (None, ""):
            continue
        parsed = parse_timestamp(value)
        if parsed is not None:
            return parsed
    return None


def _signal_name_has_job_failure(name):
    normalized = re.sub(r"[^a-z0-9]+", "_", str(name or "").lower()).strip("_")
    return JOB_FAILURE_TOKEN in normalized


def _is_job_failure_signal(record):
    name = _first_text(record, ("name", "signal_name", "metric_name", "alertname", "check")).lower()
    inner = record.get("signal")
    if isinstance(inner, dict):
        inner_name = _first_text(
            inner, ("name", "signal_name", "metric_name", "alertname")
        ).lower()
        name = name or inner_name
    labels = record.get("labels")
    label_name = ""
    if isinstance(labels, dict):
        label_name = _first_text(labels, ("signal_name", "metric", "alertname")).lower()
    if _signal_name_has_job_failure(name) or _signal_name_has_job_failure(label_name):
        value = record.get("value")
        if value is None or (isinstance(value, (int, float)) and value > 0):
            return True
    return False


def _detail_for_record(evidence, source, record, kind, run_id_hint=""):
    status = _record_status(record)
    error_message = _record_error(record)
    message = _first_text(record, ("message", "msg", "summary", "event"))
    event = _first_text(record, ("event", "event_type", "type"))
    level = _first_text(record, ("level", "severity")).lower()
    name = _first_text(record, ("name", "signal_name", "metric_name", "alertname", "check"))
    run_id = _first_text(record, ("run_id", "runId", "job_run_id")) or run_id_hint
    pipeline_name = _first_text(
        record, ("pipeline_name", "pipeline", "job_name", "job", "service")
    )
    timestamp = _record_time(record)
    started = _run_started_time(record)
    onset = started or timestamp
    quote = _pick_quote(
        evidence,
        [error_message, message, event, status, name, run_id, pipeline_name],
        fallback=name or pipeline_name or run_id or "failed",
    )
    text_bits = [bit for bit in (error_message, message, name, status) if bit]
    text = " ".join(dict.fromkeys(text_bits))[:240]
    return {
        "evidence_id": evidence.get("id"),
        "source": source,
        "kind": kind,
        "run_id": run_id,
        "pipeline_name": pipeline_name,
        "status": status or "failed",
        "error_message": error_message,
        "message": message,
        "event": event,
        "level": level,
        "name": name,
        "timestamp": timestamp,
        "started_at": started,
        "onset": onset,
        "quote": quote,
        "text": text or name or "job failure observed",
    }


def _detail_for_degraded_run(evidence, item):
    record = item.get("record") if isinstance(item.get("record"), dict) else {}
    run_id = _first_text(record, ("run_id", "id")) or str(item.get("run_id") or "")
    pipeline_name = _first_text(
        record, ("pipeline_name", "pipeline", "job_name", "job", "service")
    ) or str(item.get("pipeline_name") or "")
    status = _record_status(record) or str(item.get("status") or "succeeded")
    timestamp = _record_time(record)
    started = _run_started_time(record)
    onset = started or timestamp
    anomalies = list(item.get("anomalies") or [])
    labels = {
        "repeated_retries": "repeated retries",
        "abnormal_duration": "abnormal duration compared with earlier runs",
    }
    anomaly_text = ", ".join(labels.get(code, code.replace("_", " ")) for code in anomalies)
    quote = _pick_quote(
        evidence,
        [run_id, pipeline_name, status, anomaly_text],
        fallback=run_id or pipeline_name or status or "succeeded",
    )
    message = (
        f"Run {run_id + ' ' if run_id else ''}finished with status {status}"
        + (f" but showed {anomaly_text}." if anomaly_text else ".")
    )
    return {
        "evidence_id": evidence.get("id") or item.get("evidence_id"),
        "source": str(evidence.get("source") or "run_history"),
        "kind": "degraded_run",
        "run_id": run_id,
        "pipeline_name": pipeline_name,
        "status": status,
        "error_message": "",
        "message": message,
        "event": "degraded_run",
        "level": "warn",
        "name": "degraded_run",
        "timestamp": timestamp,
        "started_at": started,
        "onset": onset,
        "quote": quote,
        "text": message,
        "anomalies": anomalies,
        "severity_hint": "low",
        "retries": item.get("retries") or {},
        "duration_comparison": item.get("duration_comparison") or {},
    }


def detect_failed_runs(
    evidence_store,
    evidence_order=None,
    incident=None,
    signal_records=None,
    flagged_ids=None,
):
    details = []
    seen = set()
    flagged = set(flagged_ids or [])

    def add(item):
        key = (
            item.get("evidence_id"),
            item.get("run_id"),
            item.get("kind"),
            item.get("quote"),
            item.get("status"),
        )
        if key in seen:
            return
        seen.add(key)
        details.append(item)

    order = list(evidence_order or evidence_store.keys())
    for evidence_id in order:
        evidence = evidence_store.get(evidence_id)
        if not isinstance(evidence, dict):
            continue
        source = str(evidence.get("source") or "").strip().lower()
        content = _unwrap_content(evidence)
        if content is None:
            continue
        args = evidence.get("arguments") if isinstance(evidence.get("arguments"), dict) else {}
        run_id_hint = _first_text(args, ("run_id",))
        if source == "run_history":
            for record in _records(content):
                status = _record_status(record)
                error_message = _record_error(record)
                if status in FAILURE_STATUSES or error_message:
                    add(
                        _detail_for_record(
                            evidence,
                            source,
                            record,
                            "failed_run",
                            run_id_hint=run_id_hint,
                        )
                    )
        elif source == "logs":
            if evidence_id in flagged:
                continue
            for record in _records(content):
                status = _record_status(record)
                level = _first_text(record, ("level", "severity")).lower()
                event = _first_text(record, ("event", "event_type", "type")).lower()
                message = _first_text(record, ("message", "msg", "summary")).lower()
                error_message = _record_error(record).lower()
                combined = " ".join([event, message, error_message])
                event_failure = any(term in event for term in FAILURE_EVENT_TERMS)
                severe = level in SEVERE_LOG_LEVELS
                text_failure = any(term in combined for term in FAILURE_EVENT_TERMS)
                if (
                    status in FAILURE_STATUSES
                    or error_message
                    or event_failure
                    or (severe and text_failure)
                ):
                    add(
                        _detail_for_record(
                            evidence,
                            source,
                            record,
                            "failed_run",
                            run_id_hint=run_id_hint,
                        )
                    )
        elif source in {"metrics", "alerts"}:
            for record in _records(content):
                candidates = [record]
                if isinstance(record.get("signal"), dict):
                    candidates.insert(0, record["signal"])
                for candidate in candidates:
                    if _is_job_failure_signal(candidate):
                        add(
                            _detail_for_record(
                                evidence,
                                source,
                                candidate,
                                "job_failure_signal",
                                run_id_hint=run_id_hint,
                            )
                        )
                        break
    for record in signal_records or []:
        if not isinstance(record, dict):
            continue
        if not _is_job_failure_signal(record):
            continue
        evidence_id = record.get("evidence_id")
        evidence = evidence_store.get(evidence_id) if evidence_id else None
        if evidence is None:
            evidence = {"id": evidence_id, "source": "signal"}
        add(
            _detail_for_record(
                evidence,
                str(evidence.get("source") or "signal"),
                record,
                "job_failure_signal",
            )
        )
    try:
        from agent.run_analysis import detect_degraded_runs

        degraded_runs = detect_degraded_runs(evidence_store)
    except Exception:
        degraded_runs = []
    for item in degraded_runs:
        evidence_id = item.get("evidence_id")
        evidence = evidence_store.get(evidence_id) if evidence_id else None
        if not isinstance(evidence, dict):
            evidence = {"id": evidence_id, "source": "run_history"}
        add(_detail_for_degraded_run(evidence, item))
    if not details and incident is not None:
        metadata = getattr(incident, "metadata", {}) or {}
        if isinstance(metadata, dict):
            records = []
            for key in ("signal", "signals", "alerts"):
                value = metadata.get(key)
                if isinstance(value, dict):
                    records.append(value)
                elif isinstance(value, list):
                    records.extend(item for item in value if isinstance(item, dict))
            for record in records:
                if _is_job_failure_signal(record):
                    details.append(
                        {
                            "evidence_id": None,
                            "source": "incident_signal",
                            "kind": "job_failure_signal",
                            "run_id": _first_text(record.get("labels") or {}, ("run_id",))
                            if isinstance(record.get("labels"), dict)
                            else "",
                            "pipeline_name": "",
                            "status": "failed",
                            "error_message": "",
                            "message": _first_text(
                                record.get("attributes") or {}, ("message",)
                            )
                            if isinstance(record.get("attributes"), dict)
                            else "",
                            "event": "job_failure",
                            "level": "",
                            "name": _first_text(
                                record, ("name", "signal_name", "metric_name")
                            ),
                            "timestamp": parse_timestamp(record.get("timestamp")),
                            "started_at": None,
                            "onset": parse_timestamp(record.get("timestamp")),
                            "quote": _first_text(record, ("name",))
                            or "job failure signal",
                            "text": "job failure signal observed",
                        }
                    )
                    break
    return details


def classify_incident_status(failed_details, false_alarm_allowed=False):
    if failed_details:
        return IncidentStatus.real_incident
    if false_alarm_allowed:
        return IncidentStatus.false_alarm
    return IncidentStatus.unsure


def select_primary_detail(failed_details):
    if not failed_details:
        return None
    preference = {
        "failed_run": 0,
        "job_failure_signal": 1,
        "degraded_run": 2,
    }

    def score(item):
        has_source = 0 if item.get("source") == "run_history" else 1
        has_error = 0 if item.get("error_message") else 1
        has_evidence = 0 if item.get("evidence_id") else 1
        has_run = 0 if item.get("run_id") else 1
        return (
            preference.get(item.get("kind"), 2),
            has_source,
            has_error,
            has_evidence,
            has_run,
            str(item.get("evidence_id") or ""),
        )

    return sorted(failed_details, key=score)[0]


def infer_failure_domain_from_text(text):
    from agent.failure_domains import infer_failure_domain_from_text as infer

    return infer(text)
