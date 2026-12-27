"""Saved-job replay helpers for the Incident Agent HTML console.

Reads only saved job artifacts under runtime/agent_runs. Replay decisions are
kept in a separate append-only log so original job artifacts stay untouched.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from safety.masking import mask_text, redact_text

JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
EVIDENCE_ID_RE = re.compile(r"ev:[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+")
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
DECISION_STATUS = {
    "approve": "approved",
    "reject": "rejected",
    "send_back": "sent_back",
}

_DECISION_LOCK = threading.Lock()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def iso_mtime(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat().replace(
            "+00:00", "Z"
        )
    except OSError:
        return None


def clean_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, dict) and "value" in value and len(value) <= 3:
        return str(value.get("value"))
    return str(value)


def normalize_evidence(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    evidence_id = item.get("id") or item.get("evidence_id")
    if not evidence_id:
        return None
    return {
        "id": str(evidence_id),
        "source": item.get("source"),
        "arguments": item.get("arguments") or {},
        "timestamp": item.get("timestamp"),
        "sha256": item.get("sha256"),
        "injection_flags": item.get("injection_flags") or [],
        "masked_content": item.get("masked_content", item.get("content")),
    }


def load_trace(path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    if not path.is_file():
        return events
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return events
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        clean = dict(data)
        clean.pop("settings", None)
        clean.pop("evidence", None)
        events.append(clean)
    return events


def read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if not path.is_file():
        return records
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return records
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            records.append(item)
    return records


def extract_lineage(events: list[dict[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for event in events:
        attributes = event.get("attributes")
        if not isinstance(attributes, dict):
            continue
        lineage = attributes.get("lineage")
        if isinstance(lineage, dict) and (lineage.get("nodes") or lineage.get("edges")):
            found = lineage
    if found is None:
        return {"available": False, "nodes": [], "edges": [], "seeds": [], "upstream_order": []}
    result = dict(found)
    result["available"] = bool(result.get("available", True))
    result.setdefault("nodes", [])
    result.setdefault("edges", [])
    result.setdefault("seeds", [])
    result.setdefault("upstream_order", [])
    return result


def extract_evidence_ids(value: Any) -> list[str]:
    if isinstance(value, list):
        output: list[str] = []
        for item in value:
            output.extend(extract_evidence_ids(item))
        return output
    if isinstance(value, str):
        return EVIDENCE_ID_RE.findall(value)
    return []


def replay_hypotheses(
    diagnosis: dict[str, Any] | None,
    package: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_statements: set[str] = set()

    def add(item: dict[str, Any], status: str) -> None:
        if not isinstance(item, dict):
            return
        record_id = str(item.get("hypothesis_id") or item.get("id") or "").strip()
        statement = " ".join(str(item.get("statement") or "").split())
        key_id = record_id.casefold()
        key_statement = statement.casefold()
        if key_id and key_id in seen_ids:
            return
        if key_statement and key_statement in seen_statements:
            return
        if key_id:
            seen_ids.add(key_id)
        if key_statement:
            seen_statements.add(key_statement)
        generated_id = record_id or f"replay-hyp-{len(output) + 1}"
        output.append(
            {
                "id": generated_id,
                "hypothesis_id": generated_id,
                "statement": statement,
                "failure_domain": item.get("failure_domain"),
                "component": item.get("component"),
                "mechanism": item.get("mechanism"),
                "trigger": item.get("trigger"),
                "status": status,
                "supporting_evidence_ids": list(item.get("supporting_evidence_ids") or []),
                "contradicting_evidence_ids": list(
                    item.get("contradicting_evidence_ids") or []
                ),
                "reason_rejected": item.get("reason_rejected")
                or item.get("rejection_reason")
                or "",
                "rejection_reason": item.get("rejection_reason")
                or item.get("reason_rejected")
                or "",
                "evidence_quote": item.get("evidence_quote") or "",
                "score": item.get("score_at_rejection")
                if status == "rejected"
                else item.get("score"),
                "generator": item.get("generator") or "diagnosis",
            }
        )

    diagnosis = diagnosis or {}
    root = diagnosis.get("root_cause") if isinstance(diagnosis.get("root_cause"), dict) else {}
    root_summary = " ".join(str(root.get("summary") or "").split())
    if root_summary or root.get("component"):
        add(
            {
                "id": "hyp-selected-cause",
                "hypothesis_id": "hyp-selected-cause",
                "statement": root_summary or clean_text(root.get("mechanism")),
                "failure_domain": diagnosis.get("failure_domain"),
                "component": root.get("component"),
                "mechanism": root.get("mechanism"),
                "trigger": root.get("trigger"),
                "supporting_evidence_ids": list(root.get("evidence_ids") or []),
                "generator": "diagnosis",
            },
            "selected",
        )
    for item in diagnosis.get("rejected_hypotheses") or []:
        add(item, "rejected")
    if isinstance(package, dict):
        for item in package.get("rejected_causes") or []:
            add(item, "rejected")
    return output


def approval_versions(job_dir: Path) -> list[int]:
    root = job_dir / "approval_packages"
    if not root.is_dir():
        return []
    versions: list[int] = []
    for child in root.iterdir():
        match = re.match(r"^v(\d+)$", child.name)
        if match and (child / "package.json").is_file():
            versions.append(int(match.group(1)))
    return sorted(versions)


def latest_raw_package(job_dir: Path) -> tuple[int | None, dict[str, Any] | None]:
    versions = approval_versions(job_dir)
    if not versions:
        return None, None
    version = max(versions)
    package = read_json(job_dir / "approval_packages" / f"v{version}" / "package.json")
    return version, package if isinstance(package, dict) else None


def saved_job_dir(root: Path, job_id: str) -> Path | None:
    if not JOB_ID_RE.match(job_id or ""):
        return None
    base = root.resolve()
    candidate = (base / job_id).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        return None
    return candidate if candidate.is_dir() else None


def replay_decision_path(workspace_root: Path, job_id: str) -> Path:
    return workspace_root.resolve() / "runtime" / "console_replay_decisions" / f"{job_id}.jsonl"


def combined_decisions(workspace_root: Path, job_id: str, job_dir: Path) -> list[dict[str, Any]]:
    original = read_jsonl(job_dir / "approval_packages" / "decision_log.jsonl")
    replay = read_jsonl(replay_decision_path(workspace_root, job_id))
    return original + replay


def replay_summary(workspace_root: Path, job_dir: Path) -> dict[str, Any] | None:
    job_id = job_dir.name
    if not JOB_ID_RE.match(job_id) or not job_id.startswith("job-"):
        return None
    incident = read_json(job_dir / "incident.json")
    diagnosis = read_json(job_dir / "diagnosis.json")
    if not isinstance(incident, dict) and not isinstance(diagnosis, dict):
        return None
    incident = incident if isinstance(incident, dict) else {}
    diagnosis = diagnosis if isinstance(diagnosis, dict) else {}
    confidence = diagnosis.get("confidence") if isinstance(diagnosis.get("confidence"), dict) else {}
    version, _package = latest_raw_package(job_dir)
    updated = iso_mtime(job_dir / "diagnosis.json") or iso_mtime(job_dir)
    return {
        "job_id": job_id,
        "status": "completed" if diagnosis else "failed",
        "created_at": iso_mtime(job_dir / "incident.json") or updated,
        "updated_at": updated,
        "incident_id": incident.get("incident_id") or diagnosis.get("incident_id"),
        "symptom": incident.get("symptom"),
        "verdict": clean_text(diagnosis.get("verdict")) or None,
        "failure_domain": clean_text(diagnosis.get("failure_domain")) or None,
        "severity": clean_text(diagnosis.get("severity")) or None,
        "confidence": clean_text(confidence.get("level")) or None,
        "approval_package_version": version,
        "replay": True,
        "source": "saved",
    }


def list_replay_summaries(workspace_root: Path, replay_root: Path) -> list[dict[str, Any]]:
    root = replay_root.resolve()
    if not root.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for child in root.iterdir():
        if not child.is_dir():
            continue
        summary = replay_summary(workspace_root, child)
        if summary:
            rows.append(summary)
    rows.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
    return rows


def build_replay_snapshot(
    workspace_root: Path,
    replay_root: Path,
    job_id: str,
    reason: str,
) -> dict[str, Any] | None:
    job_dir = saved_job_dir(replay_root, job_id)
    if job_dir is None:
        return None
    incident = read_json(job_dir / "incident.json")
    incident = incident if isinstance(incident, dict) else {}
    diagnosis = read_json(job_dir / "diagnosis.json")
    diagnosis = diagnosis if isinstance(diagnosis, dict) else None
    trace = load_trace(job_dir / "trace.jsonl")
    version, raw_package = latest_raw_package(job_dir)
    evidence: list[dict[str, Any]] = []
    if diagnosis and isinstance(diagnosis.get("evidence"), list):
        for item in diagnosis["evidence"]:
            normalized = normalize_evidence(item)
            if normalized:
                evidence.append(normalized)
    metadata = diagnosis.get("metadata") if diagnosis and isinstance(diagnosis.get("metadata"), dict) else {}
    signals: list[Any] = []
    metadata_incident = incident.get("metadata") if isinstance(incident.get("metadata"), dict) else {}
    if isinstance(metadata_incident.get("signals"), list):
        signals = list(metadata_incident["signals"])
    elif isinstance(metadata_incident.get("signal"), dict):
        signals = [metadata_incident["signal"]]
    trace_id = diagnosis.get("trace_id") if diagnosis else None
    if not trace_id:
        for event in trace:
            if event.get("trace_id"):
                trace_id = event.get("trace_id")
                break
    state = None
    for event in trace:
        if event.get("state"):
            state = event.get("state")
    status = "completed" if diagnosis else "failed"
    error = None
    if diagnosis is None:
        error = {
            "type": "ReplayIncomplete",
            "message": "This saved job has no diagnosis.json; showing incident and trace only.",
        }
    updated = (
        iso_mtime(job_dir / "diagnosis.json")
        or iso_mtime(job_dir / "trace.jsonl")
        or iso_mtime(job_dir)
    )
    return {
        "job_id": job_id,
        "status": status,
        "created_at": iso_mtime(job_dir / "incident.json") or updated,
        "updated_at": updated,
        "started_at": trace[0].get("timestamp") if trace else None,
        "finished_at": updated if status == "completed" else None,
        "state": state,
        "incident": incident,
        "signals": signals,
        "trace_id": trace_id,
        "trace_events": trace,
        "hypotheses": replay_hypotheses(diagnosis, raw_package),
        "evidence": evidence,
        "lineage": extract_lineage(trace),
        "diagnosis": diagnosis,
        "error": error,
        "trace_path": None,
        "diagnosis_path": None,
        "model_responses_path": None,
        "stopped_reason": metadata.get("stop_reason") or "",
        "tool_calls": metadata.get("tool_calls"),
        "tokens_used": metadata.get("tokens_used"),
        "tokens_by_step": metadata.get("tokens_by_step") or {},
        "approval_package_version": version,
        "approval_package_path": None,
        "approval_report_path": None,
        "approval_decision_log_path": None,
        "approval_package_error": None,
        "replay": True,
        "source": "saved",
        "replay_reason": reason,
    }


def replay_package_view(
    workspace_root: Path,
    replay_root: Path,
    job_id: str,
    version: int | None = None,
) -> dict[str, Any] | None:
    job_dir = saved_job_dir(replay_root, job_id)
    if job_dir is None:
        return None
    versions = approval_versions(job_dir)
    if not versions:
        return None
    resolved = int(version) if version is not None else max(versions)
    if resolved not in versions:
        return None
    package = read_json(job_dir / "approval_packages" / f"v{resolved}" / "package.json")
    if not isinstance(package, dict):
        return None
    decisions = combined_decisions(workspace_root, job_id, job_dir)
    package_id = package.get("package_id") or f"pkg-{job_id}"
    package_decisions = [
        item
        for item in decisions
        if item.get("package_id") == package_id
        and _int_or_none(item.get("package_version")) == resolved
    ]
    latest = package_decisions[-1] if package_decisions else None
    view = dict(package)
    view.update(
        {
            "decisions": decisions,
            "package_decisions": package_decisions,
            "latest_decision": latest,
            "decision_status": DECISION_STATUS.get(
                str(latest.get("decision") if latest else ""), "pending_review"
            ),
            "decision_log_path": "approval_packages/decision_log.jsonl",
            "decision_log_file": "runtime/console_replay_decisions/"
            f"{job_id}.jsonl",
            "report_url": f"/api/jobs/{job_id}/approval-package/report?version={resolved}",
            "report_path": None,
            "package_path": None,
            "available_versions": versions,
            "applied": False,
            "executed": False,
            "replay": True,
            "source": "saved",
        }
    )
    return view


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def normalize_decision(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("decision payload must be a JSON object")
    reviewer_raw = str(payload.get("reviewer") or "").strip()
    if not reviewer_raw:
        raise ValueError("reviewer is required")
    if len(reviewer_raw) > 200:
        raise ValueError("reviewer must be at most 200 characters")
    reviewer = mask_text(reviewer_raw, mask_names=False)
    raw = str(
        payload.get("decision")
        or payload.get("action")
        or payload.get("gate_decision")
        or ""
    ).strip().lower().replace(" ", "_")
    decision = DECISION_ALIASES.get(raw)
    if not decision:
        raise ValueError("decision must be one of: approve, reject, send_back")
    comment_raw = str(payload.get("comment") or payload.get("note") or "").strip()
    if decision == "send_back" and not comment_raw:
        raise ValueError("send_back requires a comment")
    if len(comment_raw) > 4000:
        raise ValueError("comment must be at most 4000 characters")
    comment = redact_text(comment_raw)
    return {
        "decision": decision,
        "reviewer": reviewer,
        "comment": comment,
        "package_hash": payload.get("package_hash") or payload.get("package_sha256"),
        "package_version": payload.get("package_version", payload.get("version")),
    }


def append_replay_decision(
    workspace_root: Path,
    replay_root: Path,
    job_id: str,
    payload: Any,
) -> tuple[int, dict[str, Any]]:
    job_dir = saved_job_dir(replay_root, job_id)
    if job_dir is None:
        return 404, {"detail": "job not found", "replay": True}
    try:
        normalized = normalize_decision(payload)
    except ValueError as exc:
        return 400, {"detail": str(exc), "replay": True}
    requested = _int_or_none(normalized.get("package_version"))
    package_view = replay_package_view(workspace_root, replay_root, job_id, requested)
    if package_view is None:
        return 404, {"detail": "approval package not found", "replay": True}
    version = int(package_view.get("package_version") or 0)
    package_id = package_view.get("package_id") or f"pkg-{job_id}"
    actual_hash = package_view.get("package_hash")
    if normalized.get("package_hash") and str(normalized["package_hash"]) != str(actual_hash):
        return 409, {
            "detail": "package_hash does not match current approval package",
            "replay": True,
        }
    existing = [
        item
        for item in package_view.get("package_decisions") or []
        if item.get("package_id") == package_id
        and _int_or_none(item.get("package_version")) == version
    ]
    if existing:
        return 409, {
            "detail": f"approval package v{version} already has decision "
            f"{existing[-1].get('decision')}",
            "replay": True,
        }
    decision = normalized["decision"]
    decided_at = utc_now()
    record = {
        "decision_id": f"dec-replay-{uuid.uuid4().hex[:12]}",
        "decision": decision,
        "reviewer": normalized["reviewer"],
        "time": decided_at,
        "timestamp": decided_at,
        "comment": normalized["comment"],
        "package_id": package_id,
        "package_version": version,
        "package_hash": actual_hash,
        "package_sha256": actual_hash,
        "job_id": job_id,
        "applied": False,
        "executed": False,
        "files_modified": [],
        "tables_modified": [],
        "decision_log_path": "runtime/console_replay_decisions/" f"{job_id}.jsonl",
        "approval_executes_changes": False,
        "replay": True,
        "replay_note": "Recorded in the local replay decision log. Nothing was applied.",
    }
    path = replay_decision_path(workspace_root, job_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _DECISION_LOCK:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
    decisions = combined_decisions(workspace_root, job_id, job_dir)
    response = {
        "decision": record,
        "decision_status": DECISION_STATUS[decision],
        "package_id": package_id,
        "package_version": version,
        "package_hash": actual_hash,
        "package_sha256": actual_hash,
        "rerun": False,
        "guidance": normalized["comment"] if decision == "send_back" else None,
        "applied": False,
        "executed": False,
        "executed_actions": [],
        "files_modified": [],
        "tables_modified": [],
        "nothing_applied": True,
        "decision_log_path": "runtime/console_replay_decisions/" f"{job_id}.jsonl",
        "decisions": decisions,
        "replay": True,
        "replay_note": "Replay records the decision only; nothing is applied or rerun.",
    }
    if decision == "send_back":
        response["replay_note"] = (
            "Replay records the send back only. It cannot rerun the investigation "
            "or create a new package version."
        )
    return 200, response


def replay_report(replay_root: Path, job_id: str, version: int | None = None) -> tuple[int, str]:
    job_dir = saved_job_dir(replay_root, job_id)
    if job_dir is None:
        return 404, ""
    versions = approval_versions(job_dir)
    if not versions:
        return 404, ""
    resolved = int(version) if version is not None else max(versions)
    if resolved not in versions:
        return 404, ""
    report_path = job_dir / "approval_packages" / f"v{resolved}" / "report.md"
    if not report_path.is_file():
        return 404, ""
    try:
        return 200, report_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 500, ""
