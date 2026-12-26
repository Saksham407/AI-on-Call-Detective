import json
import re

from agent.grouping import signal_run_id


RUN_ID_FIELD_NAMES = {
    "run_id",
    "pipeline_run_id",
    "runid",
    "job_run_id",
    "run_key",
}
MISSING_RECORD_TYPES = ("run_history", "checks", "logs")


def _as_list(value):
    if isinstance(value, (list, tuple)):
        return [item for item in value if item is not None]
    if value is None:
        return []
    return [value]


def _clean_run_id(value):
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or "")).strip()
    return text[:160]


def _sql_literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def _record_run_ids(value, depth=0):
    found = []
    if depth > 6:
        return found
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = str(key).strip().lower()
            if normalized in RUN_ID_FIELD_NAMES:
                if isinstance(item, (str, int, float)) and not isinstance(item, bool):
                    text = _clean_run_id(item)
                    if text:
                        found.append(text)
            elif isinstance(item, (dict, list, tuple)):
                found.extend(_record_run_ids(item, depth + 1))
    elif isinstance(value, (list, tuple)):
        for item in value[:80]:
            found.extend(_record_run_ids(item, depth + 1))
    return found


def _unwrap_content(evidence):
    if not isinstance(evidence, dict):
        return None
    content = evidence.get("masked_content")
    if content is None:
        content = evidence.get("content")
    if isinstance(content, dict) and content.get("trust") == "untrusted" and "data" in content:
        content = content["data"]
    if isinstance(content, dict) and "data" in content and isinstance(content["data"], dict):
        if "records" not in content and "rows" not in content and "available" not in content:
            content = content["data"]
    return content


def _evidence_records(evidence):
    content = _unwrap_content(evidence)
    if isinstance(content, dict):
        for key in ("records", "rows"):
            value = content.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        lines = content.get("lines")
        if isinstance(lines, list):
            return [{"line": item} for item in lines if isinstance(item, (str, int, float))]
        return [content] if content else []
    if isinstance(content, list):
        return [item for item in content if isinstance(item, dict)]
    return []


def _category_for(evidence, purpose_by_id):
    if not isinstance(evidence, dict):
        return None
    source = str(evidence.get("source") or "").strip().lower()
    purpose = str(purpose_by_id.get(evidence.get("id")) or "").strip().lower()
    if source == "run_history" or purpose == "run_history":
        return "run_history"
    if source == "logs" or purpose in {"error_logs", "failed_run_logs"}:
        return "logs"
    if source in {"failed_checks", "quality_checks", "checks"} or purpose in {
        "failed_checks",
        "quality_checks",
    }:
        return "checks"
    if source == "sql_select":
        arguments = evidence.get("arguments") if isinstance(evidence.get("arguments"), dict) else {}
        sql = str(arguments.get("sql") or "").lower()
        if any(
            token in sql
            for token in (
                "passed",
                "check",
                "quality",
                "run_id",
            )
        ):
            return "checks"
    return None


def _record_matches_run(record, run_id):
    if not isinstance(record, dict):
        return False
    if run_id in _record_run_ids(record):
        return True
    try:
        text = json.dumps(record, sort_keys=True, default=str)
    except Exception:
        text = str(record)
    return bool(
        re.search(
            r"(?<![A-Za-z0-9_-])" + re.escape(run_id) + r"(?![A-Za-z0-9_-])",
            text,
        )
    )


def _profile_identifiers(profile):
    def table(key, fallback):
        value = profile.table(key) if profile is not None else ""
        return value or fallback

    def column(section, key, fallback):
        if profile is None:
            return fallback
        value = profile.get(f"columns.{section}.{key}")
        return str(value) if value else fallback

    return {
        "run_history": {
            "table": table("run_history", "the configured run history table"),
            "column": column("run_history", "run_id", "run_id"),
        },
        "checks": {
            "table": table("quality_metrics", "the configured quality or failed-checks table"),
            "column": column("quality_metrics", "run_id", "run_id"),
        },
        "logs": {
            "table": table("logs", "the configured logs table"),
            "column": column("logs", "run_id", "run_id"),
        },
    }


