import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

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
    reviewer = str(payload.get("reviewer") or "").strip()
    if not reviewer:
        raise ApprovalValidationError("reviewer is required")
    if len(reviewer) > 200:
        raise ApprovalValidationError("reviewer must be at most 200 characters")
    decision = normalize_decision(
        payload.get("decision") or payload.get("action") or payload.get("gate_decision")
    )
    comment = str(payload.get("comment") or payload.get("note") or "").strip()
    if decision == "send_back" and not comment:
        raise ApprovalValidationError("send_back requires a comment")
    if len(comment) > 4000:
        raise ApprovalValidationError("comment must be at most 4000 characters")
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
    seen = set()

    def add(item, fallback_reason):
        if not isinstance(item, dict):
            return
        key = (
            str(item.get("hypothesis_id") or ""),
            str(item.get("statement") or ""),
        )
        if key in seen:
            return
        seen.add(key)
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
    evidence_list = _to_plain(
        evidence if evidence is not None else diagnosis_dict.get("evidence") or []
    )
    options = [_safe_option(item) for item in (diagnosis_dict.get("recommendations") or [])]
    next_checks = _to_plain(diagnosis_dict.get("next_checks") or [])
    timeline = _to_plain(diagnosis_dict.get("timeline") or [])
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
        what_to_change.append(
            f"Option {index} ({option.get('type')}): {option.get('title')} -> {target} [NOT APPLIED]"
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
        "guidance": guidance,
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
    lines = [
        f"# Approval Package v{version} - {package.get('incident_id') or package.get('job_id')}",
        "",
        f"Schema `{package.get('schema')}` v{package.get('schema_version')} | "
        f"Package `{package.get('package_id')}` v{version} | "
        f"Hash `{package.get('package_hash')}`",
        "",
        "## One-screen summary",
        "",
        f"**What broke:** {summary.get('what_broke') or incident.get('symptom') or '-'}",
        "",
        f"**Why:** {summary.get('why') or '-'}",
        "",
        f"**Verdict:** {summary.get('verdict') or '-'} | "
        f"**Severity:** {summary.get('severity') or '-'} | "
        f"**Domain:** {summary.get('failure_domain') or '-'}",
        "",
        "**What to change:**",
    ]
    for item in summary.get("what_to_change") or []:
        lines.append(f"- {item}")
    confidence_level = confidence.get("level") if isinstance(confidence, dict) else confidence
    confidence_score = confidence.get("score") if isinstance(confidence, dict) else ""
    lines.extend(
        [
            "",
            f"**Confidence:** {confidence_level or 'unknown'}"
            + (f" ({confidence_score})" if confidence_score not in (None, "") else ""),
        ]
    )
    if isinstance(confidence, dict):
        for reason in confidence.get("reasons") or []:
            lines.append(f"- {reason}")
    if package.get("guidance"):
        lines.extend(["", f"**Human guidance for this version:** {package.get('guidance')}"])
    if package.get("previous_package_version"):
        lines.append(
            f"**Previous package version:** v{package.get('previous_package_version')} "
            f"({package.get('previous_package_hash')})"
        )
    lines.extend(
        [
            "",
            "## Incident",
            "",
            f"- Incident ID: {incident.get('incident_id') or package.get('incident_id')}",
            f"- Symptom: {incident.get('symptom') or '-'}",
            f"- Services: {', '.join(str(item) for item in (incident.get('services') or [])) or '-'}",
            f"- Assets: {', '.join(str(item) for item in (incident.get('assets') or [])) or '-'}",
            f"- Severity: {incident.get('severity') or '-'}",
            f"- Window: {json.dumps(incident.get('window') or {}, sort_keys=True)}",
            "",
            "## Timeline",
            "",
        ]
    )
    timeline = package.get("timeline") or []
    if not timeline:
        lines.append("- No timeline entries were recorded.")
    for entry in timeline:
        timestamp = entry.get("timestamp")
        phase = entry.get("phase")
        description = entry.get("description") or entry.get("claim") or ""
        evidence_ids = ", ".join(entry.get("evidence_ids") or [])
        lines.append(
            f"- {timestamp} [{phase}] {description}"
            + (f" (evidence: {evidence_ids})" if evidence_ids else "")
        )
    lines.extend(["", "## Evidence", ""])
    evidence_items = package.get("evidence") or []
    if not evidence_items:
        lines.append("- No evidence items were recorded.")
    for item in evidence_items:
        evidence_id = item.get("id")
        source = item.get("source")
        timestamp = item.get("timestamp")
        sha = item.get("sha256")
        flags = item.get("injection_flags") or []
        content = item.get("masked_content", item.get("content"))
        preview = json.dumps(_to_plain(content), sort_keys=True, default=str)
        if len(preview) > 500:
            preview = preview[:500] + "...[truncated]"
        lines.append(
            f"- `{evidence_id}` source={source} time={timestamp} sha256={sha}"
            + (f" injection_flags={flags}" if flags else "")
        )
        lines.append(f"  - content: {preview}")
    lines.extend(["", "## Rejected causes", ""])
    rejected = package.get("rejected_causes") or []
    if not rejected:
        lines.append("- No rejected causes were recorded.")
    for item in rejected:
        lines.append(
            f"- **{item.get('hypothesis_id')}** ({item.get('component') or '-'}, "
            f"{item.get('failure_domain') or '-'}): {item.get('statement')}"
        )
        lines.append(f"  - Reason rejected: {item.get('reason_rejected')}")
        if item.get("contradicting_evidence_ids"):
            lines.append(
                "  - Contradicting evidence: "
                + ", ".join(item.get("contradicting_evidence_ids") or [])
            )
        if item.get("evidence_quote"):
            lines.append(f"  - Quote: {item.get('evidence_quote')}")
    lines.extend(["", "## Options", ""])
    options = package.get("options") or []
    if not options:
        lines.append("- No remediation options were proposed.")
    for option in options:
        lines.append(
            f"### Option {option.get('id')} - {option.get('type')}: {option.get('title')}"
        )
        lines.append(
            f"- **Target file:** `{option.get('target_file') or '-'}` | "
            f"**Target setting:** `{option.get('target_setting') or '-'}`"
        )
        lines.append(
            f"- **Diff status:** {option.get('diff_label') or 'NOT APPLIED'} | "
            f"applied={bool(option.get('applied'))}"
        )
        if option.get("safe") is False:
            lines.append(f"- **Unsafe:** {option.get('unsafe_reason') or 'marked unsafe'}")
        lines.append(f"- **Why:** {option.get('why')}")
        lines.append(
            "- **Impacted components (lineage):** "
            + (", ".join(option.get("impacted_components") or []) or "-")
        )
        lines.append("- **Risks:**")
        for risk in option.get("risks") or []:
            lines.append(f"  - {risk}")
        lines.append("- **Validation steps:**")
        for step in option.get("validation_steps") or []:
            lines.append(f"  - {step}")
        lines.append("- **Rollback steps:**")
        for step in option.get("rollback_steps") or []:
            lines.append(f"  - {step}")
        lines.append(f"- **If nothing is done:** {option.get('if_nothing_done')}")
        if option.get("citations"):
            lines.append("- **Citations:**")
            for citation in option.get("citations") or []:
                lines.append(
                    f"  - [{citation.get('field')}] {citation.get('claim')} "
                    f"(evidence: {', '.join(citation.get('evidence_ids') or [])}; "
                    f"quote: {citation.get('evidence_quote')!r})"
                )
        lines.append("- **Proposed diff (NOT APPLIED):**")
        lines.append("")
        lines.append("```diff")
        lines.append(str(option.get("diff") or "NOT APPLIED"))
        lines.append("```")
        lines.append("")
    if package.get("next_checks"):
        lines.append("## Next checks")
        lines.append("")
        for check in package.get("next_checks") or []:
            lines.append(f"- **{check.get('id')}**: {check.get('description')}")
            if check.get("how_to_get"):
                lines.append(f"  - How: {check.get('how_to_get')}")
        lines.append("")
    lines.extend(["## Risks", ""])
    risks = package.get("risks") or []
    if not risks:
        lines.append("- No option risks were recorded.")
    for item in risks:
        lines.append(
            f"- [{item.get('option_id')}] {item.get('risk')}"
            + (
                f" (evidence: {', '.join(item.get('evidence_ids') or [])})"
                if item.get("evidence_ids")
                else ""
            )
        )
    lines.extend(
        [
            "",
            "## Trace link",
            "",
            f"- Trace ID: `{package.get('trace_id')}`",
            f"- Trace link: `{package.get('trace_link')}`",
            f"- Trace path: `{package.get('trace_path')}`",
            f"- Report path: `{package.get('report_path')}`",
            "",
            "## Gate",
            "",
            "- Decisions: approve, reject, or send_back with a comment.",
            "- Approve/reject only append a decision log entry; nothing is executed or applied.",
            f"- Decision log: `{package.get('decision_log_path')}`",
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
