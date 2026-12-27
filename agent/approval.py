import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from safety.masking import mask_text, redact_text, sanitize_payload

APPROVAL_SCHEMA_ID = "incident-approval-package"
APPROVAL_SCHEMA_VERSION = "1.0"
DECISION_LOG_NAME = "decision_log.jsonl"
VALID_DECISIONS = ("approve", "reject", "send_back")
DECISION_ALIASES = {
    "approve": "approve",
    "approved": "approve",
    "approval": "approve",
    "reject": "reject",
    "rejected": "reject",
    "decline": "reject",
    "deny": "reject",
    "send_back": "send_back",
    "send-back": "send_back",
    "sendback": "send_back",
    "sent_back": "send_back",
    "return": "send_back",
    "rerun": "send_back",
}


class ApprovalError(Exception):
    status_code = 400


class ApprovalNotFound(ApprovalError):
    status_code = 404


class ApprovalConflict(ApprovalError):
    status_code = 409


class ApprovalValidationError(ApprovalError):
    status_code = 400


def utc_now():
    return datetime.now(timezone.utc)


def iso_z(value):
    if isinstance(value, str):
        return value
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _to_plain(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return iso_z(value)
    if hasattr(value, "model_dump"):
        return _to_plain(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return {str(key): _to_plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_plain(item) for item in value]
    if hasattr(value, "__dict__") and not isinstance(value, (str, int, float, bool)):
        return _to_plain(vars(value))
    return value


def canonical_json_bytes(payload):
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")


VIEW_ONLY_FIELDS = (
    "package_hash",
    "package_sha256",
    "package_hash_algorithm",
    "decisions",
    "package_decisions",
    "latest_decision",
    "decision_status",
    "decision_log_file",
    "report_url",
    "package_path",
    "available_versions",
)


def compute_package_hash(package):
    payload = dict(package or {})
    for key in VIEW_ONLY_FIELDS:
        payload.pop(key, None)
    return hashlib.sha256(canonical_json_bytes(_to_plain(payload))).hexdigest()


def normalize_decision(value):
    key = str(value or "").strip().lower().replace(" ", "_")
    decision = DECISION_ALIASES.get(key)
    if not decision:
        raise ApprovalValidationError(
            f"decision must be one of: {', '.join(VALID_DECISIONS)}"
        )
    return decision


def validate_decision_payload(payload):
    if not isinstance(payload, dict):
        raise ApprovalValidationError("decision payload must be a JSON object")
    reviewer_raw = str(payload.get("reviewer") or "").strip()
    if not reviewer_raw:
        raise ApprovalValidationError("reviewer is required")
    if len(reviewer_raw) > 200:
        raise ApprovalValidationError("reviewer must be at most 200 characters")
    reviewer = mask_text(reviewer_raw, mask_names=False)
    decision = normalize_decision(
        payload.get("decision") or payload.get("action") or payload.get("gate_decision")
    )
    comment_raw = str(payload.get("comment") or payload.get("note") or "").strip()
    if decision == "send_back" and not comment_raw:
        raise ApprovalValidationError("send_back requires a comment")
    if len(comment_raw) > 4000:
        raise ApprovalValidationError("comment must be at most 4000 characters")
    comment = redact_text(comment_raw)
    package_hash = payload.get("package_hash") or payload.get("package_sha256")
    if package_hash is not None:
        package_hash = str(package_hash).strip() or None
    return {
        "decision": decision,
        "reviewer": reviewer,
        "comment": comment,
        "package_hash": package_hash,
    }


def _rejected_causes(diagnosis, hypotheses=None):
    rejected = []
    seen_ids = set()
    seen_statements = set()

    def add(item, fallback_reason):
        if not isinstance(item, dict):
            return
        record_id = str(item.get("hypothesis_id") or item.get("id") or "").strip()
        statement = " ".join(str(item.get("statement") or "").split())
        statement_key = statement.casefold()
        if record_id and record_id in seen_ids:
            return
        if statement_key and statement_key in seen_statements:
            return
        if record_id:
            seen_ids.add(record_id)
        if statement_key:
            seen_statements.add(statement_key)
        rejected.append(
            {
                "hypothesis_id": item.get("hypothesis_id")
                or item.get("id")
                or f"rejected-{len(rejected) + 1}",
                "statement": item.get("statement") or "",
                "failure_domain": item.get("failure_domain"),
                "component": item.get("component"),
                "reason_rejected": item.get("reason_rejected")
                or item.get("rationale")
                or fallback_reason,
                "contradicting_evidence_ids": list(
                    item.get("contradicting_evidence_ids") or []
                ),
                "score_at_rejection": item.get("score_at_rejection"),
                "evidence_quote": item.get("evidence_quote") or "",
            }
        )

    for item in diagnosis.get("rejected_hypotheses") or []:
        add(item, "Rejected during diagnosis")
    for item in hypotheses or []:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "").lower()
        if status in {"refuted", "rejected"}:
            record = dict(item)
            record["hypothesis_id"] = item.get("hypothesis_id") or item.get("id")
            record["reason_rejected"] = (
                item.get("reason_rejected")
                or item.get("rationale")
                or f"Hypothesis {status} during evaluation"
            )
            add(record, "Rejected during evaluation")
    return rejected


def _safe_option(option):
    plain = _to_plain(option)
    if not isinstance(plain, dict):
        return plain
    item = dict(plain)
    item["applied"] = False
    item["diff_label"] = "NOT APPLIED"
    diff = str(item.get("diff") or "")
    if diff and not diff.startswith("NOT APPLIED"):
        item["diff"] = f"NOT APPLIED\n{diff}"
    if not item.get("diff"):
        item["diff"] = "NOT APPLIED\n# No repository change proposed.\n"
    return item


def _evidence_plain_content(item):
    if not isinstance(item, dict):
        return {}
    content = item.get("masked_content")
    if content is None:
        content = item.get("content")
    if isinstance(content, dict):
        if content.get("trust") == "untrusted" and isinstance(content.get("data"), dict):
            content = content["data"]
        if isinstance(content.get("data"), dict) and (
            "datasets" in content["data"]
            or "sources" in content["data"]
            or "pipeline" in content["data"]
        ):
            content = content["data"]
    return content if isinstance(content, dict) else {}


def _parse_iso(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None


def _first_text(*values):
    for value in values:
        if value is None:
            continue
        text = " ".join(str(value).split())
        if text:
            return text
    return ""


def _truncate_words(value, limit):
    text = _first_text(value)
    if limit <= 0 or len(text) <= limit:
        return text
    window = text[: limit + 1]
    if " " not in window:
        return text
    head = window.rsplit(" ", 1)[0].rstrip(" ,;:-")
    if not head:
        return text
    return f"{head}..."


def _phase_name(value):
    lowered = str(value or "").strip().lower()
    mapping = {
        "onset": "change",
        "trigger": "change",
        "config": "change",
        "configuration": "change",
        "change": "change",
        "changed": "change",
        "deploy": "change",
        "deployment": "change",
        "symptom": "failure",
        "impact": "failure",
        "failure": "failure",
        "failed": "failure",
        "error": "failure",
        "detected": "detection",
        "detection": "detection",
        "alert": "detection",
        "signal": "detection",
    }
    for key, phase in mapping.items():
        if key in lowered:
            return phase
    return lowered or "other"


def _build_timeline(diagnosis, incident, evidence):
    change_entries = []
    failure_entries = []
    detection_entries = []
    for entry in diagnosis.get("timeline") or []:
        if not isinstance(entry, dict):
            continue
        item = dict(_to_plain(entry))
        item["phase"] = _phase_name(item.get("phase") or item.get("description"))
        if item["phase"] == "change":
            change_entries.append(item)
        elif item["phase"] == "failure":
            failure_entries.append(item)
        elif item["phase"] == "detection":
            detection_entries.append(item)
    root = diagnosis.get("root_cause") or {}
    evidence_items = [item for item in (evidence or []) if isinstance(item, dict)]

    if not change_entries:
        timestamp = root.get("onset_at")
        evidence_ids = []
        generic = {"unknown", "none", "n/a", "na", "undetermined", "unclear"}
        trigger = _first_text(root.get("trigger"))
        if trigger.lower() in generic:
            trigger = ""
        summary = _first_text(root.get("summary"))
        if summary.lower() in generic:
            summary = ""
        description = _first_text(
            trigger,
            summary,
            "repository history and configuration reviewed; no causal change established",
        )
        for item in evidence_items:
            source = str(item.get("source") or "")
            if source not in {"git_diff", "git_history"}:
                continue
            content = _evidence_plain_content(item)
            if not timestamp:
                timestamp = content.get("commit_date_utc") or content.get("date")
            if item.get("id") and item["id"] not in evidence_ids:
                evidence_ids.append(item["id"])
            if description:
                break
        if not timestamp:
            for item in evidence_items:
                if str(item.get("source") or "") in {"git_diff", "config"}:
                    timestamp = item.get("timestamp")
                    break
        if timestamp or description:
            change_entries.append(
                {
                    "timestamp": timestamp or "",
                    "phase": "change",
                    "description": f"Change: {_truncate_words(description, 300)}" if description else "Change: repository configuration changed.",
                    "evidence_ids": evidence_ids or list(root.get("evidence_ids") or [])[:2],
                }
            )

    if not failure_entries:
        failure = None
        for item in evidence_items:
            content = _evidence_plain_content(item)
            records = content.get("records")
            if not isinstance(records, list):
                continue
            source = str(item.get("source") or "")
            if source == "sql_select":
                for record in records:
                    if not isinstance(record, dict):
                        continue
                    passed = record.get("passed")
                    if passed is False or str(passed).lower() in {"false", "failed", "0"}:
                        name = (
                            record.get("metric_name")
                            or record.get("check_name")
                            or record.get("check")
                            or "check"
                        )
                        failure = {
                            "timestamp": record.get("recorded_at")
                            or item.get("timestamp")
                            or "",
                            "phase": "failure",
                            "description": (
                                f"Failure: {name} failed (metric_value "
                                f"{record.get('metric_value')} vs threshold {record.get('threshold')})."
                            ),
                            "evidence_ids": [item.get("id")] if item.get("id") else [],
                        }
                        break
                if failure:
                    break
            if source == "run_history":
                for record in records:
                    if not isinstance(record, dict):
                        continue
                    status = str(record.get("status") or "").lower()
                    if status in {"failed", "error", "failure"}:
                        failure = {
                            "timestamp": record.get("finished_at")
                            or record.get("started_at")
                            or item.get("timestamp")
                            or "",
                            "phase": "failure",
                            "description": (
                                f"Failure: run {record.get('run_id') or 'run'} status {status}"
                                + (
                                    f" ({record.get('error_message')})"
                                    if record.get("error_message")
                                    else ""
                                )
                                + "."
                            ),
                            "evidence_ids": [item.get("id")] if item.get("id") else [],
                        }
                        break
                if failure:
                    break
            if source == "logs":
                for record in records:
                    if not isinstance(record, dict):
                        continue
                    level = str(record.get("level") or "").upper()
                    if level in {"ERROR", "CRITICAL", "FATAL"}:
                        failure = {
                            "timestamp": record.get("ts") or record.get("timestamp") or item.get("timestamp") or "",
                            "phase": "failure",
                            "description": f"Failure: {_truncate_words(_first_text(record.get('message'), record.get('event')), 240)}",
                            "evidence_ids": [item.get("id")] if item.get("id") else [],
                        }
                        break
                if failure:
                    break
        if failure is None:
            failure = {
                "timestamp": incident.get("window", {}).get("start") if isinstance(incident.get("window"), dict) else "",
                "phase": "failure",
                "description": f"Failure: {_truncate_words(_first_text(incident.get('symptom'), root.get('summary')), 240)}",
                "evidence_ids": list(root.get("evidence_ids") or [])[:2],
            }
        failure_entries.append(failure)

    metadata = incident.get("metadata") if isinstance(incident.get("metadata"), dict) else {}
    signal = metadata.get("signal") if isinstance(metadata.get("signal"), dict) else {}
    signals = metadata.get("signals") if isinstance(metadata.get("signals"), list) else []
    first_signal = signals[0] if signals and isinstance(signals[0], dict) else {}
    has_signal_metadata = any(
        (
            metadata.get("signal_timestamp"),
            signal.get("timestamp"),
            first_signal.get("timestamp"),
            metadata.get("signal_name"),
            signal.get("name"),
            first_signal.get("name"),
        )
    )
    if detection_entries and not has_signal_metadata:
        detection_entries = detection_entries[:1]
    else:
        timestamp = _first_text(
            metadata.get("signal_timestamp"),
            signal.get("timestamp"),
            first_signal.get("timestamp"),
            incident.get("timestamp"),
        )
        signal_name = _first_text(
            metadata.get("signal_name"),
            signal.get("name"),
            first_signal.get("name"),
            incident.get("incident_id"),
        )
        detection_evidence_ids = [
            item.get("id")
            for item in evidence_items
            if str(item.get("source") or "") in {"metrics", "monitor"}
            and item.get("id")
        ][:2]
        if not detection_evidence_ids:
            detection_evidence_ids = list(root.get("evidence_ids") or [])[:1]
        detection_entries = [
            {
                "timestamp": timestamp or "",
                "phase": "detection",
                "description": (
                    f"Detection: signal {signal_name} detected "
                    f"{_truncate_words(_first_text(incident.get('symptom'), 'the incident'), 240)}."
                ),
                "evidence_ids": detection_evidence_ids,
            }
        ]

    def sort_phase(entries):
        def sort_key(item):
            parsed = _parse_iso(item.get("timestamp"))
            return (parsed is None, parsed.timestamp() if parsed else 0.0)

        return sorted(entries, key=sort_key)

    return (
        sort_phase(change_entries)
        + sort_phase(failure_entries)
        + sort_phase(detection_entries[:1])
    )


def build_approval_package(
    *,
    job_id,
    incident,
    diagnosis,
    evidence=None,
    hypotheses=None,
    trace_id=None,
    trace_link=None,
    trace_path=None,
    report_path=None,
    version=1,
    guidance=None,
    previous_version=None,
    previous_package_hash=None,
    created_at=None,
    package_id=None,
):
    diagnosis_dict = _to_plain(diagnosis) or {}
    incident_dict = _to_plain(incident) or {}
    incident_dict, _incident_stats = sanitize_payload(incident_dict)
    safe_guidance = redact_text(str(guidance)) if guidance else guidance
    evidence_list = _to_plain(
        evidence if evidence is not None else diagnosis_dict.get("evidence") or []
    )
    options = [_safe_option(item) for item in (diagnosis_dict.get("recommendations") or [])]
    next_checks = _to_plain(diagnosis_dict.get("next_checks") or [])
    timeline = _build_timeline(diagnosis_dict, incident_dict, evidence_list)
    rejected = _rejected_causes(diagnosis_dict, _to_plain(hypotheses or []))
    confidence = _to_plain(diagnosis_dict.get("confidence") or {})
    root = diagnosis_dict.get("root_cause") or {}
    summary_text = (
        root.get("summary")
        or incident_dict.get("symptom")
        or diagnosis_dict.get("decision_summary")
        or "Incident recorded."
    )
    mechanism = root.get("mechanism") or ""
    component = root.get("component") or ""
    why = summary_text
    if mechanism or component:
        parts = []
        if mechanism:
            parts.append(str(mechanism))
        if component:
            parts.append(f"component: {component}")
        why = "; ".join(parts)
    elif diagnosis_dict.get("decision_summary"):
        why = str(diagnosis_dict["decision_summary"])
    what_to_change = []
    for index, option in enumerate(options, start=1):
        target = option.get("target_file") or option.get("target_setting") or "human review"
        label = str(option.get("label") or "").strip()
        label_text = f" [{label}]" if label else ""
        what_to_change.append(
            f"Option {index} ({option.get('type')}){label_text}: {option.get('title')} -> {target} [NOT APPLIED]"
        )
        if option.get("verify_check"):
            what_to_change.append(
                f"Verify first for option {index}: {option.get('verify_check')}"
            )
    for check in next_checks:
        what_to_change.append(f"Next check: {check.get('description')}")
    if not what_to_change:
        verdict = str(diagnosis_dict.get("verdict") or "").lower()
        if verdict in {"false_alarm", "no_incident"}:
            what_to_change.append(
                "No change proposed; verdict is "
                f"{verdict}. Continue monitoring with the cited evidence."
            )
        else:
            what_to_change.append(
                "No repository change proposed; human review of the diagnosis and evidence is required."
            )
    risks = []
    for option in options:
        option_citations = _to_plain(option.get("citations") or [])
        option_evidence_ids = list(option.get("evidence_ids") or [])
        for index, risk in enumerate(option.get("risks") or []):
            matching = [
                item
                for item in option_citations
                if item.get("field") == f"risks[{index}]" or item.get("claim") == risk
            ]
            risks.append(
                {
                    "option_id": option.get("id"),
                    "option_title": option.get("title"),
                    "risk": risk,
                    "citations": matching,
                    "evidence_ids": [eid for item in matching for eid in (item.get("evidence_ids") or [])]
                    or option_evidence_ids,
                }
            )
    package_id = package_id or f"pkg-{job_id}"
    resolved_trace_id = trace_id or diagnosis_dict.get("trace_id")
    package = {
        "schema": APPROVAL_SCHEMA_ID,
        "schema_version": APPROVAL_SCHEMA_VERSION,
        "package_id": package_id,
        "package_version": int(version),
        "created_at": iso_z(created_at) if created_at else iso_z(utc_now()),
        "job_id": job_id,
        "incident_id": incident_dict.get("incident_id")
        or diagnosis_dict.get("incident_id"),
        "trace_id": resolved_trace_id,
        "trace_link": trace_link or f"/jobs/{job_id}/trace",
        "trace_path": trace_path,
        "report_path": report_path,
        "guidance": safe_guidance,
        "previous_package_version": previous_version,
        "previous_package_hash": previous_package_hash,
        "decision_schema": {
            "decisions": list(VALID_DECISIONS),
            "decision_log": "append-only JSONL inside the agent job folder",
            "approval_executes_changes": False,
        },
        "decision_log_path": f"approval_packages/{DECISION_LOG_NAME}",
        "decision_status": "pending_review",
        "applied": False,
        "executed": False,
        "summary": {
            "what_broke": str(summary_text),
            "why": str(why),
            "what_to_change": what_to_change,
            "confidence": confidence,
            "verdict": diagnosis_dict.get("verdict"),
            "severity": diagnosis_dict.get("severity"),
            "failure_domain": diagnosis_dict.get("failure_domain"),
        },
        "incident": incident_dict,
        "timeline": timeline,
        "evidence": evidence_list,
        "rejected_causes": rejected,
        "options": options,
        "risks": risks,
        "next_checks": next_checks,
        "diagnosis": diagnosis_dict,
        "trace": {
            "trace_id": resolved_trace_id,
            "link": trace_link or f"/jobs/{job_id}/trace",
            "path": trace_path,
            "job_id": job_id,
            "version": int(version),
        },
    }
    package["package_hash"] = compute_package_hash(package)
    package["package_hash_algorithm"] = "sha256"
    package["package_sha256"] = package["package_hash"]
    return package


def validate_approval_package(package):
    if not isinstance(package, dict):
        raise ApprovalValidationError("approval package must be a JSON object")
    required = (
        "schema",
        "schema_version",
        "package_id",
        "package_version",
        "package_hash",
        "summary",
        "incident",
        "timeline",
        "evidence",
        "rejected_causes",
        "options",
        "risks",
        "trace_link",
    )
    missing = [key for key in required if key not in package]
    if missing:
        raise ApprovalValidationError(
            f"approval package missing keys: {', '.join(missing)}"
        )
    if package.get("schema") != APPROVAL_SCHEMA_ID:
        raise ApprovalValidationError("unknown approval package schema")
    expected = compute_package_hash(package)
    if expected != package.get("package_hash"):
        raise ApprovalConflict("approval package hash mismatch")
    for option in package.get("options") or []:
        if option.get("applied"):
            raise ApprovalValidationError("approval package option must not be marked applied")
        diff = str(option.get("diff") or "")
        if diff and not diff.startswith("NOT APPLIED"):
            raise ApprovalValidationError("approval package diff must be labelled NOT APPLIED")
    if package.get("applied") or package.get("executed"):
        raise ApprovalValidationError("approval package must never be marked applied or executed")
    return True


def render_approval_report(package):
    package = _to_plain(package)
    summary = package.get("summary") or {}
    incident = package.get("incident") or {}
    confidence = summary.get("confidence") or {}
    version = package.get("package_version")
    incident_id = package.get("incident_id") or package.get("job_id")
    lines = [
        f"# Approval Package v{version} - {incident_id}",
        "",
        f"Schema `{package.get('schema')}` v{package.get('schema_version')} | "
        f"Package `{package.get('package_id')}` v{version} | Hash `{package.get('package_hash')}`",
        "",
        "## One-screen summary",
        "",
        f"- **What broke:** {summary.get('what_broke') or incident.get('symptom') or '-'}",
        f"- **Why:** {summary.get('why') or '-'}",
        "- **What to change:** "
        + ("; ".join(summary.get("what_to_change") or []) or "No change proposed."),
    ]
    if isinstance(confidence, dict):
        level = confidence.get("level") or "unknown"
        score = confidence.get("score")
        reasons = confidence.get("reasons") or []
        conf_text = f"{level}" + (f" ({score})" if score not in (None, "") else "")
        if reasons:
            conf_text += f" - {_truncate_words(reasons[0], 180)}"
    else:
        conf_text = str(confidence or "unknown")
    lines.append(f"- **Confidence:** {conf_text}")
    if package.get("guidance"):
        lines.append(f"- **Human guidance:** {redact_text(str(package.get('guidance')))}")
    lines.extend(
        [
            "",
            "## Incident",
            "",
            f"- ID: {incident.get('incident_id') or incident_id} | Symptom: {incident.get('symptom') or '-'}",
            f"- Services: {', '.join(str(item) for item in (incident.get('services') or [])) or '-'} | "
            f"Assets: {', '.join(str(item) for item in (incident.get('assets') or [])) or '-'}",
            f"- Severity: {incident.get('severity') or '-'} | Verdict: {summary.get('verdict') or '-'} | "
            f"Domain: {summary.get('failure_domain') or '-'}",
        ]
    )
    window = incident.get("window") or {}
    if isinstance(window, dict) and (window.get("start") or window.get("end")):
        lines.append(f"- Window: {window.get('start') or '-'} to {window.get('end') or '-'}")
    lines.extend(["", "## Timeline", ""])
    timeline = package.get("timeline") or []
    if not timeline:
        lines.append("- No timeline entries recorded.")
    for entry in timeline:
        evidence_ids = ", ".join(entry.get("evidence_ids") or [])
        lines.append(
            f"- {entry.get('timestamp') or '-'} [{entry.get('phase') or '-'}] "
            f"{entry.get('description') or ''}"
            + (f" (evidence: {evidence_ids})" if evidence_ids else "")
        )
    lines.extend(
        [
            "",
            "## Evidence",
            "",
            "- " + (
                ", ".join(
                    f"`{item.get('id')}` ({item.get('source') or '-'})"
                    for item in (package.get("evidence") or [])
                )
                or "No evidence items recorded."
            ),
            "- Raw evidence is in `package.json` under `evidence[]`.",
            "",
            "## Rejected causes",
            "",
        ]
    )
    rejected = package.get("rejected_causes") or []
    if not rejected:
        lines.append("- None recorded.")
    for item in rejected:
        evidence_ids = ", ".join(item.get("contradicting_evidence_ids") or [])
        lines.append(
            f"- `{item.get('hypothesis_id')}` {item.get('component') or '-'}: "
            f"{item.get('statement')} - rejected: {item.get('reason_rejected')}"
            + (f" (evidence: {evidence_ids})" if evidence_ids else "")
        )
    lines.extend(["", "## Options", ""])
    options = package.get("options") or []
    if not options:
        lines.append("- No remediation options proposed.")
    for option in options:
        evidence_ids = ", ".join(option.get("evidence_ids") or [])
        lines.append(
            f"### {option.get('id')} - {option.get('type')}: {option.get('title')}"
        )
        lines.append(
            f"- **Target:** `{option.get('target_file') or '-'}` | "
            f"`{option.get('target_setting') or '-'}` | "
            f"**Status:** NOT APPLIED (applied={bool(option.get('applied'))})"
        )
        if option.get("label"):
            lines.append(f"- **Label:** {option.get('label')}")
        if option.get("verify_check"):
            lines.append(f"- **Verify first:** {option.get('verify_check')}")
        lines.append(f"- **Why:** {option.get('why') or '-'}")
        lines.append(
            "- **Impacted (downstream lineage):** "
            + (", ".join(option.get("impacted_components") or []) or "none")
        )
        lines.append(
            "- **Validation:** "
            + (" | ".join(option.get("validation_steps") or []) or "-")
        )
        lines.append(
            "- **Rollback:** " + (" | ".join(option.get("rollback_steps") or []) or "-")
        )
        lines.append(f"- **If nothing is done:** {option.get('if_nothing_done') or '-'}")
        lines.append(f"- **Evidence IDs:** {evidence_ids or 'none'}")
        lines.append("- **Proposed diff (NOT APPLIED):**")
        lines.append("")
        lines.append("```diff")
        lines.append(str(option.get("diff") or "NOT APPLIED"))
        lines.append("```")
        lines.append("")
    if package.get("next_checks"):
        lines.extend(["## Next checks", ""])
        for check in package.get("next_checks") or []:
            lines.append(
                f"- {check.get('id')}: {check.get('description')}"
                + (f" - {check.get('how_to_get')}" if check.get("how_to_get") else "")
            )
        lines.append("")
    lines.extend(["## Risks", ""])
    risks = package.get("risks") or []
    if not risks:
        lines.append("- None recorded.")
    for item in risks:
        evidence_ids = ", ".join(item.get("evidence_ids") or [])
        lines.append(
            f"- {item.get('option_id')}: {item.get('risk')}"
            + (f" (evidence: {evidence_ids})" if evidence_ids else "")
        )
    lines.extend(
        [
            "",
            "## Trace link",
            "",
            f"- Trace ID: `{package.get('trace_id')}`",
            f"- Trace: `{package.get('trace_link')}` (`{package.get('trace_path')}`)",
            "",
            f"Gate: decisions are approve, reject, or send_back with a comment. "
            f"Approve/reject only append to `{package.get('decision_log_path')}`; "
            "nothing is executed or applied.",
            "",
        ]
    )
    return "\n".join(lines)


class ApprovalPackageStore:
    def __init__(self, job_dir, job_id=None):
        self.job_dir = Path(job_dir).resolve()
        self.job_id = job_id
        self.packages_dir = self.job_dir / "approval_packages"
        self.decision_log_path = self.packages_dir / DECISION_LOG_NAME
        self._lock = threading.Lock()

    def version_dir(self, version):
        try:
            value = int(version)
        except (TypeError, ValueError) as exc:
            raise ApprovalValidationError("package version must be an integer") from exc
        if value < 1:
            raise ApprovalValidationError("package version must be >= 1")
        path = (self.packages_dir / f"v{value}").resolve()
        try:
            path.relative_to(self.job_dir)
        except ValueError as exc:
            raise ApprovalValidationError("package path escapes agent folder") from exc
        return path

    def versions(self):
        if not self.packages_dir.is_dir():
            return []
        versions = []
        for path in self.packages_dir.iterdir():
            if not path.is_dir():
                continue
            name = path.name
            if name.startswith("v") and name[1:].isdigit():
                versions.append(int(name[1:]))
        return sorted(versions)

    def latest_version(self):
        versions = self.versions()
        return versions[-1] if versions else None

    def resolve_version(self, version=None):
        if version is None:
            latest = self.latest_version()
            if latest is None:
                raise ApprovalNotFound("approval package not found")
            return latest
        value = int(version)
        if value not in self.versions():
            raise ApprovalNotFound(f"approval package version v{value} not found")
        return value

    def package_path(self, version):
        return self.version_dir(version) / "package.json"

    def report_path(self, version):
        return self.version_dir(version) / "report.md"

    def save_package(self, version, package, report_markdown):
        directory = self.version_dir(version)
        directory.mkdir(parents=True, exist_ok=True)
        package_file = directory / "package.json"
        report_file = directory / "report.md"
        package_file.write_text(
            json.dumps(_to_plain(package), indent=2, sort_keys=True, default=str) + "\n",
            encoding="utf-8",
        )
        report_file.write_text(str(report_markdown), encoding="utf-8")
        return package_file, report_file

    def write_artifact_text(self, version, name, text):
        safe_name = Path(str(name)).name
        if safe_name != str(name) or safe_name in {"", ".", ".."}:
            raise ApprovalValidationError("artifact name must be a simple file name")
        directory = self.version_dir(version)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / safe_name
        path.write_text(str(text), encoding="utf-8")
        return path

    def copy_artifact(self, version, name, source_path):
        safe_name = Path(str(name)).name
        if safe_name != str(name) or safe_name in {"", ".", ".."}:
            raise ApprovalValidationError("artifact name must be a simple file name")
        source = Path(source_path)
        if not source.is_file():
            return None
        directory = self.version_dir(version)
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / safe_name
        target.write_bytes(source.read_bytes())
        return target

    def load_package(self, version=None):
        resolved = self.resolve_version(version)
        path = self.package_path(resolved)
        if not path.is_file():
            raise ApprovalNotFound(f"approval package v{resolved} not found")
        try:
            package = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ApprovalValidationError(f"invalid approval package: {exc}") from exc
        validate_approval_package(package)
        return resolved, package

    def load_report(self, version=None):
        resolved = self.resolve_version(version)
        path = self.report_path(resolved)
        if not path.is_file():
            raise ApprovalNotFound(f"approval report v{resolved} not found")
        return resolved, path.read_text(encoding="utf-8")

    def append_decision(self, record):
        with self._lock:
            self.packages_dir.mkdir(parents=True, exist_ok=True)
            payload = _to_plain(record)
            line = json.dumps(payload, sort_keys=True, default=str) + "\n"
            with self.decision_log_path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())
        return payload

    def read_decisions(self):
        if not self.decision_log_path.is_file():
            return []
        entries = []
        for raw in self.decision_log_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                entries.append(parsed)
        return entries

    def decision_log_relative(self):
        try:
            return self.decision_log_path.relative_to(self.job_dir).as_posix()
        except ValueError:
            return f"approval_packages/{DECISION_LOG_NAME}"

    def relative_to_job(self, path):
        try:
            return Path(path).resolve().relative_to(self.job_dir).as_posix()
        except (OSError, ValueError):
            return str(path)