def _missing_records_for_run(run_id, profile, attempted_sources):
    clean = _clean_run_id(run_id)
    literal = _sql_literal(clean)
    ids = _profile_identifiers(profile)
    run_table = ids["run_history"]["table"]
    run_column = ids["run_history"]["column"]
    check_table = ids["checks"]["table"]
    check_column = ids["checks"]["column"]
    log_table = ids["logs"]["table"]
    log_column = ids["logs"]["column"]
    return [
        {
            "description": (
                f"Missing run history (run_history) record for run {clean}: the run named in "
                "the signal was not found in run history records."
            ),
            "importance": "high",
            "would_change_verdict": True,
            "attempted_sources": list(attempted_sources),
            "how_to_get": (
                f"Query run history: SELECT * FROM {run_table} WHERE {run_column} = "
                f"{literal}; if no row is returned, verify the run ID and the table's "
                "retention or purge window."
            ),
        },
        {
            "description": (
                f"Missing checks (failed_checks/quality_checks) records for run {clean}: "
                "no check record referencing the run named in the signal was found."
            ),
            "importance": "high",
            "would_change_verdict": True,
            "attempted_sources": list(attempted_sources),
            "how_to_get": (
                f"Query checks: SELECT * FROM {check_table} WHERE {check_column} = "
                f"{literal}; also rerun the configured failed-checks query with this run_id "
                "to see whether check rows were written."
            ),
        },
        {
            "description": (
                f"Missing logs record for run {clean}: no log entry referencing the run "
                "named in the signal was found."
            ),
            "importance": "high",
            "would_change_verdict": True,
            "attempted_sources": list(attempted_sources),
            "how_to_get": (
                f"Query logs: SELECT * FROM {log_table} WHERE {log_column} = {literal}; "
                "if empty, check log ingestion and retention around the signal timestamp "
                "and query a wider time window."
            ),
        },
    ]


def named_run_ids(signal_records=None, run_id_hint=None, signal_groups=None):
    ids = []

    def add(value):
        text = _clean_run_id(value)
        if text and text.lower() not in {"none", "null", "unknown"} and text not in ids:
            ids.append(text)

    add(run_id_hint)
    for record in signal_records or []:
        if isinstance(record, dict):
            add(signal_run_id(record))
    for group in _as_list(signal_groups):
        if isinstance(group, dict):
            for value in _as_list(group.get("run_ids")):
                add(value)
    return ids


def find_missing_signal_runs(
    signal_records=None,
    run_id_hint=None,
    signal_groups=None,
    evidence_store=None,
    bootstrap_evidence_ids=None,
    profile=None,
):
    run_ids = named_run_ids(signal_records, run_id_hint, signal_groups)
    if not run_ids:
        return []
    purpose_by_id = {}
    for purpose, evidence_id in (bootstrap_evidence_ids or {}).items():
        if evidence_id:
            purpose_by_id[evidence_id] = purpose
    category_sources = {}
    category_records = {}
    present_ids = set()
    for evidence_id, evidence in (evidence_store or {}).items():
        category = _category_for(evidence, purpose_by_id)
        if category is None:
            continue
        source = str(evidence.get("source") or category).strip().lower() or category
        category_sources.setdefault(category, set()).add(source)
        records = _evidence_records(evidence)
        category_records.setdefault(category, []).extend(records)
        for record in records:
            for value in _record_run_ids(record):
                present_ids.add(value)
    if not category_sources:
        return []
    attempted_sources = sorted(
        {source for sources in category_sources.values() for source in sources}
    )
    findings = []
    for run_id in run_ids:
        found = run_id in present_ids or any(
            _record_matches_run(record, run_id)
            for records in category_records.values()
            for record in records
        )
        if found:
            continue
        missing = _missing_records_for_run(run_id, profile, attempted_sources)
        findings.append(
            {
                "run_id": run_id,
                "missing_record_types": list(MISSING_RECORD_TYPES),
                "sources_checked": sorted(category_sources.keys()),
                "attempted_sources": attempted_sources,
                "records": missing,
                "how_to_check": {
                    "run_history": missing[0]["how_to_get"],
                    "checks": missing[1]["how_to_get"],
                    "logs": missing[2]["how_to_get"],
                },
            }
        )
    return findings
