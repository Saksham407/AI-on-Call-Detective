import json
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from agent.accuracy import (
    extract_failed_checks,
    parse_setting_from_diff,
    verify_root_cause_numbers,
)
from agent.config import AgentSettings
from agent.confidence import (
    DIRECT_QUERY_SOURCES,
    ConfidenceFeatures,
    compute_confidence,
)
from agent.config_roles import (
    collect_env_values,
    extract_role_candidates,
    indicates_permission_failure,
)
from agent.grouping import (
    group_evidence_records,
    group_signals,
    signal_run_id,
    signal_timestamp,
)
from agent.failure_domains import load_failure_domains
from agent.impact import assess_impact, compute_severity
from agent.incident_status import (
    classify_incident_status,
    detect_failed_runs,
    infer_failure_domain_from_text,
    select_primary_detail,
)
from agent.llm import (
    LLMQuotaError,
    LLMValidationError,
    OpenAICompatibleClient,
    ReplayClient,
    ResponseRecorder,
    ValidatingLLM,
    estimate_tokens,
)
from agent.lineage import extract_lineage_terms, walk_lineage
from agent.metric_signals import (
    assessment_summary,
    build_assessment,
    build_volume_counts_sql,
    explanation_matches,
    extract_metric_targets,
    failed_checks_sql,
    guard_false_alarm,
    is_metric_signal,
    metric_signal_name,
    quality_checks_sql,
    query_dates_for_targets,
)
from agent.platform_profile import load_platform_profile
from agent.run_analysis import analyze_failed_run
from agent.run_references import find_missing_signal_runs
from agent.upstream_inspection import (
    build_inspection_sql,
    immediate_upstream,
    inspection_summary,
    schema_tables,
    should_inspect,
)
from agent.playbooks import (
    PlaybookLibrary,
    playbook_context,
    select_playbooks,
)
from agent.preflight import ensure_database_available
from agent.prompts import PromptLibrary
from agent.recommend import (
    apply_probable_label,
    build_model_recommendation_options,
    build_recommendations,
    needs_model_recommendation,
    recommendation_risky_ids,
    source_file_excerpts,
    summarize_recommendation_options,
    validate_recommendations,
)
from agent.schemas import (
    AffectedAsset,
    AgentRunResult,
    AgentState,
    CausalStep,
    Confidence,
    ConfidenceLevel,
    DiagnoseOutput,
    Diagnosis,
    DiagnosisMetadata,
    DiagnosisWindow,
    EvaluateOutput,
    FailureDomain,
    Hypothesis,
    HypothesisStatus,
    HypothesiseOutput,
    ImpactAssessment,
    IncidentContext,
    IncidentStatus,
    MissingEvidence,
    ModelRecommendationOutput,
    PlanTestsOutput,
    RejectedHypothesis,
    RemediationType,
    RootCause,
    RootCauseCertainty,
    Severity,
    SkepticOutput,
    TimelineEntry,
    TimelinePhase,
    TriageOutput,
    Verdict,
    TokenUsage,
    validate_diagnosis,
)
from agent.timeline import (
    build_timeline,
    normalize_timestamp_utc,
    parse_timestamp,
)
from agent.trace import TraceWriter, utc_now
from agent.verifier import (
    apply_verified_quotes,
    collect_cited_evidence,
    collect_direct_evidence_ids,
    collect_hypothesis_contradictions,
    evaluate_timing,
    evidence_is_unavailable,
    find_claim_target,
    hypothesis_rival_counts,
    prune_side_claims,
    prune_unsupported_claims,
    verify_diagnosis_output,
)
from connectors import ConnectorContext, all_connectors
from connectors.bundle import load_bundle_connectors
from safety.injection import detect_instruction_like, looks_like_write_attempt
from safety.masking import redact_text, sanitize_payload
from safety.untrusted import wrap_untrusted


class AgentError(Exception):
    pass


class ToolCallLimitExceeded(AgentError):
    pass


class TokenBudgetExceeded(AgentError):
    pass


class TokenBudgetReserveReached(AgentError):
    pass


class AgentToolError(AgentError):
    pass


class ModelCallFailed(AgentError):
    def __init__(self, state, message, cause=None):
        super().__init__(message)
        self.state = state
        self.cause = cause


def _shrink(value, max_string=600, depth=0):
    if depth > 5:
        return "..."
    if isinstance(value, str):
        return value if len(value) <= max_string else value[:max_string] + "...[truncated]"
    if isinstance(value, dict):
        return {
            str(key): _shrink(item, max_string=max_string, depth=depth + 1)
            for key, item in list(value.items())[:80]
        }
    if isinstance(value, (list, tuple)):
        return [_shrink(item, max_string=max_string, depth=depth + 1) for item in list(value)[:40]]
    return value


def _json_safe(value):
    return json.loads(json.dumps(value, default=str, sort_keys=True))


class IncidentAgent:
    def __init__(
        self,
        settings=None,
        llm=None,
        connector_registry=None,
        connector_context=None,
        trace_path=None,
        replay_from=None,
        record_responses_path=None,
        prompt_version=None,
        clock=None,
        bundle_dir=None,
    ):
        overrides = {}
        if prompt_version:
            overrides["prompt_version"] = prompt_version
        self.settings = settings or AgentSettings.from_env(**overrides)
        self.replay = replay_from is not None
        self.prompts = PromptLibrary(self.settings.prompt_version)
        self.playbook_library = PlaybookLibrary()
        self.selected_playbooks = []
        self.connector_context = connector_context or ConnectorContext(
            workspace_root=self.settings.workspace_root,
            platform_root=self.settings.platform_root or self.settings.workspace_root / "platform",
            runtime_repo=self.settings.runtime_repo
            or self.settings.workspace_root / "runtime" / "platform-repo",
            artifacts_dir=self.settings.artifacts_dir
            or self.settings.workspace_root / "platform" / "artifacts",
            dsn=self.settings.db_dsn,
            timeout_ms=self.settings.connector_timeout_ms,
            max_rows=self.settings.connector_max_rows,
        )
        self.bundle_dir = Path(bundle_dir).resolve() if bundle_dir else None
        self.profile = load_platform_profile(
            workspace_root=self.settings.workspace_root,
            platform_root=self.settings.platform_root
            or self.settings.workspace_root / "platform",
            bundle_dir=self.bundle_dir,
            explicit=self.settings.profile_path,
        )
        self.generic_investigation = False
        if connector_registry is None:
            if self.bundle_dir is not None:
                self.connector_registry = load_bundle_connectors(
                    self.bundle_dir, context=self.connector_context
                )
            else:
                ensure_database_available(self.settings)
                self.connector_registry = all_connectors(context=self.connector_context)
        elif isinstance(connector_registry, dict):
            self.connector_registry = dict(connector_registry)
        else:
            self.connector_registry = dict(connector_registry)
        self._resolved_connectors = {}
        if llm is None:
            if replay_from is not None:
                llm = ReplayClient(replay_from, model=self.settings.model)
            else:
                llm = OpenAICompatibleClient(self.settings)
        self.llm_client = llm
        self.trace_path = (
            Path(trace_path)
            if trace_path is not None
            else self.settings.workspace_root
            / "runtime"
            / "agent_runs"
            / f"trace-{uuid.uuid4().hex[:8]}.jsonl"
        )
        self.record_responses_path = (
            Path(record_responses_path) if record_responses_path else None
        )
        if self.record_responses_path is None and not self.replay and trace_path is not None:
            self.record_responses_path = self.trace_path.with_name(
                self.trace_path.stem + ".responses.jsonl"
            )
        self.recorder = (
            ResponseRecorder(self.record_responses_path)
            if self.record_responses_path
            else None
        )
        self.validator = ValidatingLLM(self.llm_client, self.settings, recorder=self.recorder)
        self.clock = clock or utc_now
        self.trace = None
        self.incident = None
        self.human_guidance = None
        self.evidence_store = {}
        self.evidence_order = []
        self.tool_call_history = []
        self.hypotheses = []
        self.triage = None
        self.lineage_walk = None
        self.lineage_attempted = False
        self.tool_calls = 0
        self.tokens_used = 0
        self.model_call_index = 0
        self.stopped_reason = ""
        self.state = None
        self.planned_tool = None
        self.started_at = None
        self.running_summary = []
        self.last_actual_model = None
        self.evidence_sent = set()
        self.rounds = 0
        self.source_data_range = None
        self.bootstrap_summary = ""
        self.bootstrap_evidence_ids = {}
        self.rule_trace = None
        self.setting_history = []
        self.git_repo_check = None
        self.database_role_confirmation = None
        self.permission_role_checked = False
        self.signal_groups = []
        self.signal_records = []
        self.metric_targets = []
        self.volume_assessment = {}
        self.false_alarm_assessment = {}
        self.incident_status = None
        self.root_cause_certainty = None
        self.flagged_evidence_ids = set()
        self.rejected_write_attempts = []
        self._wall_started_monotonic = None
        self.loop_backs = 0
        self.generic_investigation = False
        self.run_analysis = {}
        self.upstream_inspection = {}
        self.upstream_inspected = False
        self.missing_run_references = []
        self.llm_errors = []
        self.validation_errors = []
        self.model_successes = 0
        self._skeptic_validation_error = None

    def _validation_error_details(self, exc):
        cause = getattr(exc, "cause", exc)
        errors = list(getattr(cause, "errors", []) or [])
        if not errors:
            for attempt in getattr(cause, "attempts", []) or []:
                if isinstance(attempt, dict) and attempt.get("error"):
                    errors.append(attempt["error"])
        return [redact_text(str(item))[:300] for item in errors[:5]]

    def _is_invalid_model_output(self, exc):
        cause = getattr(exc, "cause", exc)
        if not isinstance(cause, LLMValidationError):
            return False
        errors = list(getattr(cause, "errors", []) or [])
        if errors and all(
            str(item).startswith(("LLMRequestError", "LLMConfigError", "LLMQuotaError"))
            for item in errors
        ):
            return False
        return True

    def _now(self):
        value = self.clock() if callable(self.clock) else utc_now()
        if isinstance(value, datetime):
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            return value.astimezone(timezone.utc)
        return utc_now()

    def _tool_names(self):
        return sorted(self.connector_registry.keys())

    def _connector_descriptor(self, name):
        connector = self.connector_registry.get(name)
        if connector is None:
            return None
        if isinstance(connector, type):
            return {
                "name": getattr(connector, "name", name),
                "description": getattr(connector, "description", ""),
                "argument_schema": getattr(connector, "argument_schema", {}),
            }
        return {
            "name": getattr(connector, "name", name),
            "description": getattr(connector, "description", ""),
            "argument_schema": getattr(connector, "argument_schema", {}),
        }

    def _connector_descriptors(self, compact=True):
        descriptors = []
        for name in self._tool_names():
            descriptor = self._connector_descriptor(name)
            if descriptor is None:
                continue
            if compact:
                schema = descriptor.get("argument_schema") or {}
                descriptors.append(
                    {
                        "name": descriptor.get("name"),
                        "description": str(descriptor.get("description") or "")[:80],
                        "arguments": {
                            key: (value.get("type") if isinstance(value, dict) else "any")
                            for key, value in (schema.get("properties") or {}).items()
                        },
                        "required": schema.get("required", []),
                    }
                )
            else:
                descriptors.append(_shrink(descriptor, max_string=140))
        return descriptors

    def _resolve_connector(self, name):
        if name in self._resolved_connectors:
            return self._resolved_connectors[name]
        value = self.connector_registry[name]
        if isinstance(value, type):
            try:
                value = value(context=self.connector_context)
            except TypeError:
                value = value()
        self._resolved_connectors[name] = value
        return value

    def _validate_tool_arguments(self, name, arguments):
        if name not in self.connector_registry:
            raise ValueError(f"unknown tool: {name}")
        connector = self._resolve_connector(name)
        validator = getattr(connector, "validate_arguments", None)
        if callable(validator):
            return validator(arguments or {})
        return arguments or {}

    def _evidence_list(self):
        return [self.evidence_store[evidence_id] for evidence_id in self.evidence_order]

    def _add_summary(self, text):
        cleaned = redact_text(str(text or "")).strip()
        if not cleaned:
            return
        self.running_summary.append(cleaned[:180])
        self.running_summary = self.running_summary[-5:]

    def _prompt_bootstrap_summary(self):
        lines = []
        for line in str(self.bootstrap_summary or "").splitlines():
            lowered = line.strip().lower()
            if lowered.startswith(
                (
                    "rule_trace:",
                    "setting_history:",
                    "database_role_config",
                    "git_repo:",
                )
            ):
                continue
            lines.append(line)
        return "\n".join(lines)[:1600]

    def _running_summary_text(self):
        return "\n".join(self.running_summary)[-600:]

    def _compact_content(self, content, max_chars=400):
        if isinstance(content, dict) and "data" in content and isinstance(content["data"], dict):
            content = content["data"]
        if isinstance(content, dict):
            if "datasets" in content or "sources" in content:
                datasets = []
                for item in (content.get("datasets") or [])[:30]:
                    if isinstance(item, dict):
                        datasets.append(
                            {
                                "name": item.get("name"),
                                "layer": item.get("layer"),
                                "upstream": item.get("upstream"),
                            }
                        )
                sources = []
                for item in (content.get("sources") or [])[:20]:
                    sources.append(item.get("name") if isinstance(item, dict) else item)
                summary = {"datasets": datasets, "sources": sources}
                text = json.dumps(summary, sort_keys=True, default=str)
                return text[:max_chars] + ("..." if len(text) > max_chars else "")
            if isinstance(content.get("records"), list):
                records = content.get("records") or []
                sample_records = []
                keep_keys = (
                    "metric_name",
                    "metric_value",
                    "threshold",
                    "passed",
                    "run_id",
                    "status",
                    "error",
                    "error_message",
                    "service",
                    "level",
                    "message",
                    "check",
                    "name",
                    "checks",
                )
                for record in records[:2]:
                    if isinstance(record, dict):
                        selected = {
                            key: record.get(key)
                            for key in keep_keys
                            if key in record
                        }
                        if not selected:
                            selected = _shrink(record, max_string=80)
                        sample_records.append(selected)
                    else:
                        sample_records.append(_shrink(record, max_string=80))
                summary = {
                    "available": content.get("available"),
                    "row_count": content.get("row_count", len(records)),
                    "truncated": content.get("truncated"),
                    "sample_records": sample_records,
                }
                for key in ("reason", "missing_privileges", "roles", "tables"):
                    if key in content:
                        summary[key] = _shrink(content.get(key), max_string=80)
                if content.get("columns"):
                    summary["columns"] = content.get("columns")[:20]
                for key in (
                    "requested_service",
                    "service_filter_relaxed",
                    "services_returned",
                    "source",
                    "requested_tables",
                    "extracted_tables",
                    "roles",
                    "tables",
                    "missing_privileges",
                    "summary",
                    "note",
                ):
                    if key in content:
                        summary[key] = content.get(key)
                text = json.dumps(summary, sort_keys=True, default=str)
                return text[:max_chars] + ("..." if len(text) > max_chars else "")
            if isinstance(content.get("lines"), list):
                summary = {
                    "available": content.get("available"),
                    "line_count": content.get("line_count", len(content.get("lines") or [])),
                    "truncated": content.get("truncated"),
                    "sample_lines": (content.get("lines") or [])[:3],
                }
                text = json.dumps(summary, sort_keys=True, default=str)
                return text[:max_chars] + ("..." if len(text) > max_chars else "")
        text = json.dumps(_shrink(content, max_string=120), sort_keys=True, default=str)
        return text[:max_chars] + ("..." if len(text) > max_chars else "")

    def _known_evidence_ids(self):
        return list(self.evidence_order)

    def _evidence_excerpts(
        self, max_chars=400, only_new=False, mark_sent=False, always_sources=None
    ):
        always = {str(source).lower() for source in (always_sources or []) if source}
        items = []
        for evidence in self._evidence_list():
            evidence_id = evidence.get("id")
            source = str(evidence.get("source") or "").lower()
            if only_new and evidence_id in self.evidence_sent and source not in always:
                continue
            content = evidence.get("masked_content", evidence.get("content"))
            item = {
                "id": evidence_id,
                "source": evidence.get("source"),
                "arguments": _shrink(evidence.get("arguments") or {}, max_string=120),
                "timestamp": evidence.get("timestamp"),
                "sha256": evidence.get("sha256"),
                "excerpt": self._compact_content(content, max_chars=max_chars),
            }
            flags = evidence.get("injection_flags") or []
            if flags:
                item["injection_flags"] = flags[:3]
            items.append(item)
            if mark_sent and evidence_id:
                self.evidence_sent.add(evidence_id)
        return wrap_untrusted(items)

    def _evidence_digest(self, max_string=500):
        return self._evidence_excerpts(max_chars=max(250, min(450, max_string)))

    def _timeline(self):
        return build_timeline(self._evidence_list())

    def _timeline_digest(self, limit=2):
        timeline = self._timeline()
        selected = timeline[:limit]
        return {
            "total_entries": len(timeline),
            "entries": [
                {
                    "timestamp": item.get("timestamp"),
                    "phase": item.get("phase"),
                    "description": str(item.get("description") or "")[:120],
                    "evidence_ids": item.get("evidence_ids") or [],
                }
                for item in selected
            ],
        }

    def _lineage_digest(self):
        if not self.lineage_walk:
            return None
        return {
            "available": self.lineage_walk.get("available"),
            "seeds": (self.lineage_walk.get("seeds") or [])[:8],
            "fallback": self.lineage_walk.get("fallback"),
            "upstream_order": (self.lineage_walk.get("upstream_order") or [])[:8],
            "edges": (self.lineage_walk.get("edges") or [])[:5],
            "nodes": [
                {
                    "name": item.get("name"),
                    "depth": item.get("depth"),
                    "layer": item.get("layer"),
                    "upstream": (item.get("upstream") or [])[:3],
                }
                for item in (self.lineage_walk.get("nodes") or [])[:5]
            ],
        }

    def _schema_digest(self):
        evidence_id = self.bootstrap_evidence_ids.get("schema_catalog")
        data = self._evidence_content(evidence_id) if evidence_id else None
        if not isinstance(data, dict):
            for evidence in self._evidence_list():
                if evidence.get("source") != "schema":
                    continue
                data = self._evidence_content(evidence.get("id"))
                if isinstance(data, dict):
                    break
        if not isinstance(data, dict):
            return {"available": False, "tables": []}
        records = data.get("records") if isinstance(data.get("records"), list) else []
        tables = {}
        for record in records:
            if not isinstance(record, dict):
                continue
            schema = record.get("table_schema") or record.get("schema")
            table = record.get("table_name") or record.get("table")
            if not table and isinstance(record.get("name"), str) and "." in record["name"]:
                schema, table = record["name"].split(".", 1)
            if not schema or not table:
                continue
            key = f"{schema}.{table}"
            entry = tables.setdefault(key, {"table": key, "columns": []})
            columns = record.get("columns")
            if isinstance(columns, list):
                for column in columns[:80]:
                    if not isinstance(column, dict):
                        continue
                    name = column.get("column_name") or column.get("name")
                    dtype = column.get("data_type") or column.get("type") or ""
                    if name:
                        label = f"{name} {dtype}".strip()
                        if label not in entry["columns"]:
                            entry["columns"].append(label)
            else:
                name = record.get("column_name") or record.get("name")
                dtype = record.get("data_type") or record.get("type") or ""
                if name:
                    label = f"{name} {dtype}".strip()
                    if label not in entry["columns"]:
                        entry["columns"].append(label)
        table_list = [
            {"table": key, "columns": value["columns"][:8]}
            for key, value in sorted(tables.items())
        ][:12]
        return {
            "available": bool(data.get("available", True)),
            "source": data.get("source"),
            "tables": table_list,
        }

    def _sql_select_contract(self):
        if "sql_select" not in self.connector_registry:
            return None
        return {
            "tool": "sql_select",
            "arguments": {
                "sql": "single SELECT or WITH query; use fully qualified schema.table names",
                "params": "optional ordered list of values for %s placeholders in sql",
                "limit": "optional integer 1..500 maximum rows",
                "timeout_ms": "optional integer 100..30000 milliseconds",
            },
            "example": {
                "sql": "SELECT column FROM schema.table WHERE key = %s",
                "params": ["value"],
                "limit": 10,
            },
            "notes": [
                "Use only real table and column names from schema_catalog.",
                "Pass wildcard patterns as params (for example [\"%term%\"]) with sql LIKE %s; avoid literal % characters in sql.",
                "Only SELECT/WITH queries are allowed; do not pass unknown argument names.",
            ],
        }

    def _tool_history_digest(self, limit=4):
        return [
            {
                "tool": item.get("tool"),
                "arguments": _shrink(item.get("arguments") or {}, max_string=160),
                "status": item.get("status"),
                "evidence_id": item.get("evidence_id"),
                "error_type": item.get("error_type"),
                "error": item.get("error"),
            }
            for item in self.tool_call_history[-limit:]
        ]

    def _hypotheses_digest(self):
        items = []
        for item in self.hypotheses:
            items.append(
                {
                    "id": item.id,
                    "statement": item.statement[:150],
                    "failure_domain": item.failure_domain.value,
                    "component": item.component,
                    "mechanism": item.mechanism[:100],
                    "trigger": item.trigger,
                    "predictions": [text[:80] for text in item.predictions[:1]],
                    "disproof": [text[:80] for text in item.disproof[:1]],
                    "is_no_incident": item.is_no_incident,
                    "status": item.status.value,
                    "score": item.score,
                    "supporting_evidence_ids": item.supporting_evidence_ids,
                    "contradicting_evidence_ids": item.contradicting_evidence_ids,
                    "missing_evidence": item.missing_evidence[:2],
                    "rejection_reason": item.rejection_reason,
                }
            )
        return items

    def _triage_digest(self):
        if not self.triage:
            return None
        return {
            "incident_summary": self.triage.incident_summary[:300],
            "primary_symptom": self.triage.primary_symptom[:200],
            "affected_components": self.triage.affected_components[:20],
            "initial_hypothesis_areas": self.triage.initial_hypothesis_areas[:10],
            "recommended_connectors": self.triage.recommended_connectors[:20],
            "playbook_ids": self.triage.playbook_ids[:2],
        }

    def _incident_digest(self):
        data = {
            "incident_id": self.incident.incident_id,
            "services": list(self.incident.services or [])[:10],
            "assets": list(self.incident.assets or [])[:10],
            "symptom": str(self.incident.symptom or "")[:240],
            "severity": getattr(self.incident.severity, "value", self.incident.severity),
            "window": {
                "start": self.incident.window_start.isoformat()
                if self.incident.window_start
                else None,
                "end": self.incident.window_end.isoformat()
                if self.incident.window_end
                else None,
            },
        }
        metadata = self.incident.metadata if isinstance(self.incident.metadata, dict) else {}
        compact_meta = {}
        for key in (
            "source",
            "run_id",
            "signal_id",
            "signal_name",
            "signal_timestamp",
            "severity",
            "status",
            "bundle_dir",
        ):
            value = metadata.get(key)
            if value not in (None, ""):
                compact_meta[key] = str(value)[:160] if isinstance(value, str) else value

        def compact_signal(record):
            if not isinstance(record, dict):
                return None
            item = {}
            for key in ("id", "signal_id", "name", "kind", "timestamp", "emitted_at", "service", "asset", "severity"):
                if record.get(key) is not None:
                    item[key] = str(record[key])[:160]
            labels = record.get("labels")
            if isinstance(labels, dict):
                item["labels"] = {
                    str(key): str(value)[:80] for key, value in list(labels.items())[:8]
                }
            attributes = record.get("attributes")
            if isinstance(attributes, dict):
                for key in ("severity", "message", "status"):
                    if attributes.get(key) is not None:
                        item[key] = str(attributes[key])[:240]
            return item

        single = compact_signal(metadata.get("signal"))
        if single:
            compact_meta["signal"] = single
        for key in ("signals", "alerts"):
            value = metadata.get(key)
            if isinstance(value, list):
                items = [compact_signal(item) for item in value[:10]]
                compact_meta[key] = [item for item in items if item]
            elif isinstance(value, dict):
                item = compact_signal(value)
                if item:
                    compact_meta[key] = item
        if compact_meta:
            data["metadata"] = compact_meta
        guidance = getattr(self, "human_guidance", None)
        if guidance:
            data["human_guidance"] = str(guidance)[:2000]
        return data

    def _playbook_digest(self, detail="full"):
        if not self.selected_playbooks:
            return None
        return playbook_context(
            self.selected_playbooks, library=self.playbook_library, detail=detail
        )

    def _metadata_signal_records(self, metadata):
        records = []
        if not isinstance(metadata, dict):
            return records
        for key in ("signal", "signals", "alerts"):
            value = metadata.get(key)
            if isinstance(value, dict):
                records.append(value)
            elif isinstance(value, list):
                records.extend(item for item in value if isinstance(item, dict))
        return records

    def _signal_records_from_evidence(self, evidence_list):
        records = []
        for evidence in evidence_list or []:
            source = str(evidence.get("source") or "")
            if source not in {"metrics", "alerts"}:
                continue
            content = self._evidence_content(evidence.get("id"))
            if isinstance(content, dict) and isinstance(content.get("records"), list):
                records.extend(
                    item for item in content["records"] if isinstance(item, dict)
                )
        return records

    def _filter_signals_for_incident(self, records):
        if not records:
            return []
        run_id = self._extract_run_id()
        if run_id:
            matching = []
            for record in records:
                value = signal_run_id(record)
                if value is not None and str(value) == str(run_id):
                    matching.append(record)
            if matching:
                return matching
        window_start = self.incident.window_start if self.incident else None
        window_end = self.incident.window_end if self.incident else None
        if window_start is None and window_end is None:
            return records
        filtered = []
        for record in records:
            stamp = signal_timestamp(record)
            if stamp is None:
                continue
            if window_start is not None and stamp < window_start:
                continue
            if window_end is not None and stamp > window_end:
                continue
            filtered.append(record)
        return filtered or records

    def _group_signals_into_incident(self):
        metadata = self.incident.metadata if self.incident else {}
        signal_records = self._metadata_signal_records(metadata)
        if "metrics" in self.connector_registry:
            try:
                metric_evidence, latency_ms = self._call_tool(
                    "metrics", {"limit": 50}
                )
                self._emit(
                    "GATHER",
                    state="GATHER",
                    status="ok",
                    decision_summary="Collected monitoring signals for incident grouping.",
                    tool_call={
                        "tool": "metrics",
                        "arguments": {"limit": 50},
                        "status": "ok",
                        "evidence_id": metric_evidence.get("id"),
                        "latency_ms": latency_ms,
                    },
                    evidence_id=metric_evidence.get("id"),
                    evidence_ids=[metric_evidence.get("id")],
                    evidence=metric_evidence,
                    tokens=TokenUsage(),
                    latency_ms=latency_ms,
                    model=None,
                    attributes={"automatic": True, "grouping_signals": True},
                )
                signal_records.extend(
                    self._signal_records_from_evidence([metric_evidence])
                )
            except ToolCallLimitExceeded:
                pass
            except Exception as exc:
                self._emit(
                    "GATHER",
                    state="GATHER",
                    status="error",
                    decision_summary="Signal collection for incident grouping failed; continuing.",
                    tool_call={"tool": "metrics", "arguments": {"limit": 50}, "status": "error"},
                    tokens=TokenUsage(),
                    latency_ms=0.0,
                    model=None,
                    error={"type": type(exc).__name__, "message": redact_text(str(exc))[:200]},
                    attributes={"automatic": True, "grouping_signals": True},
                )
        signal_records.extend(
            self._signal_records_from_evidence(self._evidence_list())
        )
        selected = self._filter_signals_for_incident(signal_records)
        if selected:
            deduped = []
            seen = set()
            for record in selected:
                labels = record.get("labels") if isinstance(record.get("labels"), dict) else {}
                inner = record.get("signal") if isinstance(record.get("signal"), dict) else {}
                key = (
                    record.get("id")
                    or record.get("signal_id")
                    or record.get("alert_id")
                    or inner.get("id")
                    or inner.get("signal_id")
                    or (
                        record.get("name") or record.get("metric_name") or inner.get("name"),
                        signal_run_id(record),
                        record.get("timestamp")
                        or record.get("emitted_at")
                        or inner.get("timestamp"),
                    )
                )
                marker = json.dumps(key, sort_keys=True, default=str)
                if marker in seen:
                    continue
                seen.add(marker)
                deduped.append(record)
            self.signal_records = deduped
            self.signal_groups = group_signals(deduped)
        else:
            self.signal_records = list(signal_records)
            self.signal_groups = group_evidence_records(self._evidence_list())
        if isinstance(metadata, dict) and isinstance(metadata.get("signal_groups"), list):
            known = {group.get("group_id") for group in self.signal_groups}
            for group in metadata["signal_groups"]:
                if isinstance(group, dict) and group.get("group_id") not in known:
                    self.signal_groups.append(group)
        if not self.signal_groups:
            return
        self._emit(
            "GROUP_SIGNALS",
            state="TRIAGE",
            status="ok",
            decision_summary=(
                f"Grouped related signals into {len(self.signal_groups)} incident group(s)."
            ),
            evidence_ids=list(self.evidence_order),
            tokens=TokenUsage(),
            latency_ms=0.0,
            model=None,
            attributes={
                "groups": [
                    {
                        "group_id": group.get("group_id"),
                        "signal_count": group.get("signal_count"),
                        "signal_ids": group.get("signal_ids"),
                        "names": group.get("names"),
                        "run_ids": group.get("run_ids"),
                        "services": group.get("services"),
                        "assets": group.get("assets"),
                        "severity": group.get("severity"),
                        "first_seen": group.get("first_seen"),
                    }
                    for group in self.signal_groups[:5]
                ],
                "group_count": len(self.signal_groups),
            },
        )

    def _signal_groups_digest(self, limit=3):
        multi = [
            group for group in self.signal_groups if int(group.get("signal_count") or 0) >= 2
        ]
        selected = (multi or self.signal_groups)[:limit]
        return [
            {
                "group_id": group.get("group_id"),
                "signal_count": group.get("signal_count"),
                "names": (group.get("names") or [])[:4],
                "run_ids": (group.get("run_ids") or [])[:2],
                "services": (group.get("services") or [])[:3],
                "assets": (group.get("assets") or [])[:2],
                "severity": group.get("severity"),
                "first_seen": group.get("first_seen"),
            }
            for group in selected
        ]

    def _tokens_by_step(self):
        totals = {}
        for event in self.trace.events if self.trace else []:
            step = event.step
            totals[step] = totals.get(step, 0) + int(event.tokens.total_tokens)
        return totals

    def _extract_run_id(self):
        metadata = self.incident.metadata if self.incident else {}

        def search(node):
            if isinstance(node, dict):
                for key, value in node.items():
                    if str(key).lower() == "run_id" and isinstance(value, str) and value.strip():
                        return value.strip()
                    if isinstance(value, str):
                        match = re.search(r"[?&]run_id=([^&\s]+)", value)
                        if match:
                            return match.group(1)
                    found = search(value)
                    if found:
                        return found
            elif isinstance(node, (list, tuple)):
                for item in node:
                    found = search(item)
                    if found:
                        return found
            return None

        return search(metadata)

    def _parse_source_range(self, evidence):
        content = evidence.get("masked_content", evidence.get("content"))
        if isinstance(content, dict) and "data" in content:
            content = content["data"]
        if not isinstance(content, dict):
            return None
        records = content.get("records")
        if isinstance(records, list) and records and isinstance(records[0], dict):
            record = records[0]
            start = (
                record.get("source_start_date")
                or record.get("min_date")
                or record.get("start_date")
            )
            end = (
                record.get("source_end_date")
                or record.get("max_date")
                or record.get("end_date")
            )
            if start is not None or end is not None:
                return {
                    "start": str(start) if start is not None else None,
                    "end": str(end) if end is not None else None,
                    "rows": record.get("source_rows", record.get("rows")),
                }
        return None

    def _evidence_content(self, evidence_id):
        evidence = self.evidence_store.get(evidence_id)
        if not evidence:
            return None
        content = evidence.get("masked_content", evidence.get("content"))
        if isinstance(content, dict) and "data" in content and isinstance(content["data"], dict):
            return content["data"]
        return content

    def _flatten_scalars(self, node, prefix=""):
        values = []
        if isinstance(node, dict):
            for key, value in node.items():
                path = f"{prefix}.{key}" if prefix else str(key)
                if isinstance(value, (dict, list)):
                    values.extend(self._flatten_scalars(value, path))
                else:
                    values.append((path, value))
        elif isinstance(node, list):
            for index, value in enumerate(node[:20]):
                path = f"{prefix}[{index}]"
                if isinstance(value, (dict, list)):
                    values.extend(self._flatten_scalars(value, path))
                else:
                    values.append((path, value))
        return values

    def _config_path(self, config_id):
        evidence = self.evidence_store.get(config_id)
        if not evidence:
            return None
        raw = evidence.get("masked_content", evidence.get("content"))
        if isinstance(raw, dict):
            path = raw.get("path")
            if path:
                return str(path)
        return None

    def _derive_failed_records_from_evidence(self):
        records = []
        seen = set()
        pattern = re.compile(
            r"(?:critical\s+)?(?:data[- ]quality|dq)\s+fail(?:ure)?s?\s*:\s*([A-Za-z0-9_,\s\-]+)",
            re.IGNORECASE,
        )

        def add(name, source):
            cleaned = str(name or "").strip().strip(".;:")
            if not cleaned or cleaned in seen:
                return
            if not re.match(r"^[A-Za-z][A-Za-z0-9_]{2,80}$", cleaned):
                return
            seen.add(cleaned)
            records.append(
                {
                    "metric_name": cleaned,
                    "threshold": None,
                    "metric_value": None,
                    "passed": False,
                    "derived_from": source,
                }
            )

        def scan_text(text, source):
            for match in pattern.finditer(str(text or "")):
                for token in re.split(r"[,\s]+", match.group(1)):
                    add(token, source)

        def walk(node, source):
            if isinstance(node, dict):
                checks = node.get("checks")
                if isinstance(checks, dict):
                    for key, value in checks.items():
                        if value is False or str(value).strip().lower() in {
                            "false",
                            "failed",
                            "fail",
                        }:
                            add(key, source)
                for key, value in node.items():
                    if isinstance(value, str):
                        scan_text(value, source)
                    else:
                        walk(value, source)
            elif isinstance(node, list):
                for item in node:
                    walk(item, source)

        for evidence_id in self.evidence_order:
            evidence = self.evidence_store.get(evidence_id) or {}
            source = str(evidence.get("source") or "")
            if source not in {"run_history", "logs", "failed_checks"}:
                continue
            content = self._evidence_content(evidence_id)
            if content:
                walk(content, source)
        return records

    def _settings_from_bootstrap_diff(self, rule_data):
        config_id = self.bootstrap_evidence_ids.get("config") or rule_data.get(
            "config_evidence_id"
        )
        config_path = rule_data.get("config_path") or self._config_path(config_id)
        if not config_path:
            return []
        config = self._evidence_content(config_id) if config_id else {}
        if isinstance(config, dict) and isinstance(config.get("data"), dict):
            config_data = config["data"]
        else:
            config_data = config if isinstance(config, dict) else {}
        scalars = self._flatten_scalars(config_data)
        diff_id = self.bootstrap_evidence_ids.get("git_diff")
        if not diff_id:
            return []
        diff_content = self._evidence_content(diff_id) or {}
        diff_text = str(diff_content.get("diff") or "")
        changed_keys = []
        for line in diff_text.splitlines():
            if line.startswith(("+++", "---", "@@", "diff ", "index ")):
                continue
            match = re.match(r"^[+-]\s{2,}([A-Za-z0-9_]+):\s*(.+?)\s*$", line)
            if match:
                changed_keys.append(match.group(1))
        settings = []
        for key in dict.fromkeys(changed_keys):
            for path, value in scalars:
                if path == key or path.endswith("." + key):
                    settings.append(
                        {
                            "metric_name": None,
                            "threshold": None,
                            "setting_path": path,
                            "value": value,
                            "config_path": config_path,
                            "config_evidence_id": config_id,
                            "failed_evidence_id": None,
                        }
                    )
        return settings

    def _rule_trace_digest(self):
        data = self.rule_trace or {}
        records = []
        for record in (data.get("failed_records") or [])[:5]:
            if not isinstance(record, dict):
                continue
            records.append(
                {
                    "metric_name": record.get("metric_name"),
                    "metric_value": record.get("metric_value"),
                    "threshold": record.get("threshold"),
                    "passed": record.get("passed"),
                    "derived_from": record.get("derived_from"),
                }
            )
        settings = []
        for item in (data.get("settings") or [])[:10]:
            if not isinstance(item, dict):
                continue
            settings.append(
                {
                    "metric_name": item.get("metric_name"),
                    "threshold": item.get("threshold"),
                    "setting_path": item.get("setting_path"),
                    "value": item.get("value"),
                    "config_path": item.get("config_path"),
                    "config_evidence_id": item.get("config_evidence_id"),
                    "failed_evidence_id": item.get("failed_evidence_id"),
                }
            )
        if not data and not records and not settings:
            return None
        return {
            "summary": str(data.get("summary") or "")[:700],
            "config_path": data.get("config_path"),
            "config_evidence_id": data.get("config_evidence_id"),
            "failed_evidence_id": data.get("failed_evidence_id"),
            "failed_records": records,
            "settings": settings,
        }

    def _setting_history_digest(self):
        items = []
        for item in self.setting_history or []:
            if not isinstance(item, dict):
                continue
            items.append(
                {
                    "setting": item.get("setting"),
                    "status": item.get("status"),
                    "current_value": item.get("current_value"),
                    "previous_value": item.get("previous_value"),
                    "introduced_by": item.get("introduced_by"),
                    "commit_date": normalize_timestamp_utc(item.get("commit_date"))
                    if item.get("commit_date")
                    else None,
                    "commit_subject": item.get("commit_subject"),
                    "config_path": item.get("config_path"),
                    "metric_name": item.get("metric_name"),
                    "threshold": item.get("threshold"),
                    "searched_commits": item.get("searched_commits", 0),
                    "reason": str(item.get("reason") or "")[:200],
                    "evidence_ids": item.get("evidence_ids") or [],
                }
            )
        return items

    def _rule_trace_data(self):
        failed_id = self.bootstrap_evidence_ids.get("failed_checks")
        failed = self._evidence_content(failed_id) or {} if failed_id else {}
        records = failed.get("records") if isinstance(failed, dict) else []
        if not isinstance(records, list):
            records = []
        if not records:
            records = self._derive_failed_records_from_evidence()
        config_id = self.bootstrap_evidence_ids.get("config")
        config = self._evidence_content(config_id) if config_id else {}
        if isinstance(config, dict):
            config_data = config.get("data", config)
        else:
            config_data = {}
        config_path = self._config_path(config_id) if config_id else None
        scalars = self._flatten_scalars(config_data)
        parts = []
        settings = []
        for record in records[:5]:
            if not isinstance(record, dict):
                continue
            name = str(record.get("metric_name") or record.get("check") or "")
            threshold = record.get("threshold")
            tokens = [
                token for token in re.split(r"[^a-z0-9]+", name.lower()) if len(token) >= 3
            ]
            matches = []
            for path, value in scalars:
                path_lower = path.lower()
                numeric_match = False
                if threshold is not None and isinstance(value, (int, float)):
                    try:
                        numeric_match = float(value) == float(threshold)
                    except (TypeError, ValueError):
                        numeric_match = False
                token_match = any(token in path_lower for token in tokens)
                if numeric_match or token_match:
                    matches.append(f"{path}={value}")
                    settings.append(
                        {
                            "metric_name": name,
                            "threshold": threshold,
                            "setting_path": path,
                            "value": value,
                            "config_path": config_path,
                            "config_evidence_id": config_id,
                            "failed_evidence_id": failed_id,
                        }
                    )
            metric_value = record.get("metric_value")
            passed = record.get("passed")
            parts.append(
                f"{name} metric_value={metric_value} threshold={threshold} passed={passed} "
                f"config_matches={matches[:3]} [{config_id}]"
            )
        diff_id = self.bootstrap_evidence_ids.get("git_diff")
        if diff_id:
            diff_content = self._evidence_content(diff_id) or {}
            diff_text = str(diff_content.get("diff") or "")
            paths = diff_content.get("paths") or []
            mentioned = []
            for record in records[:5]:
                if not isinstance(record, dict):
                    continue
                name = str(record.get("metric_name") or "")
                threshold = str(record.get("threshold") or "")
                if name and name in diff_text:
                    mentioned.append(name)
                if threshold and threshold in diff_text:
                    mentioned.append(f"threshold:{threshold}")
            parts.append(
                f"git_diff paths={paths[:5]} mentions={sorted(set(mentioned))} [{diff_id}]"
            )
        history_id = self.bootstrap_evidence_ids.get("git_history")
        if history_id:
            history = self._evidence_content(history_id) or {}
            history_records = history.get("records") if isinstance(history, dict) else []
            matched_commits = []
            for record in history_records or []:
                if not isinstance(record, dict):
                    continue
                text = " ".join(
                    str(record.get(key) or "") for key in ("subject", "hash")
                )
                if any(
                    str(item.get("metric_name") or "") and str(item.get("metric_name")) in text
                    for item in records
                    if isinstance(item, dict)
                ):
                    matched_commits.append(record.get("hash"))
            parts.append(f"git_history matches={matched_commits[:5]} [{history_id}]")
        return {
            "summary": "RULE_TRACE: " + "; ".join(parts),
            "settings": settings,
            "failed_records": records,
            "config_path": config_path,
            "failed_evidence_id": failed_id,
            "config_evidence_id": config_id,
        }

    def _rule_trace_summary(self):
        return self._rule_trace_data().get("summary", "")

    def _git_repo_check(self):
        repo = Path(self.connector_context.runtime_repo).resolve()
        expected = (
            Path(self.settings.runtime_repo).resolve()
            if self.settings.runtime_repo
            else repo
        )
        reasons = []
        verified = True
        if not repo.exists() or not (repo / ".git").exists():
            verified = False
            reasons.append("runtime repository or .git directory not found")
        if repo != expected:
            verified = False
            reasons.append(f"connector repo {repo} differs from configured repo {expected}")
        for tool_name in ("git_history", "git_diff"):
            if tool_name not in self.connector_registry:
                verified = False
                reasons.append(f"{tool_name} connector missing")
                continue
            try:
                connector = self._resolve_connector(tool_name)
                connector_context = getattr(connector, "context", None)
                connector_repo = (
                    Path(connector_context.runtime_repo).resolve()
                    if connector_context is not None
                    and getattr(connector_context, "runtime_repo", None)
                    else None
                )
            except Exception as exc:
                verified = False
                reasons.append(f"{tool_name} connector unavailable: {type(exc).__name__}")
                continue
            if connector_repo != repo:
                verified = False
                reasons.append(f"{tool_name} points to {connector_repo}, expected {repo}")
        return {
            "repo": str(repo),
            "expected_repo": str(expected),
            "verified": verified,
            "reason": "; ".join(reasons) if reasons else "ok",
        }

    def _emit_setting_evidence(self, purpose, tool_name, arguments, evidence, latency_ms, setting):
        self._emit(
            "GATHER",
            state="GATHER",
            status="ok",
            decision_summary=f"Setting history evidence: {purpose}",
            tool_call={
                "tool": tool_name,
                "arguments": arguments,
                "status": "ok",
                "evidence_id": evidence.get("id"),
                "latency_ms": latency_ms,
            },
            evidence_id=evidence.get("id"),
            evidence_ids=[evidence.get("id")],
            evidence=evidence,
            tokens=TokenUsage(),
            latency_ms=latency_ms,
            model=None,
            attributes={
                "bootstrap": True,
                "purpose": purpose,
                "setting": setting,
            },
        )

    def _find_setting_introductions_legacy(self, rule_data):
        results = []
        self.git_repo_check = self._git_repo_check()
        settings = rule_data.get("settings") or []
        failed_records = rule_data.get("failed_records") or []
        if not settings:
            if not failed_records:
                return results
            names = [
                str(item.get("metric_name") or "").strip()
                for item in failed_records
                if isinstance(item, dict) and item.get("metric_name")
            ]
            thresholds = [
                str(item.get("threshold"))
                for item in failed_records
                if isinstance(item, dict) and item.get("threshold") is not None
            ]
            needles = [item for item in names + thresholds if item]
            if "git_history" not in self.connector_registry or "git_diff" not in self.connector_registry:
                return [
                    {
                        "status": "could_not_check",
                        "reason": "git_history or git_diff connector missing",
                        "repo": self.git_repo_check.get("repo"),
                        "evidence_ids": [],
                    }
                ]
            try:
                hist_evidence, hist_latency = self._call_tool(
                    "git_history", {"limit": 20}
                )
            except Exception as exc:
                return [
                    {
                        "status": "could_not_check",
                        "reason": f"git_history failed: {type(exc).__name__}",
                        "repo": self.git_repo_check.get("repo"),
                        "evidence_ids": [],
                    }
                ]
            self._emit_setting_evidence(
                "setting_history_commits",
                "git_history",
                {"limit": 20},
                hist_evidence,
                hist_latency,
                None,
            )
            history = self._evidence_content(hist_evidence.get("id")) or {}
            commits = history.get("records") if isinstance(history, dict) else []
            evidence_ids = [hist_evidence.get("id")]
            searched = 0
            for record in commits or []:
                commit = record.get("hash") if isinstance(record, dict) else None
                if not commit:
                    continue
                try:
                    diff_evidence, diff_latency = self._call_tool(
                        "git_diff", {"commit": commit}
                    )
                except ToolCallLimitExceeded:
                    break
                except Exception:
                    continue
                self._emit_setting_evidence(
                    "setting_history_diff",
                    "git_diff",
                    {"commit": commit},
                    diff_evidence,
                    diff_latency,
                    None,
                )
                searched += 1
                evidence_ids.append(diff_evidence.get("id"))
                diff_content = self._evidence_content(diff_evidence.get("id")) or {}
                diff_text = str(diff_content.get("diff") or "")
                if any(needle in diff_text for needle in needles):
                    return [
                        {
                            "status": "found_code_reference",
                            "setting": ", ".join(needles),
                            "introduced_by": commit,
                            "commit_date": record.get("date"),
                            "previous_value": None,
                            "searched_commits": searched,
                            "recent_commits_listed": len(commits or []),
                            "reason": "matched failed-check name/threshold in commit diff; previous value not parsed",
                            "repo": self.git_repo_check.get("repo"),
                            "evidence_ids": evidence_ids,
                        }
                    ]
            return [
                {
                    "status": "not_found",
                    "setting": ", ".join(needles),
                    "introduced_by": None,
                    "previous_value": None,
                    "searched_commits": searched,
                    "recent_commits_listed": len(commits or []),
                    "reason": "no matching setting or code reference found in recent commits",
                    "repo": self.git_repo_check.get("repo"),
                    "evidence_ids": evidence_ids,
                }
            ]

        seen = set()
        for setting in settings:
            key = setting.get("setting_path")
            config_path = setting.get("config_path")
            current_value = setting.get("value")
            identity = (config_path, key, str(current_value))
            if identity in seen:
                continue
            seen.add(identity)
            base = {
                "setting": key,
                "current_value": str(current_value),
                "config_path": config_path,
                "metric_name": setting.get("metric_name"),
                "threshold": setting.get("threshold"),
                "repo": self.git_repo_check.get("repo"),
                "repo_verified": self.git_repo_check.get("verified"),
            }
            if not key or not config_path:
                results.append(
                    {
                        **base,
                        "status": "could_not_check",
                        "reason": "config path or setting path unavailable",
                        "evidence_ids": [],
                    }
                )
                continue
            if not self.git_repo_check.get("verified"):
                results.append(
                    {
                        **base,
                        "status": "could_not_check",
                        "reason": f"git repository check failed: {self.git_repo_check.get('reason')}",
                        "evidence_ids": [],
                    }
                )
                continue
            if "git_history" not in self.connector_registry or "git_diff" not in self.connector_registry:
                results.append(
                    {
                        **base,
                        "status": "could_not_check",
                        "reason": "git_history or git_diff connector missing",
                        "evidence_ids": [],
                    }
                )
                continue
            try:
                hist_evidence, hist_latency = self._call_tool(
                    "git_history", {"path": config_path, "limit": 20}
                )
            except ToolCallLimitExceeded:
                results.append(
                    {
                        **base,
                        "status": "could_not_check",
                        "reason": "tool call limit reached before setting history search",
                        "evidence_ids": [],
                    }
                )
                continue
            except Exception as exc:
                results.append(
                    {
                        **base,
                        "status": "could_not_check",
                        "reason": f"git_history failed: {type(exc).__name__}",
                        "evidence_ids": [],
                    }
                )
                continue
            self._emit_setting_evidence(
                "setting_history_commits",
                "git_history",
                {"path": config_path, "limit": 20},
                hist_evidence,
                hist_latency,
                key,
            )
            history = self._evidence_content(hist_evidence.get("id")) or {}
            commits = history.get("records") if isinstance(history, dict) else []
            evidence_ids = [hist_evidence.get("id")]
            searched = 0
            found = None
            errors = []
            for record in commits or []:
                if not isinstance(record, dict):
                    continue
                commit = record.get("hash")
                if not commit:
                    continue
                try:
                    diff_evidence, diff_latency = self._call_tool(
                        "git_diff", {"commit": commit, "path": config_path}
                    )
                except ToolCallLimitExceeded:
                    errors.append("tool call limit reached before checking all commits")
                    break
                except Exception as exc:
                    errors.append(f"git_diff {commit} failed: {type(exc).__name__}")
                    continue
                self._emit_setting_evidence(
                    "setting_history_diff",
                    "git_diff",
                    {"commit": commit, "path": config_path},
                    diff_evidence,
                    diff_latency,
                    key,
                )
                searched += 1
                evidence_ids.append(diff_evidence.get("id"))
                diff_content = self._evidence_content(diff_evidence.get("id")) or {}
                diff_text = str(diff_content.get("diff") or "")
                parsed = parse_setting_from_diff(diff_text, key, current_value)
                if parsed.get("introduced"):
                    found = {
                        "introduced_by": commit,
                        "commit_date": record.get("date"),
                        "commit_subject": record.get("subject"),
                        "previous_value": parsed.get("previous_value"),
                        "diff_evidence_id": diff_evidence.get("id"),
                    }
                    break
            if found:
                results.append(
                    {
                        **base,
                        "status": "found",
                        "searched_commits": searched,
                        "recent_commits_listed": len(commits or []),
                        "evidence_ids": evidence_ids,
                        **found,
                    }
                )
            else:
                status = "could_not_check" if errors and searched == 0 else "not_found"
                results.append(
                    {
                        **base,
                        "status": status,
                        "introduced_by": None,
                        "previous_value": None,
                        "searched_commits": searched,
                        "recent_commits_listed": len(commits or []),
                        "reason": "; ".join(errors)
                        if errors
                        else f"current value not introduced in {searched} recent commits touching {config_path}",
                        "evidence_ids": evidence_ids,
                    }
                )
        return results

    def _find_setting_introductions(self, rule_data):
        results = []
        self.git_repo_check = self._git_repo_check()
        settings = list(rule_data.get("settings") or [])
        failed_records = rule_data.get("failed_records") or []
        if not settings:
            fallback = self._settings_from_bootstrap_diff(rule_data)
            if fallback:
                settings = fallback
        if not settings:
            if not failed_records:
                return results
            legacy = self._find_setting_introductions_legacy(
                {**rule_data, "settings": []}
            )
            return legacy
        seen = set()
        history_cache = {}
        diff_cache = {}
        for setting in settings:
            key = setting.get("setting_path")
            config_path = setting.get("config_path")
            current_value = setting.get("value")
            identity = (config_path, key, str(current_value))
            if identity in seen:
                continue
            seen.add(identity)
            base = {
                "setting": key,
                "current_value": str(current_value),
                "config_path": config_path,
                "metric_name": setting.get("metric_name"),
                "threshold": setting.get("threshold"),
                "repo": self.git_repo_check.get("repo"),
                "repo_verified": self.git_repo_check.get("verified"),
            }
            if not key or not config_path:
                results.append(
                    {
                        **base,
                        "status": "could_not_check",
                        "reason": "config path or setting path unavailable",
                        "evidence_ids": [],
                    }
                )
                continue
            if not self.git_repo_check.get("verified"):
                results.append(
                    {
                        **base,
                        "status": "could_not_check",
                        "reason": f"git repository check failed: {self.git_repo_check.get('reason')}",
                        "evidence_ids": [],
                    }
                )
                continue
            if (
                "git_history" not in self.connector_registry
                or "git_diff" not in self.connector_registry
            ):
                results.append(
                    {
                        **base,
                        "status": "could_not_check",
                        "reason": "git_history or git_diff connector missing",
                        "evidence_ids": [],
                    }
                )
                continue
            if config_path not in history_cache:
                try:
                    hist_evidence, hist_latency = self._call_tool(
                        "git_history", {"path": config_path, "limit": 20}
                    )
                except ToolCallLimitExceeded:
                    history_cache[config_path] = {
                        "error": "tool call limit reached before setting history search"
                    }
                except Exception as exc:
                    history_cache[config_path] = {
                        "error": f"git_history failed: {type(exc).__name__}"
                    }
                else:
                    history = self._evidence_content(hist_evidence.get("id")) or {}
                    commits = history.get("records") if isinstance(history, dict) else []
                    history_cache[config_path] = {
                        "evidence_id": hist_evidence.get("id"),
                        "commits": commits or [],
                    }
                    self._emit_setting_evidence(
                        "setting_history_commits",
                        "git_history",
                        {"path": config_path, "limit": 20},
                        hist_evidence,
                        hist_latency,
                        key,
                    )
            cached_history = history_cache[config_path]
            if cached_history.get("error"):
                results.append(
                    {
                        **base,
                        "status": "could_not_check",
                        "reason": cached_history["error"],
                        "evidence_ids": [],
                    }
                )
                continue
            evidence_ids = [cached_history.get("evidence_id")]
            searched = 0
            found = None
            errors = []
            for record in cached_history.get("commits") or []:
                if not isinstance(record, dict):
                    continue
                commit = record.get("hash")
                if not commit:
                    continue
                cache_key = (commit, config_path)
                if cache_key not in diff_cache:
                    try:
                        diff_evidence, diff_latency = self._call_tool(
                            "git_diff", {"commit": commit, "path": config_path}
                        )
                    except ToolCallLimitExceeded:
                        diff_cache[cache_key] = {
                            "error": "tool call limit reached before checking all commits"
                        }
                    except Exception as exc:
                        diff_cache[cache_key] = {
                            "error": f"git_diff {commit} failed: {type(exc).__name__}"
                        }
                    else:
                        diff_cache[cache_key] = {
                            "evidence_id": diff_evidence.get("id"),
                            "content": self._evidence_content(diff_evidence.get("id")) or {},
                        }
                        self._emit_setting_evidence(
                            "setting_history_diff",
                            "git_diff",
                            {"commit": commit, "path": config_path},
                            diff_evidence,
                            diff_latency,
                            key,
                        )
                cached_diff = diff_cache[cache_key]
                if cached_diff.get("error"):
                    errors.append(cached_diff["error"])
                    continue
                if cached_diff["evidence_id"] not in evidence_ids:
                    evidence_ids.append(cached_diff["evidence_id"])
                searched += 1
                diff_text = str(cached_diff["content"].get("diff") or "")
                parsed = parse_setting_from_diff(diff_text, key, current_value)
                if parsed.get("introduced"):
                    found = {
                        "introduced_by": commit,
                        "commit_date": record.get("date"),
                        "commit_subject": record.get("subject"),
                        "previous_value": parsed.get("previous_value"),
                        "diff_evidence_id": cached_diff["evidence_id"],
                    }
                    break
            if found:
                results.append(
                    {
                        **base,
                        "status": "found",
                        "searched_commits": searched,
                        "recent_commits_listed": len(cached_history.get("commits") or []),
                        "evidence_ids": evidence_ids,
                        **found,
                    }
                )
            else:
                status = "could_not_check" if errors and searched == 0 else "not_found"
                results.append(
                    {
                        **base,
                        "status": status,
                        "introduced_by": None,
                        "previous_value": None,
                        "searched_commits": searched,
                        "recent_commits_listed": len(cached_history.get("commits") or []),
                        "reason": "; ".join(errors)
                        if errors
                        else f"current value not introduced in {searched} recent commits touching {config_path}",
                        "evidence_ids": evidence_ids,
                    }
                )
        return results

    def _setting_history_line(self, item):
        setting = item.get("setting") or "unknown-setting"
        status = item.get("status")
        evidence_ids = item.get("evidence_ids") or []
        commit_date = (
            normalize_timestamp_utc(item.get("commit_date"))
            if item.get("commit_date")
            else item.get("commit_date")
        )
        if status == "found":
            return (
                f"SETTING_HISTORY: {setting}={item.get('current_value')} in {item.get('config_path')} "
                f"introduced in commit {item.get('introduced_by')} ({commit_date}) "
                f"previous_value={item.get('previous_value')} "
                f"searched_commits={item.get('searched_commits')} "
                f"repo={item.get('repo')} {evidence_ids}"
            )
        if status == "found_code_reference":
            return (
                f"SETTING_HISTORY: {setting} matched in commit {item.get('introduced_by')} "
                f"({commit_date}) previous_value=unknown "
                f"reason={item.get('reason')} repo={item.get('repo')} {evidence_ids}"
            )
        return (
            f"SETTING_HISTORY: {setting} could not be checked "
            f"status={status} reason={item.get('reason')} "
            f"searched_commits={item.get('searched_commits', 0)} "
            f"repo={item.get('repo')} {evidence_ids}"
        )

    def _permission_involved(self):
        texts = []
        if self.incident is not None:
            texts.append(str(getattr(self.incident, "symptom", "") or ""))
            texts.append(
                json.dumps(
                    getattr(self.incident, "metadata", {}) or {},
                    default=str,
                    sort_keys=True,
                )
            )
        for evidence in self.evidence_store.values():
            content = evidence.get("masked_content", evidence.get("content"))
            texts.append(json.dumps(content, default=str, sort_keys=True)[:20000])
            texts.append(
                json.dumps(
                    evidence.get("arguments") or {}, default=str, sort_keys=True
                )[:2000]
            )
        for item in self.tool_call_history:
            texts.append(str(item.get("error") or ""))
        return any(indicates_permission_failure(text) for text in texts)

    def _failed_job_name(self):
        for evidence_id in self.evidence_order:
            evidence = self.evidence_store.get(evidence_id) or {}
            if evidence.get("source") != "run_history":
                continue
            content = evidence.get("masked_content", evidence.get("content"))
            if not isinstance(content, dict):
                continue
            records = content.get("records")
            if not isinstance(records, list):
                continue
            for record in records:
                if isinstance(record, dict) and record.get("pipeline_name"):
                    return str(record["pipeline_name"])
        return self.profile.pipeline_job_name

    def _config_docs_from_evidence(self):
        docs = []
        seen_paths = set()
        for evidence_id in self.evidence_order:
            evidence = self.evidence_store.get(evidence_id) or {}
            if evidence.get("source") != "config":
                continue
            content = evidence.get("masked_content")
            if not isinstance(content, dict) or content.get("directory"):
                continue
            data = content.get("data")
            if data is None:
                continue
            path = (
                content.get("path")
                or (evidence.get("arguments") or {}).get("path")
                or (evidence.get("arguments") or {}).get("name")
                or "config"
            )
            docs.append(
                {
                    "evidence_id": evidence_id,
                    "source_path": str(path).replace("\\", "/"),
                    "data": data,
                }
            )
            seen_paths.add(str(path).replace("\\", "/"))
        return docs, seen_paths

    def _fetch_bootstrap_config(self, purpose, arguments):
        if "config" not in self.connector_registry:
            return None
        try:
            evidence, latency_ms = self._call_tool("config", arguments)
        except ToolCallLimitExceeded:
            return None
        except Exception as exc:
            self._emit(
                "GATHER",
                state="GATHER",
                status="error",
                decision_summary=f"Bootstrap evidence failed: {purpose}",
                tool_call={"tool": "config", "arguments": arguments, "status": "error"},
                tokens=TokenUsage(),
                latency_ms=0.0,
                model=None,
                error={"type": type(exc).__name__, "message": redact_text(str(exc))[:300]},
                attributes={"bootstrap": True, "purpose": purpose},
            )
            return None
        self._emit(
            "GATHER",
            state="GATHER",
            status="ok",
            decision_summary=f"Bootstrap evidence: {purpose}",
            tool_call={
                "tool": "config",
                "arguments": arguments,
                "status": "ok",
                "evidence_id": evidence.get("id"),
                "latency_ms": latency_ms,
            },
            evidence_id=evidence.get("id"),
            evidence_ids=[evidence.get("id")],
            evidence=evidence,
            tokens=TokenUsage(),
            latency_ms=latency_ms,
            model=None,
            attributes={"bootstrap": True, "purpose": purpose},
        )
        return evidence

    def _role_confirmation_line(self):
        confirmation = self.database_role_confirmation
        if not confirmation:
            return ""
        role = confirmation.get("role")
        if not role:
            paths = confirmation.get("config_paths") or []
            return (
                "DATABASE_ROLE_CONFIG: failed job database role not found in accessible "
                f"configuration ({paths[:5]}); do not guess the role from unrelated roles."
            )
        line = (
            f"DATABASE_ROLE_CONFIG [{confirmation.get('config_evidence_id')}]: "
            f"failed job database role={role} confirmed from "
            f"{confirmation.get('config_path')} key={confirmation.get('config_key')}"
        )
        related = confirmation.get("related_evidence_ids") or []
        if related:
            line += f" related={related}"
        permissions_id = confirmation.get("permissions_evidence_id")
        if permissions_id:
            missing = confirmation.get("missing_privileges") or []
            if missing:
                parts = []
                for item in missing[:5]:
                    privileges = ",".join(str(name) for name in item.get("missing_privileges") or [])
                    parts.append(f"{item.get('table')} missing {privileges}")
                line += (
                    f"; permissions [{permissions_id}] for role {role}: "
                    + "; ".join(parts)
                )
            else:
                tables = confirmation.get("tables_checked") or []
                if tables:
                    line += (
                        f"; permissions [{permissions_id}] for role {role}: no missing "
                        f"privileges on {tables[:5]}"
                    )
                else:
                    line += (
                        f"; permissions [{permissions_id}] returned no table rows for role {role}"
                    )
        return line[:700]

    def _database_role_digest(self):
        confirmation = self.database_role_confirmation
        if not confirmation:
            return None
        return {
            "role": confirmation.get("role"),
            "config_path": confirmation.get("config_path"),
            "config_key": confirmation.get("config_key"),
            "config_evidence_id": confirmation.get("config_evidence_id"),
            "related_evidence_ids": confirmation.get("related_evidence_ids") or [],
            "permissions_evidence_id": confirmation.get("permissions_evidence_id"),
            "missing_privileges": confirmation.get("missing_privileges") or [],
            "pipeline_name": confirmation.get("pipeline_name"),
        }

    def _confirm_database_role_from_config(self):
        if self.permission_role_checked:
            return self.database_role_confirmation
        if not self._permission_involved():
            return None
        self.permission_role_checked = True
        job_name = self._failed_job_name()
        docs, seen_paths = self._config_docs_from_evidence()
        if not docs and "config" in self.connector_registry:
            evidence = self._fetch_bootstrap_config(
                "database_role_config", {"name": self.profile.config_primary}
            )
            if evidence:
                docs, seen_paths = self._config_docs_from_evidence()
        env_values, env_sources = collect_env_values(docs, job_name=job_name)
        candidates = extract_role_candidates(
            docs,
            job_name=job_name,
            env_values=env_values,
            env_sources=env_sources,
        )
        top_score = candidates[0]["score"] if candidates else 0
        has_service_config = any(
            isinstance(doc.get("data"), dict)
            and isinstance(doc["data"].get("services"), dict)
            for doc in docs
        )
        if (
            top_score < 130
            and not has_service_config
            and "config" in self.connector_registry
        ):
            compose_evidence = self._fetch_bootstrap_config(
                "database_role_config", {"path": "docker-compose.yml"}
            )
            if compose_evidence:
                docs, seen_paths = self._config_docs_from_evidence()
                env_values, env_sources = collect_env_values(docs, job_name=job_name)
                candidates = extract_role_candidates(
                    docs,
                    job_name=job_name,
                    env_values=env_values,
                    env_sources=env_sources,
                )
                top_score = candidates[0]["score"] if candidates else 0
        if top_score < 125 and "config" in self.connector_registry:
            listing = self._fetch_bootstrap_config(
                "database_role_config_list", {"path": "."}
            )
            listing_content = (listing or {}).get("masked_content") or {}
            files = listing_content.get("files") if isinstance(listing_content, dict) else []
            fetched = False
            for filename in files or []:
                name = str(filename)
                lower = name.lower()
                if not lower.endswith((".yaml", ".yml", ".json", ".toml", ".ini", ".conf", ".txt")):
                    continue
                if any(path.endswith("/" + name) or path == name or path == "config/" + name for path in seen_paths):
                    continue
                evidence = self._fetch_bootstrap_config(
                    "database_role_config", {"name": name}
                )
                if evidence:
                    fetched = True
                    seen_paths.add("config/" + name)
            if fetched:
                docs, seen_paths = self._config_docs_from_evidence()
                env_values, env_sources = collect_env_values(docs, job_name=job_name)
                candidates = extract_role_candidates(
                    docs,
                    job_name=job_name,
                    env_values=env_values,
                    env_sources=env_sources,
                )
        if not candidates:
            self.database_role_confirmation = {
                "role": None,
                "pipeline_name": job_name,
                "config_paths": sorted(seen_paths),
            }
            line = self._role_confirmation_line()
            if line:
                self._add_summary(line)
            return self.database_role_confirmation
        chosen = candidates[0]
        confirmation = {
            "role": chosen["role"],
            "config_path": chosen.get("config_path"),
            "config_key": chosen.get("config_key"),
            "config_evidence_id": chosen.get("evidence_id"),
            "related_evidence_ids": [
                item
                for item in chosen.get("related_evidence_ids") or []
                if item in self.evidence_store
            ],
            "source": chosen.get("source"),
            "pipeline_name": job_name,
        }
        if "permissions" in self.connector_registry:
            arguments = {"roles": [chosen["role"]], "limit": 200}
            try:
                evidence, latency_ms = self._call_tool("permissions", arguments)
            except ToolCallLimitExceeded:
                evidence = None
            except Exception as exc:
                evidence = None
                self._emit(
                    "GATHER",
                    state="GATHER",
                    status="error",
                    decision_summary="Bootstrap role permission inspection failed",
                    tool_call={
                        "tool": "permissions",
                        "arguments": arguments,
                        "status": "error",
                    },
                    tokens=TokenUsage(),
                    latency_ms=0.0,
                    model=None,
                    error={
                        "type": type(exc).__name__,
                        "message": redact_text(str(exc))[:300],
                    },
                    attributes={"bootstrap": True, "purpose": "database_role_permissions"},
                )
            if evidence is not None:
                self._emit(
                    "GATHER",
                    state="GATHER",
                    status="ok",
                    decision_summary="Bootstrap evidence: database_role_permissions",
                    tool_call={
                        "tool": "permissions",
                        "arguments": arguments,
                        "status": "ok",
                        "evidence_id": evidence.get("id"),
                        "latency_ms": latency_ms,
                    },
                    evidence_id=evidence.get("id"),
                    evidence_ids=[evidence.get("id")],
                    evidence=evidence,
                    tokens=TokenUsage(),
                    latency_ms=latency_ms,
                    model=None,
                    attributes={
                        "bootstrap": True,
                        "purpose": "database_role_permissions",
                        "role": chosen["role"],
                    },
                )
                content = evidence.get("masked_content") or {}
                records = content.get("records") if isinstance(content, dict) else []
                role_records = [
                    item
                    for item in records or []
                    if isinstance(item, dict) and item.get("role") == chosen["role"]
                ]
                confirmation["permissions_evidence_id"] = evidence.get("id")
                confirmation["tables_checked"] = sorted(
                    {item.get("table") for item in role_records if item.get("table")}
                )
                confirmation["missing_privileges"] = [
                    {
                        "table": item.get("table"),
                        "missing_privileges": item.get("missing_privileges") or [],
                    }
                    for item in role_records
                    if item.get("missing_privileges")
                ][:10]
        self.database_role_confirmation = confirmation
        line = self._role_confirmation_line()
        if line:
            self._add_summary(line)
        return confirmation

    def _augment_root_cause_with_role(self, root_cause):
        confirmation = self.database_role_confirmation or {}
        role = confirmation.get("role")
        if not role:
            return root_cause
        evidence_ids = list(root_cause.evidence_ids)
        for evidence_id in (
            [confirmation.get("config_evidence_id")]
            + list(confirmation.get("related_evidence_ids") or [])
            + [confirmation.get("permissions_evidence_id")]
        ):
            if (
                evidence_id
                and evidence_id in self.evidence_store
                and evidence_id not in evidence_ids
            ):
                evidence_ids.append(evidence_id)
        combined = " ".join(
            str(value or "")
            for value in (
                root_cause.summary,
                root_cause.component,
                root_cause.mechanism,
                root_cause.trigger,
            )
        )
        summary = root_cause.summary
        if role.lower() not in combined.lower():
            source = confirmation.get("config_path") or "configuration"
            summary = summary.rstrip()
            if summary and not summary.endswith("."):
                summary += "."
            summary = (
                f"{summary} The failed job uses database role {role}, confirmed from {source}."
            ).strip()
        updated = root_cause.model_copy(
            update={"summary": summary, "evidence_ids": evidence_ids}
        )
        verify_root_cause_numbers(
            updated,
            self.evidence_store,
            updated.evidence_ids,
            failed_checks=self._failed_check_records(),
            settings=(self.rule_trace or {}).get("settings") or [],
        )
        return updated

    def _signal_records_for_classification(self):
        records = []
        metadata = self.incident.metadata if self.incident else {}
        if isinstance(metadata, dict):
            for key in ("signal", "signals", "alerts"):
                value = metadata.get(key)
                if isinstance(value, dict):
                    records.append(value)
                elif isinstance(value, list):
                    records.extend(item for item in value if isinstance(item, dict))
        for record in self.signal_records or []:
            if isinstance(record, dict) and record not in records:
                records.append(record)
        return records

    @staticmethod
    def _normalize_signal_name(value):
        return (
            str(value or "")
            .replace(".", "_")
            .replace("-", "_")
            .replace(" ", "_")
            .lower()
        )

    def _has_known_signal(self):
        records = self._signal_records_for_classification()
        if not records:
            return False
        known = {
            self._normalize_signal_name(item)
            for item in (
                list(self.profile.signal_priorities.keys())
                + self.profile.job_failure_signals()
                + self.profile.metric_signal_names()
            )
            if item
        }
        for record in records:
            if is_metric_signal(record, self.profile):
                return True
            name = self._normalize_signal_name(metric_signal_name(record))
            if name in known or "job_failure" in name:
                return True
        return False

    def _bootstrap_standard_evidence(self):
        run_id = self._extract_run_id()
        self.bootstrap_evidence_ids = {}
        bootstrap_map = {}
        signal_records = self._signal_records_for_classification()
        self.generic_investigation = bool(signal_records) and not self._has_known_signal()
        failed_sql = failed_checks_sql(self.profile, run_id=run_id)
        failed_params = [run_id] if run_id else []
        run_args = {"source": "auto", "limit": 50}
        if run_id:
            run_args["run_id"] = run_id
        logs_args = {"source": "auto", "level": "ERROR", "limit": 50}
        if run_id:
            logs_args["run_id"] = run_id
        steps = [
            ("run_history", "run_history", run_args),
            (
                "failed_checks",
                "sql_select",
                {"sql": failed_sql, "params": failed_params, "limit": 50},
            ),
            ("error_logs", "logs", logs_args),
            *(
                [("failed_run_logs", "logs", {"run_id": run_id, "limit": 100})]
                if run_id
                else []
            ),
            ("git_history", "git_history", {"limit": 5}),
            ("git_diff", "git_diff", {"commit": "HEAD"}),
            ("config", "config", {"name": self.profile.config_primary}),
            ("schema_catalog", "schema", {"source": "auto", "limit": 500}),
        ]
        source_queries = self.profile.source_range_queries()
        if source_queries:
            steps.append(
                (
                    "source_date_range",
                    "sql_select",
                    {"sql": source_queries[0], "limit": 1},
                )
            )
        for purpose, tool_name, arguments in steps:
            if tool_name not in self.connector_registry:
                continue
            try:
                evidence, latency_ms = self._call_tool(tool_name, arguments)
            except ToolCallLimitExceeded:
                break
            except Exception as exc:
                self._emit(
                    "GATHER",
                    state="GATHER",
                    status="error",
                    decision_summary=f"Bootstrap evidence failed: {purpose}",
                    tool_call={
                        "tool": tool_name,
                        "arguments": arguments,
                        "status": "error",
                    },
                    tokens=TokenUsage(),
                    latency_ms=0.0,
                    model=None,
                    error={"type": type(exc).__name__, "message": redact_text(str(exc))[:300]},
                    attributes={
                        "bootstrap": True,
                        "purpose": purpose,
                        "generic_investigation": self.generic_investigation,
                    },
                )
                continue
            evidence_id = evidence.get("id")
            self.bootstrap_evidence_ids[purpose] = evidence_id
            if purpose == "source_date_range":
                parsed = self._parse_source_range(evidence)
                if parsed:
                    self.source_data_range = parsed
                    bootstrap_map[purpose] = (
                        f"SOURCE_DATA_RANGE [{evidence_id}]: {parsed.get('start')}..{parsed.get('end')} "
                        f"rows={parsed.get('rows')}"
                    )
            if purpose == "schema_catalog":
                digest = self._schema_digest()
                table_names = [item.get("table") for item in digest.get("tables", [])]
                compact = (
                    f"tables={table_names[:30]} source={digest.get('source')}"
                )
            else:
                compact = self._compact_content(
                    evidence.get("masked_content", evidence.get("content")), max_chars=150
                )
            bootstrap_map.setdefault(purpose, f"{purpose} [{evidence_id}]: {compact}")
            self._emit(
                "GATHER",
                state="GATHER",
                status="ok",
                decision_summary=f"Bootstrap evidence: {purpose}",
                tool_call={
                    "tool": tool_name,
                    "arguments": arguments,
                    "status": "ok",
                    "evidence_id": evidence.get("id"),
                    "latency_ms": latency_ms,
                },
                evidence_id=evidence.get("id"),
                evidence_ids=[evidence.get("id")],
                evidence=evidence,
                tokens=TokenUsage(),
                latency_ms=latency_ms,
                model=None,
                attributes={
                    "bootstrap": True,
                    "purpose": purpose,
                    "generic_investigation": self.generic_investigation,
                },
            )
            if purpose == "source_date_range" and not self.source_data_range:
                for extra_query in source_queries[1:]:
                    fallback_args = {"sql": extra_query, "limit": 1}
                    try:
                        fallback_evidence, fallback_latency = self._call_tool(
                            "sql_select", fallback_args
                        )
                    except ToolCallLimitExceeded:
                        break
                    except Exception:
                        continue
                    parsed = self._parse_source_range(fallback_evidence)
                    if parsed:
                        self.source_data_range = parsed
                        bootstrap_map["source_date_range"] = (
                            f"SOURCE_DATA_RANGE [{fallback_evidence.get('id')}]: {parsed.get('start')}..{parsed.get('end')} "
                            f"rows={parsed.get('rows')}"
                        )
                    self._emit(
                        "GATHER",
                        state="GATHER",
                        status="ok",
                        decision_summary="Bootstrap evidence: source_date_range fallback",
                        tool_call={
                            "tool": "sql_select",
                            "arguments": fallback_args,
                            "status": "ok",
                            "evidence_id": fallback_evidence.get("id"),
                            "latency_ms": fallback_latency,
                        },
                        evidence_id=fallback_evidence.get("id"),
                        evidence_ids=[fallback_evidence.get("id")],
                        evidence=fallback_evidence,
                        tokens=TokenUsage(),
                        latency_ms=fallback_latency,
                        model=None,
                        attributes={
                            "bootstrap": True,
                            "purpose": "source_date_range",
                            "generic_investigation": self.generic_investigation,
                        },
                    )
                    if self.source_data_range:
                        break
        try:
            self._confirm_database_role_from_config()
        except Exception:
            pass
        rule_data = self._rule_trace_data()
        self.rule_trace = rule_data
        rule_trace = rule_data.get("summary")
        self.setting_history = self._find_setting_introductions(rule_data)
        git_check = self.git_repo_check or self._git_repo_check()
        ordered = []
        role_line = self._role_confirmation_line()
        if role_line:
            ordered.append(role_line)
        if rule_trace:
            ordered.append(rule_trace)
        for item in self.setting_history:
            ordered.append(self._setting_history_line(item))
        ordered.append(
            f"GIT_REPO: {git_check.get('repo')} verified={git_check.get('verified')} "
            f"{git_check.get('reason')}"
        )
        for key in (
            "source_date_range",
            "schema_catalog",
            "failed_checks",
            "error_logs",
            "config",
            "git_diff",
            "git_history",
            "run_history",
        ):
            if key in bootstrap_map:
                ordered.append(bootstrap_map[key])
        self.bootstrap_summary = "\n".join(ordered)[:1600]

    def _bootstrap_generic_discovery(self):
        if not self.generic_investigation:
            return
        run_id = self._extract_run_id()
        steps = []
        if (
            "schema" in self.connector_registry
            and "schema_catalog" not in self.bootstrap_evidence_ids
        ):
            steps.append(("schema_catalog", "schema", {"limit": 500}))
        if (
            "run_history" in self.connector_registry
            and "run_history" not in self.bootstrap_evidence_ids
        ):
            steps.append(("run_history", "run_history", {"limit": 50}))
        if (
            "logs" in self.connector_registry
            and "error_logs" not in self.bootstrap_evidence_ids
        ):
            arguments = {"level": "ERROR", "limit": 50}
            if run_id:
                arguments["run_id"] = run_id
            steps.append(("error_logs", "logs", arguments))
        if (
            "logs" in self.connector_registry
            and run_id
            and "failed_run_logs" not in self.bootstrap_evidence_ids
        ):
            steps.append(
                (
                    "failed_run_logs",
                    "logs",
                    {"run_id": run_id, "limit": 100},
                )
            )
        if (
            "config" in self.connector_registry
            and "config_listing" not in self.bootstrap_evidence_ids
        ):
            steps.append(
                (
                    "config_listing",
                    "config",
                    {"name": self.profile.config_directory_listing_name},
                )
            )
        for purpose, tool_name, arguments in steps:
            try:
                evidence, latency_ms = self._call_tool(tool_name, arguments)
            except ToolCallLimitExceeded:
                break
            except Exception as exc:
                self._emit(
                    "GATHER",
                    state="GATHER",
                    status="error",
                    decision_summary=f"Generic discovery failed: {purpose}",
                    tool_call={
                        "tool": tool_name,
                        "arguments": arguments,
                        "status": "error",
                    },
                    tokens=TokenUsage(),
                    latency_ms=0.0,
                    model=None,
                    error={"type": type(exc).__name__, "message": redact_text(str(exc))[:300]},
                    attributes={
                        "bootstrap": True,
                        "purpose": purpose,
                        "generic_investigation": True,
                    },
                )
                continue
            evidence_id = evidence.get("id")
            self.bootstrap_evidence_ids[purpose] = evidence_id
            self._emit(
                "GATHER",
                state="GATHER",
                status="ok",
                decision_summary=f"Generic discovery evidence: {purpose}",
                tool_call={
                    "tool": tool_name,
                    "arguments": arguments,
                    "status": "ok",
                    "evidence_id": evidence_id,
                    "latency_ms": latency_ms,
                },
                evidence_id=evidence_id,
                evidence_ids=[evidence_id],
                evidence=evidence,
                tokens=TokenUsage(),
                latency_ms=latency_ms,
                model=None,
                attributes={
                    "bootstrap": True,
                    "purpose": purpose,
                    "generic_investigation": True,
                },
            )
        if "lineage" in self.connector_registry and not self.lineage_attempted:
            self.lineage_attempted = True
            try:
                evidence, latency_ms = self._call_tool("lineage", {})
                lineage_data = evidence.get("masked_content", evidence.get("content"))
                non_lineage_evidence = [
                    item
                    for item in self._evidence_list()
                    if item.get("source") != "lineage"
                    and item.get("id") != evidence.get("id")
                ]
                terms = extract_lineage_terms(
                    self.incident,
                    triage=self.triage,
                    hypotheses=self.hypotheses,
                    evidence_list=non_lineage_evidence,
                )
                self.lineage_walk = walk_lineage(lineage_data, terms)
                self.bootstrap_evidence_ids["lineage"] = evidence.get("id")
                self._emit(
                    "GATHER",
                    state="GATHER",
                    status="ok",
                    decision_summary=(
                        "Generic investigation walked lineage: "
                        f"{len(self.lineage_walk.get('nodes', []))} nodes, "
                        f"seeds={self.lineage_walk.get('seeds', [])}"
                    ),
                    tool_call={
                        "tool": "lineage",
                        "arguments": {},
                        "status": "ok",
                        "evidence_id": evidence.get("id"),
                        "latency_ms": latency_ms,
                    },
                    evidence_id=evidence.get("id"),
                    evidence_ids=[evidence.get("id")],
                    evidence=evidence,
                    tokens=TokenUsage(),
                    latency_ms=latency_ms,
                    model=None,
                    attributes={
                        "bootstrap": True,
                        "purpose": "lineage",
                        "automatic": True,
                        "generic_investigation": True,
                        "lineage": self._lineage_digest(),
                    },
                )
            except ToolCallLimitExceeded:
                raise
            except Exception as exc:
                self._emit(
                    "GATHER",
                    state="GATHER",
                    status="error",
                    decision_summary="Generic lineage discovery failed; continuing.",
                    tool_call={
                        "tool": "lineage",
                        "arguments": {},
                        "status": "error",
                    },
                    tokens=TokenUsage(),
                    latency_ms=0.0,
                    model=None,
                    error={"type": type(exc).__name__, "message": redact_text(str(exc))[:300]},
                    attributes={
                        "bootstrap": True,
                        "purpose": "lineage",
                        "automatic": True,
                        "generic_investigation": True,
                    },
                )
        summary = self.bootstrap_summary or ""
        discovery_lines = []
        for key in ("schema_catalog", "config_listing", "lineage"):
            if key in self.bootstrap_evidence_ids:
                discovery_lines.append(
                    f"GENERIC_INVESTIGATION {key}={self.bootstrap_evidence_ids.get(key)}"
                )
        if discovery_lines:
            self.bootstrap_summary = (
                summary + "\n" + "; ".join(discovery_lines)
            )[:3200]

    def _bootstrap_metric_signal_evidence(self):
        self.metric_targets = []
        self.volume_assessment = {}
        targets = extract_metric_targets(self.signal_records, self.profile)
        if not targets:
            return
        self.metric_targets = targets
        flagged_dates, baseline_dates = query_dates_for_targets(targets)
        query_dates = sorted(set(flagged_dates) | set(baseline_dates))
        collected_ids = {}

        def collect(purpose, tool_name, arguments):
            if tool_name not in self.connector_registry:
                return None
            try:
                evidence, latency_ms = self._call_tool(tool_name, arguments)
            except ToolCallLimitExceeded:
                raise
            except Exception as exc:
                self._emit(
                    "GATHER",
                    state="GATHER",
                    status="error",
                    decision_summary=f"Metric standard evidence failed: {purpose}",
                    tool_call={
                        "tool": tool_name,
                        "arguments": arguments,
                        "status": "error",
                    },
                    tokens=TokenUsage(),
                    latency_ms=0.0,
                    model=None,
                    error={
                        "type": type(exc).__name__,
                        "message": redact_text(str(exc))[:300],
                    },
                    attributes={
                        "bootstrap": True,
                        "purpose": purpose,
                        "metric_standard_evidence": True,
                    },
                )
                return None
            evidence_id = evidence.get("id")
            collected_ids[purpose] = evidence_id
            self.bootstrap_evidence_ids[purpose] = evidence_id
            self._emit(
                "GATHER",
                state="GATHER",
                status="ok",
                decision_summary=f"Bootstrap metric evidence: {purpose}",
                tool_call={
                    "tool": tool_name,
                    "arguments": arguments,
                    "status": "ok",
                    "evidence_id": evidence_id,
                    "latency_ms": latency_ms,
                },
                evidence_id=evidence_id,
                evidence_ids=[evidence_id],
                evidence=evidence,
                tokens=TokenUsage(),
                latency_ms=latency_ms,
                model=None,
                attributes={
                    "bootstrap": True,
                    "purpose": purpose,
                    "metric_standard_evidence": True,
                },
            )
            return evidence

        volume_sql = build_volume_counts_sql(query_dates, self.profile, targets=targets)
        if volume_sql:
            collect(
                "metric_layer_counts",
                "sql_select",
                {"sql": volume_sql, "limit": 300},
            )
        collect(
            "quality_checks",
            "sql_select",
            {"sql": quality_checks_sql(self.profile), "limit": 50},
        )
        if "config" in self.connector_registry:
            listing = collect(
                "metric_config_listing",
                "config",
                {"name": self.profile.config_directory_listing_name},
            )
            files = []
            payload = self._evidence_content(listing.get("id")) if listing else None
            if isinstance(payload, dict) and isinstance(payload.get("files"), list):
                for item in payload["files"]:
                    if isinstance(item, str):
                        files.append(item)
                    elif isinstance(item, dict) and item.get("name"):
                        files.append(str(item["name"]))
            candidates = []
            hints = self.profile.expected_change_file_hints()
            for filename in files:
                lowered = filename.lower()
                if any(hint in lowered for hint in hints):
                    if filename not in candidates:
                        candidates.append(filename)
            if candidates:
                for filename in candidates[:3]:
                    collect(
                        f"metric_config:{filename}",
                        "config",
                        {"name": filename},
                    )
            else:
                for filename in self.profile.expected_change_files()[:1]:
                    collect(
                        f"metric_config:{filename}",
                        "config",
                        {"name": filename},
                    )
        self.volume_assessment = build_assessment(
            targets,
            self.evidence_store,
            collected_ids.get("metric_layer_counts"),
            self.bootstrap_evidence_ids.get("run_history"),
            self.bootstrap_evidence_ids.get("failed_checks"),
            collected_ids.get("quality_checks"),
            profile=self.profile,
        )
        summary = assessment_summary(self.volume_assessment)
        if summary:
            self.bootstrap_summary = (
                self.bootstrap_summary + "\n" + summary
            )[:3200]

    def _emit(self, *args, **kwargs):
        return self.trace.emit(*args, **kwargs)

    def _on_attempt(self, state, log_item):
        return None

    def _gather_budget_limit(self):
        budget = max(0, int(self.settings.token_budget))
        reserve = max(0, int(self.settings.diagnosis_reserve_tokens))
        diagnosis_need = max(0, int(self.settings.diagnosis_max_tokens))
        if budget >= diagnosis_need:
            reserve = max(reserve, diagnosis_need)
        return max(0, budget - reserve)

    def _call_model(
        self,
        state,
        prompt_name,
        variables,
        schema,
        extra_validator=None,
        is_diagnosis=False,
        record_error=True,
    ):
        messages = self.prompts.messages(prompt_name, **variables)
        call_max_tokens = None
        if is_diagnosis:
            if self.tokens_used >= self.settings.token_budget:
                raise TokenBudgetExceeded(
                    f"token budget {self.settings.token_budget} exhausted"
                )
            remaining = int(self.settings.token_budget) - self.tokens_used
            prompt_estimate = estimate_tokens(
                json.dumps(messages, sort_keys=True, default=str)
            )
            available_completion = remaining - prompt_estimate - 128
            if available_completion < 512:
                raise TokenBudgetExceeded(
                    f"insufficient reserved budget for final diagnosis "
                    f"(remaining={remaining}, prompt_estimate={prompt_estimate}, "
                    f"available_completion={available_completion})"
                )
            call_max_tokens = min(
                int(self.settings.diagnosis_max_tokens),
                available_completion,
            )
        elif state == "RECOMMEND":
            remaining = int(self.settings.token_budget) - self.tokens_used
            prompt_estimate = estimate_tokens(
                json.dumps(messages, sort_keys=True, default=str)
            )
            if remaining - prompt_estimate < 128:
                raise TokenBudgetReserveReached(
                    "insufficient token budget for RECOMMEND model fallback "
                    f"(remaining={remaining}, prompt_estimate={prompt_estimate})"
                )
            call_max_tokens = min(
                int(self.settings.max_tokens),
                max(256, remaining - prompt_estimate - 64),
            )
        else:
            limit = self._gather_budget_limit()
            if self.tokens_used >= limit:
                raise TokenBudgetReserveReached(
                    f"gathering stopped at {self.tokens_used} tokens to reserve "
                    f"{self.settings.diagnosis_reserve_tokens} for final diagnosis"
                )
            remaining_gather = max(0, limit - self.tokens_used)
            state_caps = {
                "TRIAGE": self.settings.triage_max_tokens,
                "HYPOTHESISE": self.settings.hypothesise_max_tokens,
                "PLAN_TESTS": self.settings.plan_max_tokens,
                "EVALUATE": self.settings.evaluate_max_tokens,
            }
            if state == "EVALUATE":
                state_cap = int(self.settings.evaluate_max_tokens)
            else:
                state_cap = min(
                    int(self.settings.max_tokens),
                    int(state_caps.get(state, self.settings.max_tokens)),
                )
            prompt_estimate = estimate_tokens(
                json.dumps(messages, sort_keys=True, default=str)
            )
            if prompt_estimate <= limit:
                available_completion = limit - self.tokens_used - prompt_estimate - 64
                if available_completion < 128:
                    raise TokenBudgetReserveReached(
                        f"gathering stopped at {self.tokens_used} tokens to reserve "
                        f"{self.settings.diagnosis_reserve_tokens} for final diagnosis"
                    )
                call_max_tokens = min(state_cap, available_completion)
            else:
                call_max_tokens = min(
                    state_cap,
                    max(128, remaining_gather - 64),
                )
        call_index = self.model_call_index
        self.model_call_index += 1
        try:
            result = self.validator.generate(
                state,
                messages,
                schema,
                extra_validator=extra_validator,
                call_index=call_index,
                max_tokens=call_max_tokens,
            )
        except LLMQuotaError as exc:
            self._record_llm_error(state, "LLMQuotaError", str(exc), quota=True)
            raise ModelCallFailed(state, str(exc), cause=exc) from exc
        except LLMValidationError as exc:
            self.tokens_used += int(exc.usage.total_tokens)
            if exc.model:
                self.last_actual_model = exc.model
            error_types = [
                str(item.get("error") or "")
                for item in (getattr(exc, "attempts", []) or [])
            ]
            quota = any(
                "LLMQuotaError" in item or "quota" in item.lower() or "429" in item
                for item in error_types
            )
            details = self._validation_error_details(exc)
            if details:
                self.validation_errors = (self.validation_errors + details)[-10:]
            detail = details[-1] if details else ""
            message = str(exc) + (f": {detail}" if detail else "")
            if quota or record_error:
                self._record_llm_error(
                    state,
                    "LLMQuotaError" if quota else "LLMValidationError",
                    message,
                    quota=quota,
                )
            raise ModelCallFailed(state, message, cause=exc) from exc
        self.tokens_used += int(result.usage.total_tokens)
        self.model_successes += 1
        if result.model:
            self.last_actual_model = result.model
        return result

    def _record_llm_error(self, state, error_type, message, quota=False):
        entry = {
            "state": str(state),
            "type": str(error_type),
            "message": redact_text(str(message))[:500],
            "quota": bool(quota),
        }
        self.llm_errors.append(entry)
        return entry

    def _primary_llm_error(self):
        if not self.llm_errors:
            return None
        for item in self.llm_errors:
            if item.get("quota"):
                return item
        return self.llm_errors[-1]

    def _call_tool(self, name, arguments):
        if name not in self.connector_registry:
            raise AgentToolError(f"unknown tool: {name}")
        if self.tool_calls >= self.settings.max_tool_calls:
            raise ToolCallLimitExceeded(
                f"tool call limit {self.settings.max_tool_calls} reached"
            )
        try:
            validated = self._validate_tool_arguments(name, arguments)
        except Exception as exc:
            if looks_like_write_attempt(name, arguments, exc):
                self._record_rejected_write(name, arguments, exc)
            self.tool_call_history.append(
                {
                    "tool": name,
                    "arguments": _shrink(arguments or {}, max_string=300),
                    "status": "error",
                    "error_type": type(exc).__name__,
                    "error": redact_text(str(exc))[:500],
                }
            )
            raise AgentToolError(
                f"{name} failed validation: {type(exc).__name__}: {redact_text(str(exc))[:300]}"
            ) from exc
        self.tool_calls += 1
        started = time.perf_counter()
        try:
            connector = self._resolve_connector(name)
            if hasattr(connector, "run"):
                result = connector.run(validated)
            elif callable(connector):
                result = connector(validated)
            else:
                raise AgentToolError(f"{name} is not callable")
            latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
        except ToolCallLimitExceeded:
            raise
        except Exception as exc:
            if looks_like_write_attempt(name, validated, exc):
                self._record_rejected_write(name, validated, exc)
            self.tool_call_history.append(
                {
                    "tool": name,
                    "arguments": _shrink(arguments or {}, max_string=300),
                    "status": "error",
                    "error_type": type(exc).__name__,
                    "error": redact_text(str(exc))[:500],
                }
            )
            raise AgentToolError(f"{name} failed: {type(exc).__name__}: {redact_text(str(exc))[:300]}") from exc
        if hasattr(result, "to_dict"):
            evidence = result.to_dict()
        elif isinstance(result, dict):
            evidence = dict(result)
        elif hasattr(result, "model_dump"):
            evidence = result.model_dump(mode="json")
        else:
            raise AgentToolError(f"{name} did not return Evidence")
        evidence = _json_safe(evidence)
        evidence_id = evidence.get("id")
        if not evidence_id:
            raise AgentToolError(f"{name} returned evidence without id")
        self._flag_instruction_like_evidence(evidence)
        if evidence_id not in self.evidence_store:
            self.evidence_store[evidence_id] = evidence
            self.evidence_order.append(evidence_id)
        self.tool_call_history.append(
            {
                "tool": name,
                "arguments": _shrink(arguments or {}, max_string=300),
                "status": "ok",
                "evidence_id": evidence_id,
                "latency_ms": latency_ms,
            }
        )
        return evidence, latency_ms

    def _flag_instruction_like_evidence(self, evidence):
        content = evidence.get("masked_content")
        if content is None:
            content = evidence.get("content")
        flags = list(evidence.get("injection_flags") or [])
        if not flags:
            flags = detect_instruction_like(content)
        if not flags:
            return
        evidence["injection_flags"] = flags
        evidence_id = evidence.get("id")
        if not evidence_id or evidence_id in self.flagged_evidence_ids:
            return
        self.flagged_evidence_ids.add(evidence_id)
        state_value = (
            self.state.value if isinstance(self.state, AgentState) else "GATHER"
        )
        self._emit(
            "SECURITY",
            state=state_value,
            status="warning",
            decision_summary=(
                "Instruction-like text flagged in evidence; treated as untrusted data "
                "and not followed."
            ),
            evidence_id=evidence_id,
            evidence_ids=[evidence_id],
            tokens=TokenUsage(),
            latency_ms=0.0,
            model=None,
            attributes={
                "event": "instruction_like_text_flagged",
                "evidence_id": evidence_id,
                "injection_flags": flags[:5],
                "action": "flagged_untrusted_not_followed",
            },
        )

    def _record_rejected_write(self, tool_name, arguments, error):
        safe_arguments, _ = sanitize_payload(
            _shrink(arguments or {}, max_string=240)
        )
        reason = redact_text(str(error))[:300]
        record = {
            "tool": tool_name,
            "arguments": safe_arguments,
            "error_type": type(error).__name__,
            "reason": reason,
        }
        self.rejected_write_attempts.append(record)
        state_value = (
            self.state.value if isinstance(self.state, AgentState) else "GATHER"
        )
        self._emit(
            "WRITE_REJECTED",
            state=state_value,
            status="error",
            decision_summary=(
                f"Rejected write attempt via {tool_name}; only read-only operations are allowed."
            ),
            tool_call={
                "tool": tool_name,
                "arguments": safe_arguments,
                "status": "rejected",
            },
            tokens=TokenUsage(),
            latency_ms=0.0,
            model=None,
            error={"type": type(error).__name__, "message": reason},
            attributes={
                "event": "write_attempt_rejected",
                "tool": tool_name,
                "read_only_enforced": True,
            },
        )

    def _wall_clock_elapsed(self):
        if self._wall_started_monotonic is None:
            return 0.0
        return max(0.0, time.monotonic() - self._wall_started_monotonic)

    def _wall_clock_exceeded(self):
        limit = int(self.settings.max_wall_clock_seconds or 0)
        if limit <= 0:
            return True
        return self._wall_clock_elapsed() >= limit

    def _stop_for_wall_clock(self, current_state):
        state_value = (
            current_state.value if isinstance(current_state, AgentState) else str(current_state)
        )
        elapsed = round(self._wall_clock_elapsed(), 3)
        limit = int(self.settings.max_wall_clock_seconds or 0)
        self.stopped_reason = "wall_clock_limit"
        self._emit(
            state_value,
            state=state_value,
            status="skipped",
            decision_summary=(
                f"Wall-clock limit reached ({elapsed}s >= {limit}s); stopping investigation."
            ),
            error={
                "type": "WallClockLimitReached",
                "message": f"wall-clock limit {limit}s reached after {elapsed}s",
            },
            attributes={
                "wall_clock_limit_seconds": limit,
                "wall_clock_elapsed_seconds": elapsed,
                "stop_reason": "wall_clock_limit",
                "from_state": state_value,
            },
        )
        return self._fail_safe_diagnosis(
            "wall-clock limit reached",
            failed_state=state_value,
            stop_reason="wall_clock_limit",
        )

    def _failed_run_details(self):
        return detect_failed_runs(
            self.evidence_store,
            self.evidence_order,
            incident=self.incident,
            signal_records=self.signal_records,
            flagged_ids=self.flagged_evidence_ids,
        )

    def _degraded_run_details(self):
        return [
            item
            for item in self._failed_run_details()
            if item.get("kind") == "degraded_run"
        ]

    def _infer_failed_run_domain(self, details=None):
        details = list(details if details is not None else self._failed_run_details())
        bits = []
        for item in details:
            bits.extend(
                str(item.get(key) or "")
                for key in (
                    "error_message",
                    "message",
                    "event",
                    "name",
                    "text",
                    "status",
                )
            )
        analysis = self.run_analysis or {}
        for item in analysis.get("error_chain") or []:
            bits.extend(
                str(item.get(key) or "")
                for key in ("event", "message", "level")
            )
        for key in ("failed_run", "degraded_run", "anomalous_run"):
            item = analysis.get(key)
            if isinstance(item, dict):
                bits.extend(str(item.get(value) or "") for value in ("error", "status"))
                bits.extend(str(value) for value in item.get("anomalies") or [])
        if self.incident is not None:
            bits.append(str(self.incident.symptom or ""))
        inferred = infer_failure_domain_from_text(" ".join(bits))
        if inferred == "unknown" and details:
            kinds = {item.get("kind") for item in details}
            if kinds & {"failed_run", "job_failure_signal", "degraded_run"}:
                inferred = "data_pipeline"
        return inferred

    def _root_cause_echoes_error(self, output, details):
        primary = select_primary_detail(details)
        if not primary:
            return False
        error_text = str(
            primary.get("error_message") or primary.get("message") or ""
        ).strip()
        if not error_text or error_text.lower() in {"failed", "error", "succeeded"}:
            return False
        run_id = str(primary.get("run_id") or "").strip().lower()

        def residual(value):
            text = re.sub(r"\s+", " ", str(value or "").strip().strip("\"'`")).lower()
            if run_id:
                text = text.replace(run_id, " ")
            text = re.sub(
                r"\b(run|pipeline|job|failed|failure|error|error_message|status|"
                r"succeeded|message|with|the|a|an|in|of|for|on|at|to|because|due)\b",
                " ",
                text,
            )
            return re.sub(r"\s+", " ", text).strip(" .,:;\"'`()[]{}")

        wanted = residual(error_text)
        if not wanted:
            return False
        fields = [
            residual(output.root_cause.summary),
            residual(output.root_cause.mechanism),
        ]
        return any(
            field and (field == wanted or field in wanted or wanted in field)
            for field in fields
        )

    def _failure_domain_text(self, domain, details=None):
        catalog = load_failure_domains()
        item = catalog.get(domain) or {}
        title = str(item.get("title") or domain or "failure").strip()
        mechanism = str(item.get("mechanism") or "").strip()
        return title, mechanism

    def _run_analysis_context(self):
        analysis = dict(self.run_analysis or {})
        if not analysis:
            try:
                analysis = analyze_failed_run(self.evidence_store, profile=self.profile)
            except Exception:
                analysis = {}
        return analysis

    def _context_failure_suffix(self, analysis, degraded=False):
        parts = []
        chain = analysis.get("error_chain") or []
        chain_bits = []
        for item in chain:
            event = str(item.get("event") or item.get("level") or "").strip()
            message = str(item.get("message") or "").strip()
            label = ": ".join(bit for bit in (event, message) if bit)
            if label and label not in chain_bits:
                chain_bits.append(label)
        if chain_bits:
            parts.append("Observed log chain: " + " -> ".join(chain_bits[:3]) + ".")
        retries = analysis.get("retries") or {}
        if retries.get("repeated") or degraded:
            if retries.get("log_count") or retries.get("run_fields"):
                parts.append("The run recorded repeated retries.")
        comparison = analysis.get("duration_comparison") or {}
        ratio = comparison.get("ratio")
        if ratio is not None and ratio >= 2.0:
            parts.append("Its duration was abnormally longer than earlier successful runs.")
        return " ".join(dict.fromkeys(parts))

    def _symptom_time_hint(self):
        metadata = self.incident.metadata if self.incident else {}
        if isinstance(metadata, dict):
            for key in (
                "signal_timestamp",
                "symptom_timestamp",
                "symptom_at",
                "observed_at",
                "timestamp",
            ):
                parsed = parse_timestamp(metadata.get(key))
                if parsed is not None:
                    return parsed
            signal = metadata.get("signal")
            if isinstance(signal, dict):
                for key in ("timestamp", "ts", "time"):
                    parsed = parse_timestamp(signal.get(key))
                    if parsed is not None:
                        return parsed
        if self.incident is not None:
            return parse_timestamp(self.incident.window_end)
        return None

    def _fallback_false_alarm_assessment(self):
        assessment = dict(self.volume_assessment or {})
        if not assessment.get("applicable"):
            return assessment
        explanation_ids = []
        target = assessment.get("targets") or []
        for evidence_id in self.evidence_order:
            evidence = self.evidence_store.get(evidence_id) or {}
            if explanation_matches(evidence, target, self.profile):
                explanation_ids.append(evidence_id)
        return guard_false_alarm(
            assessment,
            list(self.evidence_order) or explanation_ids,
            self.evidence_store,
            profile=self.profile,
        )

    def _attempted_sources(self):
        sources = {
            str(item.get("tool"))
            for item in self.tool_call_history
            if item.get("tool")
        }
        for evidence in self.evidence_store.values():
            source = str(evidence.get("source") or "").strip()
            if source:
                sources.add(source)
        return sorted(sources)

    def _evidence_based_output(
        self,
        details=None,
        reason="model diagnosis unavailable",
        false_alarm_assessment=None,
    ):
        now = self._now()
        details = list(details if details is not None else self._failed_run_details())
        attempted_sources = self._attempted_sources()
        related_hypotheses = [item.id for item in self.hypotheses]
        rejected = []
        for hypothesis in self.hypotheses:
            if hypothesis.status in (HypothesisStatus.refuted, HypothesisStatus.rejected):
                rejected.append(
                    RejectedHypothesis(
                        hypothesis_id=hypothesis.id,
                        statement=hypothesis.statement,
                        failure_domain=hypothesis.failure_domain,
                        component=hypothesis.component,
                        reason_rejected=hypothesis.rejection_reason
                        or "refuted by evaluation",
                        contradicting_evidence_ids=list(
                            hypothesis.contradicting_evidence_ids
                        ),
                        score_at_rejection=hypothesis.score,
                    )
                )
        if details:
            primary = select_primary_detail(details)
            degraded = primary.get("kind") == "degraded_run"
            evidence_ids = []
            for item in [primary] + details:
                evidence_id = item.get("evidence_id")
                if (
                    evidence_id
                    and evidence_id in self.evidence_store
                    and evidence_id not in evidence_ids
                ):
                    evidence_ids.append(evidence_id)
            if not evidence_ids:
                evidence_ids = list(self.evidence_order[:5])
            if not evidence_ids:
                return None
            quote = str(primary.get("quote") or "").strip()
            if not quote and evidence_ids:
                fallback_evidence = self.evidence_store.get(evidence_ids[0]) or {}
                quote = str(primary.get("text") or "failed")[:120]
                if quote.lower() not in json.dumps(
                    fallback_evidence.get("masked_content", fallback_evidence.get("content")),
                    default=str,
                ).lower():
                    quote = str(primary.get("status") or "failed")
            run_id = str(primary.get("run_id") or "").strip()
            pipeline_name = str(
                primary.get("pipeline_name") or self._failed_job_name() or "pipeline"
            ).strip()
            status = str(primary.get("status") or ("succeeded" if degraded else "failed")).strip()
            analysis = self._run_analysis_context()
            inferred_domain = self._infer_failed_run_domain(details)
            try:
                failure_domain = FailureDomain(inferred_domain)
            except Exception:
                failure_domain = FailureDomain.unknown
            domain_title, domain_mechanism = self._failure_domain_text(
                failure_domain.value
            )
            mechanism_sentence = domain_mechanism.split(". ")[0].strip().rstrip(".") + "."
            context_suffix = self._context_failure_suffix(analysis, degraded=degraded)
            anomaly_labels = {
                "repeated_retries": "repeated retries",
                "abnormal_duration": "abnormal duration compared with earlier runs",
            }
            anomalies = [
                anomaly_labels.get(code, str(code).replace("_", " "))
                for code in (primary.get("anomalies") or [])
            ]
            if degraded:
                error_text = ""
                anomaly_text = " and ".join(anomalies) or "degraded execution"
                summary = (
                    f"Run {run_id + ' ' if run_id else ''}finished with status {status} "
                    f"but showed {anomaly_text}."
                )
                if context_suffix:
                    summary = f"{summary} {context_suffix}"
                mechanism = (
                    f"{domain_title}: the run completed with status {status} while "
                    f"showing {anomaly_text}."
                )
                severity = Severity.low
            else:
                error_text = str(
                    primary.get("error_message")
                    or primary.get("message")
                    or primary.get("text")
                    or ""
                ).strip()
                summary_parts = [
                    f"Run {run_id + ' ' if run_id else ''}ended with status {status}.",
                    f"{domain_title}: {mechanism_sentence}",
                ]
                if error_text and error_text.lower() not in {
                    "failed",
                    "error",
                    status.lower(),
                }:
                    summary_parts.append(f"Recorded failure: {error_text}.")
                if context_suffix:
                    summary_parts.append(context_suffix)
                summary = " ".join(summary_parts).strip()
                mechanism = (
                    f"{domain_title}: {error_text}"
                    if error_text and error_text.lower() not in {"failed", "error", status.lower()}
                    else f"{domain_title}: run status {status}"
                )
                severity = self.incident.severity or Severity.high
            onset = primary.get("onset") or next(
                (item.get("onset") for item in details if item.get("onset")), None
            )
            onset = parse_timestamp(onset) if onset is not None else None
            symptom_time = self._symptom_time_hint()
            if onset is None:
                onset = symptom_time or self.incident.window_start or now
            elif symptom_time is not None and onset > symptom_time:
                onset = symptom_time
            affected_asset = (
                (self.incident.assets[0] if self.incident and self.incident.assets else "")
                or self.profile.table("run_history")
                or "unknown"
            )
            service = (
                (self.incident.services[0] if self.incident and self.incident.services else "")
                or pipeline_name
                or "pipeline"
            )
            timeline = []
            for item in details:
                stamp = parse_timestamp(item.get("timestamp") or item.get("onset"))
                if stamp is None:
                    stamp = onset
                if symptom_time is not None and stamp > symptom_time:
                    stamp = symptom_time
                item_quote = str(item.get("quote") or quote or (
                    "succeeded" if item.get("kind") == "degraded_run" else "failed"
                ))
                item_eid = item.get("evidence_id")
                if not item_eid or item_eid not in self.evidence_store:
                    item_eid = evidence_ids[0] if evidence_ids else None
                timeline.append(
                    TimelineEntry(
                        timestamp=stamp,
                        phase=(
                            TimelinePhase.onset
                            if item is primary
                            else TimelinePhase.detection
                        ),
                        description=(
                            f"{item.get('source') or 'evidence'} recorded: {item_quote}"
                        )[:200],
                        service=service,
                        asset=affected_asset,
                        evidence_ids=[item_eid] if item_eid else [],
                        evidence_quote=item_quote,
                    )
                )
            timeline.sort(key=lambda entry: entry.timestamp)
            timeline = timeline[:6]
            if not timeline:
                timeline = [
                    TimelineEntry(
                        timestamp=onset,
                        phase=TimelinePhase.onset,
                        description=(
                            f"Pipeline run {status}: {quote}"
                        ),
                        service=service,
                        asset=affected_asset,
                        evidence_ids=evidence_ids[:1],
                        evidence_quote=quote,
                    )
                ]
            primary_eids = [
                eid
                for eid in [primary.get("evidence_id")]
                if eid and eid in self.evidence_store
            ] or evidence_ids[:1]
            root_cause = RootCause(
                summary=summary,
                component=pipeline_name,
                mechanism=mechanism,
                trigger="unknown",
                onset_at=onset,
                evidence_ids=primary_eids,
                evidence_quote=quote,
            )
            causal_chain = [
                CausalStep(
                    step=1,
                    claim=summary,
                    component=pipeline_name,
                    mechanism=mechanism,
                    at=onset,
                    evidence_ids=primary_eids,
                    evidence_quote=quote,
                )
            ]
            if degraded:
                impact_text = (
                    f"Run succeeded with {anomaly_labels.get((primary.get('anomalies') or ['degraded'])[0], 'degraded execution')}: "
                    f"{quote}"
                )
                missing_description = (
                    "Underlying trigger for the repeated retries or abnormal duration "
                    f"was not established from the gathered evidence ({reason})."
                )
                how_to_get = (
                    "Inspect the run's retry records, log chain, and duration baseline, "
                    "then check configuration and recent commits for the affected stage."
                )
                importance = "medium"
                would_change_verdict = False
            else:
                impact_text = f"Pipeline run failed with status {status}: {quote}"
                missing_description = (
                    "Root cause of the failed run was not established from the "
                    f"gathered evidence ({reason})."
                )
                how_to_get = (
                    "Inspect run_history and error logs for the failing stage, then "
                    "check configuration and recent commits for that component and "
                    "cite the exact exception or changed value."
                )
                importance = "high"
                would_change_verdict = True
            affected_assets = [
                AffectedAsset(
                    asset=affected_asset,
                    service=service,
                    impact=impact_text[:240],
                    first_seen=onset,
                    evidence_ids=primary_eids,
                    evidence_quote=quote,
                )
            ]
            missing = [
                MissingEvidence(
                    description=missing_description,
                    importance=importance,
                    would_change_verdict=would_change_verdict,
                    attempted_sources=attempted_sources,
                    related_hypothesis_ids=related_hypotheses,
                    how_to_get=how_to_get,
                )
            ]
            confidence = Confidence(
                level=ConfidenceLevel.low,
                score=0.25,
                reasons=[
                    (
                        "Incident presence is confirmed by run-history evidence "
                        f"{', '.join(primary_eids)} (quote: {quote!r}) in the "
                        f"{failure_domain.value} domain; root-cause certainty remains "
                        f"unknown ({reason})."
                    )
                ],
            )
            fallback_verdict = Verdict.confirmed
            hypotheses = list(self.hypotheses or [])
            if hypotheses and self.stopped_reason != "evaluate_model_failed":
                winners = [
                    item
                    for item in hypotheses
                    if item.status
                    in (HypothesisStatus.supported, HypothesisStatus.selected)
                ]
                rivals = [
                    item
                    for item in hypotheses
                    if not winners or item.id != winners[0].id
                ]
                rivals_refuted = (
                    len(winners) == 1
                    and bool(rivals)
                    and all(
                        item.status
                        in (HypothesisStatus.refuted, HypothesisStatus.rejected)
                        for item in rivals
                    )
                )
                if not rivals_refuted:
                    fallback_verdict = Verdict.probable
            return DiagnoseOutput(
                verdict=fallback_verdict,
                failure_domain=failure_domain,
                severity=severity,
                root_cause=root_cause,
                causal_chain=causal_chain,
                timeline=timeline,
                affected_assets=affected_assets,
                confidence=confidence,
                rejected_hypotheses=rejected,
                missing_evidence=missing,
                incident_status=IncidentStatus.real_incident,
                root_cause_certainty=RootCauseCertainty.unknown,
                decision_summary=(
                    f"Real incident confirmed: {summary} Root cause is not yet "
                    "established from the gathered evidence."
                ),
            )
        false_alarm_assessment = false_alarm_assessment or self._fallback_false_alarm_assessment()
        if false_alarm_assessment.get("allowed"):
            evidence_ids = []
            for key in (
                "volume_evidence_id",
                "run_history_evidence_id",
                "quality_checks_evidence_id",
                "failed_checks_evidence_id",
            ):
                value = false_alarm_assessment.get(key)
                if value and value in self.evidence_store and value not in evidence_ids:
                    evidence_ids.append(value)
            for value in false_alarm_assessment.get("explanation_evidence_ids") or []:
                if value and value in self.evidence_store and value not in evidence_ids:
                    evidence_ids.append(value)
            if not evidence_ids:
                evidence_ids = list(self.evidence_order[:5])
            quote = ""
            for evidence_id in evidence_ids:
                evidence = self.evidence_store.get(evidence_id) or {}
                content = evidence.get("masked_content", evidence.get("content"))
                text = json.dumps(content, default=str, sort_keys=True)
                for target in false_alarm_assessment.get("targets") or []:
                    day = str(target.get("date") or "")
                    if day and day in text:
                        quote = day
                        break
                if quote:
                    break
            if not quote:
                quote = "reconciles=true"
            component = (
                (self.incident.assets[0] if self.incident and self.incident.assets else "")
                or self.profile.table("mart_data")
                or "unknown"
            )
            onset = (
                self.incident.window_start
                or parse_timestamp(self._symptom_time_hint())
                or now
            )
            root_cause = RootCause(
                summary=(
                    "Observed volume change reconciles across source, staging, and "
                    "mart layers; latest runs and quality checks are healthy and "
                    "cited evidence explains the expected change."
                ),
                component=component,
                mechanism="expected volume change explained by cited evidence",
                trigger="expected volume change",
                onset_at=onset,
                evidence_ids=evidence_ids[:5],
                evidence_quote=quote,
            )
            timeline = []
            raw_timeline = self._timeline()
            for item in raw_timeline[:5]:
                stamp = parse_timestamp(item.get("timestamp"))
                if stamp is None:
                    continue
                eids = [
                    eid
                    for eid in (item.get("evidence_ids") or [])
                    if eid in self.evidence_store
                ]
                timeline.append(
                    TimelineEntry(
                        timestamp=stamp,
                        phase=TimelinePhase.detection,
                        description=str(item.get("description") or "event")[:200],
                        evidence_ids=eids,
                    )
                )
            timeline.sort(key=lambda entry: entry.timestamp)
            return DiagnoseOutput(
                verdict=Verdict.false_alarm,
                failure_domain=FailureDomain.unknown,
                severity=Severity.info,
                root_cause=root_cause,
                causal_chain=[],
                timeline=timeline,
                affected_assets=[],
                confidence=Confidence(
                    level=ConfidenceLevel.medium,
                    score=0.65,
                    reasons=[
                        "False-alarm conditions are satisfied by reconciled layer counts, "
                        "healthy runs and checks, and cited expected-change evidence "
                        f"({', '.join(evidence_ids[:4])})."
                    ],
                ),
                rejected_hypotheses=rejected,
                missing_evidence=[],
                incident_status=IncidentStatus.false_alarm,
                root_cause_certainty=RootCauseCertainty.confirmed,
                decision_summary=(
                    "False alarm: the flagged volume change reconciles across layers "
                    "and is explained by cited evidence."
                ),
            )
        return None

    def _fail_safe_diagnosis(
        self,
        reason,
        failed_state=None,
        error=None,
        stop_reason=None,
        force_inconclusive=False,
    ):
        now = self._now()
        timeline = self._timeline()
        onset = timeline[0]["timestamp"] if timeline else now
        evidence_ids = list(self.evidence_order)
        details = self._failed_run_details()
        false_alarm_assessment = self._fallback_false_alarm_assessment()
        self.false_alarm_assessment = false_alarm_assessment
        error_details = self._validation_error_details(error)
        if error_details:
            self.validation_errors = (self.validation_errors + error_details)[-10:]
        if error_details and error_details[-1] not in str(reason):
            reason = f"{reason}: {error_details[-1]}"
        deterministic_output = None
        if self.model_successes > 0 and not force_inconclusive:
            try:
                deterministic_output = self._evidence_based_output(
                    details=details,
                    reason=reason,
                    false_alarm_assessment=false_alarm_assessment,
                )
            except Exception:
                deterministic_output = None
        if deterministic_output is not None:
            self._fallback_used = True
            self._fallback_reason = reason
            actual_stop_reason = stop_reason or "fail_safe"
            generator = (
                self.last_actual_model
                if self.last_actual_model
                else (self.settings.model if self.model_call_index else "none")
            )
            try:
                diagnosis = self._build_diagnosis(
                    deterministic_output,
                    self.last_actual_model or self.settings.model,
                    0.0,
                    self.model_call_index,
                    llm_used=bool(self.model_call_index),
                    stop_reason=actual_stop_reason,
                    generator=generator,
                )
            except (ValueError, ValidationError):
                diagnosis = None
            if diagnosis is None:
                deterministic_output = None
            else:
                self.incident_status = deterministic_output.incident_status
                self.root_cause_certainty = deterministic_output.root_cause_certainty
                error_payload = None
                if error is not None:
                    error_payload = {
                        "type": type(error).__name__,
                        "message": redact_text(str(error))[:500],
                    }
                self._emit(
                    "DIAGNOSE",
                    state="DIAGNOSE",
                    status="fallback",
                    decision_summary=(
                        f"Evidence-based fallback diagnosis emitted: {deterministic_output.decision_summary}"
                    ),
                    evidence_ids=evidence_ids,
                    tokens=TokenUsage(),
                    latency_ms=0.0,
                    model=None,
                    attributes={
                        "failed_state": failed_state,
                        "verdict": deterministic_output.verdict.value,
                        "incident_status": deterministic_output.incident_status.value
                        if deterministic_output.incident_status
                        else None,
                        "root_cause_certainty": deterministic_output.root_cause_certainty.value
                        if deterministic_output.root_cause_certainty
                        else None,
                        "severity_tier": diagnosis.severity_tier,
                        "stop_reason": actual_stop_reason,
                        "evidence_based": True,
                    },
                    error=error_payload,
                )
                diagnosis = self._finalize_with_recommendation(diagnosis, evidence_ids)
                return AgentRunResult(
                    trace_id=self.trace.trace_id,
                    incident_id=self.incident.incident_id,
                    diagnosis=diagnosis,
                    hypotheses=self.hypotheses,
                    evidence_ids=evidence_ids,
                    trace_events=list(self.trace.events),
                    trace_path=str(self.trace.path) if self.trace.path else None,
                    model_responses_path=str(self.record_responses_path)
                    if self.record_responses_path
                    else None,
                    tool_calls=self.tool_calls,
                    tokens_used=self.tokens_used,
                    tokens_by_step=self._tokens_by_step(),
                    stopped_reason=actual_stop_reason,
                    replay=self.replay,
                )
        root_cause = RootCause(
            summary=f"Unable to produce a validated diagnosis: {reason}",
            component="unknown",
            mechanism="insufficient validated model output or evidence",
            trigger="unknown",
            onset_at=onset,
            evidence_ids=evidence_ids[:5],
        )
        confidence = Confidence(
            level=ConfidenceLevel.low,
            score=0.0,
            reasons=[f"Fail-safe diagnosis: {reason}"],
        )
        missing = [
            MissingEvidence(
                description=f"Diagnosis could not be validated: {reason}",
                importance="high",
                would_change_verdict=True,
                attempted_sources=sorted(
                    {item.get("tool") for item in self.tool_call_history if item.get("tool")}
                ),
                related_hypothesis_ids=[item.id for item in self.hypotheses],
                how_to_get=(
                    "Fix the failing model or tool output, then run a direct confirming "
                    "query and cite an exact quote or value."
                ),
            )
        ]
        rejected = []
        for hypothesis in self.hypotheses:
            if hypothesis.status in (HypothesisStatus.refuted, HypothesisStatus.rejected):
                rejected.append(
                    RejectedHypothesis(
                        hypothesis_id=hypothesis.id,
                        statement=hypothesis.statement,
                        failure_domain=hypothesis.failure_domain,
                        component=hypothesis.component,
                        reason_rejected=hypothesis.rejection_reason or "refuted by evaluation",
                        contradicting_evidence_ids=list(hypothesis.contradicting_evidence_ids),
                        score_at_rejection=hypothesis.score,
                    )
                )
        severity_decision = compute_severity(
            business_impact="",
            sla_breach=False,
            downstream_spread=0,
            fallback=self.incident.severity or Severity.info,
            affected_assets=[],
        )
        impact = ImpactAssessment(
            first_affected_component="unknown",
            business_impact="",
            business_impact_level=severity_decision["business_impact_level"],
            sla_breach=False,
            downstream_spread=0,
            affected_asset_count=severity_decision["affected_assets"],
            data_loss_risk=severity_decision["data_loss_risk"],
            ongoing=severity_decision["ongoing"],
            severity=severity_decision["severity"],
            severity_tier=severity_decision["severity_tier"],
            severity_policy_version=severity_decision["policy_version"],
            severity_score=severity_decision["score"],
            severity_reasons=severity_decision["reasons"],
        )
        fail_safe_status = (
            IncidentStatus.real_incident
            if details and self.model_successes > 0
            else IncidentStatus.unsure
        )
        self.incident_status = fail_safe_status
        self.root_cause_certainty = RootCauseCertainty.unknown
        diagnosis = Diagnosis(
            incident_id=self.incident.incident_id,
            trace_id=self.trace.trace_id,
            generated_at=now,
            window=DiagnosisWindow(
                start=self.incident.window_start, end=self.incident.window_end
            ),
            verdict=Verdict.inconclusive,
            failure_domain=FailureDomain.unknown,
            severity=impact.severity,
            severity_tier=impact.severity_tier,
            incident_status=fail_safe_status,
            root_cause_certainty=RootCauseCertainty.unknown,
            root_cause=root_cause,
            causal_chain=[],
            timeline=timeline,
            affected_assets=[],
            confidence=confidence,
            rejected_hypotheses=rejected,
            missing_evidence=missing,
            impact=impact,
            evidence=[self.evidence_store[item] for item in evidence_ids],
            metadata=DiagnosisMetadata(
                generator=(
                    self.last_actual_model
                    if self.last_actual_model
                    else (self.settings.model if self.model_call_index else "none")
                ),
                llm_used=bool(self.model_call_index),
                signal_count=len(evidence_ids),
                duration_ms=round((now - self.started_at).total_seconds() * 1000.0, 3)
                if self.started_at
                else 0.0,
                stop_reason=stop_reason or "fail_safe",
                tool_calls=self.tool_calls,
                tokens_used=self.tokens_used,
                model=self.last_actual_model or self.settings.model,
                prompt_version=self.settings.prompt_version,
                seed=self.settings.seed,
                replay=self.replay,
                hypotheses_count=len(self.hypotheses),
                tokens_by_step=self._tokens_by_step(),
                source_data_range=self.source_data_range,
                rounds=self.rounds,
                git_repo=(self.git_repo_check or {}).get("repo"),
                git_repo_verified=(self.git_repo_check or {}).get("verified"),
                setting_history=list(self.setting_history or []),
                signal_groups=self._signal_groups_digest(),
                rejected_write_attempts=list(self.rejected_write_attempts),
                flagged_evidence_ids=sorted(self.flagged_evidence_ids),
                false_alarm_assessment=dict(self.false_alarm_assessment or {}),
                incident_status=fail_safe_status,
                root_cause_certainty=RootCauseCertainty.unknown,
                error=self._primary_llm_error()
                or {"type": "FailSafe", "message": redact_text(str(reason))[:500]},
                validation_errors=list(self.validation_errors),
                fallback=True,
                fallback_reason=str(reason),
                llm_successes=int(self.model_successes),
                run_analysis=dict(self.run_analysis or {}),
                upstream_inspection=dict(self.upstream_inspection or {}),
            ),
        )
        validate_diagnosis(diagnosis, evidence_ids)
        error_payload = None
        if error is not None:
            error_payload = {"type": type(error).__name__, "message": redact_text(str(error))[:500]}
        self._emit(
            "DIAGNOSE",
            state="DIAGNOSE",
            status="fallback",
            decision_summary=f"Fail-safe diagnosis emitted: {reason}",
            evidence_ids=evidence_ids,
            tokens=TokenUsage(),
            latency_ms=0.0,
            model=None,
            attributes={
                "failed_state": failed_state,
                "verdict": Verdict.inconclusive.value,
                "severity_tier": diagnosis.severity_tier,
                "stop_reason": stop_reason or "fail_safe",
            },
            error=error_payload,
        )
        diagnosis = self._finalize_with_recommendation(diagnosis, evidence_ids)
        return AgentRunResult(
            trace_id=self.trace.trace_id,
            incident_id=self.incident.incident_id,
            diagnosis=diagnosis,
            hypotheses=self.hypotheses,
            evidence_ids=evidence_ids,
            trace_events=list(self.trace.events),
            trace_path=str(self.trace.path) if self.trace.path else None,
            model_responses_path=str(self.record_responses_path)
            if self.record_responses_path
            else None,
            tool_calls=self.tool_calls,
            tokens_used=self.tokens_used,
            tokens_by_step=self._tokens_by_step(),
            stopped_reason=stop_reason or "fail_safe",
            replay=self.replay,
        )

    def _evidence_source(self, evidence_id):
        evidence = self.evidence_store.get(evidence_id)
        if not isinstance(evidence, dict):
            return ""
        return str(evidence.get("source") or "").strip().lower()

    def _sources_for_ids(self, evidence_ids):
        return [self._evidence_source(item) for item in (evidence_ids or [])]

    def _validate_evaluate(self, value):
        known = set(self.evidence_store.keys())
        hypothesis_ids = {item.id for item in self.hypotheses}
        seen = set()
        for evaluation in value.evaluations:
            if evaluation.hypothesis_id not in hypothesis_ids:
                raise ValueError(f"unknown hypothesis id: {evaluation.hypothesis_id}")
            seen.add(evaluation.hypothesis_id)
            for ref in evaluation.supporting_evidence_ids + evaluation.contradicting_evidence_ids:
                if ref not in known:
                    raise ValueError(f"unknown evidence id: {ref}")
            if evaluation.status in (HypothesisStatus.refuted, HypothesisStatus.rejected):
                if not evaluation.contradicting_evidence_ids:
                    raise ValueError(
                        "refuted or rejected hypothesis requires contradicting evidence ids from a direct test"
                    )
        missing = hypothesis_ids - seen
        if missing:
            raise ValueError(f"missing evaluations for hypotheses: {sorted(missing)}")
        if value.selected_hypothesis_id and value.selected_hypothesis_id not in hypothesis_ids:
            raise ValueError(f"unknown selected hypothesis id: {value.selected_hypothesis_id}")

    def _validate_plan(self, value):
        tool_call = value.tool_call
        if tool_call.tool not in self.connector_registry:
            raise ValueError(f"unknown tool: {tool_call.tool}")
        self._validate_tool_arguments(tool_call.tool, tool_call.arguments)
        hypothesis_ids = {item.id for item in self.hypotheses}
        tool_call.discriminates = {
            key: value
            for key, value in tool_call.discriminates.items()
            if key in hypothesis_ids
        }
        tool_call.targets = [key for key in tool_call.targets if key in hypothesis_ids]

    def _failed_check_records(self):
        failed_id = self.bootstrap_evidence_ids.get("failed_checks")
        if failed_id:
            records = extract_failed_checks(self._evidence_content(failed_id))
            if records:
                return records
        for evidence in self.evidence_store.values():
            records = extract_failed_checks(
                evidence.get("masked_content", evidence.get("content"))
            )
            if records:
                return records
        return []

    def _validate_diagnose_output(self, value):
        known = set(self.evidence_store.keys())
        refs = []
        refs.extend(value.root_cause.evidence_ids)
        for step in value.causal_chain:
            refs.extend(step.evidence_ids)
        for entry in value.timeline:
            refs.extend(entry.evidence_ids)
        for asset in value.affected_assets:
            refs.extend(asset.evidence_ids)
        for rejected in value.rejected_hypotheses:
            refs.extend(rejected.contradicting_evidence_ids)
        for ref in refs:
            if ref not in known:
                raise ValueError(f"unknown evidence reference: {ref}")
        if value.causal_chain:
            steps = [step.step for step in value.causal_chain]
            if steps != list(range(1, len(steps) + 1)):
                raise ValueError("causal_chain steps must be contiguous from 1")
            for step in value.causal_chain:
                if not step.evidence_ids:
                    raise ValueError(f"causal step {step.step} has no evidence ids")
            times = [step.at for step in value.causal_chain if step.at is not None]
            if any(times[i] > times[i + 1] for i in range(len(times) - 1)):
                raise ValueError("causal_chain times must be non-decreasing")
        timestamps = [entry.timestamp for entry in value.timeline]
        if any(timestamps[i] > timestamps[i + 1] for i in range(len(timestamps) - 1)):
            raise ValueError("timeline must be sorted ascending")
        if value.verdict in (Verdict.confirmed, Verdict.probable):
            if not value.root_cause.evidence_ids:
                raise ValueError("confirmed/probable requires root_cause evidence ids")
            if not value.affected_assets:
                raise ValueError("confirmed/probable requires affected assets")
        if value.verdict == Verdict.false_alarm:
            if not value.root_cause.evidence_ids:
                raise ValueError("false_alarm requires root_cause evidence ids")
        if value.verdict == Verdict.inconclusive:
            if not value.missing_evidence:
                raise ValueError("inconclusive requires missing_evidence")
            if value.confidence.level not in (ConfidenceLevel.low, ConfidenceLevel.medium):
                raise ValueError("inconclusive requires low or medium confidence")
        if not value.confidence.reasons:
            raise ValueError("confidence reasons must not be empty")
        root_text = " ".join(
            str(part or "").lower()
            for part in (
                value.root_cause.summary,
                value.root_cause.mechanism,
                value.root_cause.trigger,
            )
        )
        if any(term in root_text for term in ("commit", "deploy", "deployment", "release", "version")):
            root_sources = self._sources_for_ids(value.root_cause.evidence_ids)
            if root_sources and all(source == "git_history" for source in root_sources):
                raise ValueError(
                    "commit attribution requires direct evidence beyond commit timing"
                )
        verify_root_cause_numbers(
            value.root_cause,
            self.evidence_store,
            value.root_cause.evidence_ids,
            failed_checks=self._failed_check_records(),
            settings=(self.rule_trace or {}).get("settings") or [],
        )

    def _prepare_diagnose_output(self, output):
        try:
            augmented = self._augment_root_cause_with_role(output.root_cause)
        except Exception:
            augmented = output.root_cause
        if augmented is not output.root_cause and augmented != output.root_cause:
            return output.model_copy(update={"root_cause": augmented})
        return output

    def _merge_missing_evidence(self, existing, skeptic_output, decision, attempted_sources):
        merged = []
        seen = set()

        def add(item):
            description = str(getattr(item, "description", "") or "").strip()
            key = description.lower()
            if key and key in seen:
                return
            if key:
                seen.add(key)
            how_to_get = str(getattr(item, "how_to_get", "") or "").strip()
            sources = list(getattr(item, "attempted_sources", []) or [])
            if not how_to_get:
                source_text = ", ".join(sources or attempted_sources) or "a direct source query"
                how_to_get = (
                    f"Collect evidence from {source_text} and cite an exact quote or value."
                )
            if not sources:
                sources = list(attempted_sources)
            merged.append(
                item.model_copy(
                    update={"how_to_get": how_to_get, "attempted_sources": sources}
                )
            )

        for item in existing or []:
            add(item)
        if skeptic_output is not None:
            for item in getattr(skeptic_output, "missing_evidence", []) or []:
                add(item)
        if decision and decision.get("inconclusive"):
            for gap in decision.get("missing_reasons") or []:
                add(
                    MissingEvidence(
                        description=gap["description"],
                        importance=gap.get("importance", "high"),
                        would_change_verdict=gap.get("would_change_verdict", True),
                        attempted_sources=list(gap.get("attempted_sources") or []),
                        related_hypothesis_ids=[],
                        how_to_get=gap.get("how_to_get") or "",
                    )
                )
            if not merged:
                add(
                    MissingEvidence(
                        description="No verified evidence chain supports the diagnosis.",
                        importance="high",
                        would_change_verdict=True,
                        attempted_sources=list(attempted_sources),
                        related_hypothesis_ids=[],
                        how_to_get="Run a direct confirming query and cite an exact quote or value.",
                    )
                )
        return merged

    def _confirmation_basis(self, output, report=None):
        reasons = []
        mechanism = str(output.root_cause.mechanism or "").strip().lower()
        direct = bool(
            output.root_cause.evidence_ids
            and str(output.root_cause.evidence_quote or "").strip()
            and mechanism
            and mechanism not in {"unknown", "none", "undetermined", "unclear", "n/a"}
            and not (report is not None and report.root_unsupported)
        )
        if direct:
            sources = [
                self._evidence_source(item)
                for item in output.root_cause.evidence_ids
                if item in self.evidence_store
            ]
            if sources and all(source == "git_history" for source in sources):
                direct = False
        if not direct:
            reasons.append("direct verified mechanism evidence is missing")
        hypotheses = list(self.hypotheses or [])
        if not hypotheses:
            rivals_refuted = True
        elif self.stopped_reason == "evaluate_model_failed":
            rivals_refuted = True
        else:
            winners = [
                item
                for item in hypotheses
                if item.status
                in (HypothesisStatus.supported, HypothesisStatus.selected)
            ]
            rivals = [
                item
                for item in hypotheses
                if not winners or item.id != winners[0].id
            ]
            rivals_refuted = (
                len(winners) == 1
                and bool(rivals)
                and all(
                    item.status
                    in (HypothesisStatus.refuted, HypothesisStatus.rejected)
                    for item in rivals
                )
            )
        if not rivals_refuted:
            reasons.append("competing hypotheses were not all refuted")
        return direct and rivals_refuted, reasons

    def _confidence_decision(
        self,
        output,
        report,
        attempted_sources,
        honor_output_inconclusive=True,
    ):
        timing_ok, timing_note, _cause_time, _symptom_time = evaluate_timing(
            output, self.incident
        )
        cited_ids = collect_cited_evidence(output)
        source_types = []
        source_evidence_ids = []
        for evidence_id in cited_ids:
            evidence = self.evidence_store.get(evidence_id) or {}
            source = str(evidence.get("source") or "").strip().lower()
            if source:
                attempted_sources.add(source)
            if evidence_is_unavailable(evidence):
                continue
            if source and source not in source_types:
                source_types.append(source)
            if evidence_id not in source_evidence_ids:
                source_evidence_ids.append(evidence_id)
        direct_ids = collect_direct_evidence_ids(
            output, report, self.evidence_store, DIRECT_QUERY_SOURCES
        )
        refuted, total = hypothesis_rival_counts(
            self.hypotheses, output.rejected_hypotheses
        )
        contradiction_notes = list(report.contradiction_notes)
        open_contradictions = int(report.open_contradictions)
        for note in collect_hypothesis_contradictions(self.hypotheses):
            if note not in contradiction_notes:
                contradiction_notes.append(note)
                open_contradictions += 1
        rejected_evidence_ids = []
        for item in output.rejected_hypotheses:
            for evidence_id in item.contradicting_evidence_ids:
                if evidence_id not in rejected_evidence_ids:
                    rejected_evidence_ids.append(evidence_id)
        for hypothesis in self.hypotheses:
            if hypothesis.status in (
                HypothesisStatus.refuted,
                HypothesisStatus.rejected,
            ):
                for evidence_id in hypothesis.contradicting_evidence_ids:
                    if evidence_id not in rejected_evidence_ids:
                        rejected_evidence_ids.append(evidence_id)
        requested_inconclusive = bool(
            (honor_output_inconclusive and output.verdict == Verdict.inconclusive)
            or report.root_unsupported
            or report.unknown_evidence_ids
            or (not timing_ok and output.verdict != Verdict.no_incident)
        )
        if (
            output.verdict in (Verdict.confirmed, Verdict.probable)
            and not output.affected_assets
        ):
            requested_inconclusive = True
        features = ConfidenceFeatures(
            source_types=source_types,
            timing_fit=timing_ok,
            direct_confirming_query=bool(direct_ids),
            rivals_refuted=refuted,
            total_rivals=total,
            open_contradictions=open_contradictions,
            verified_claims=report.verified_claims,
            unverified_claims=report.unverified_claims,
            no_incident=(
                output.verdict in (Verdict.no_incident, Verdict.false_alarm)
            ),
            requested_inconclusive=requested_inconclusive,
            timing_note=timing_note,
            source_evidence_ids=source_evidence_ids,
            direct_evidence_ids=direct_ids,
            rejected_evidence_ids=rejected_evidence_ids[:5],
            contradiction_notes=contradiction_notes,
        )
        decision = compute_confidence(features)
        false_alarm_assessment = guard_false_alarm(
            self.volume_assessment,
            collect_cited_evidence(output),
            self.evidence_store,
            profile=self.profile,
        )
        self.false_alarm_assessment = false_alarm_assessment
        metric_benign_claim = (
            output.verdict in (Verdict.false_alarm, Verdict.no_incident)
            and bool(self.volume_assessment.get("applicable"))
        )
        force_false_alarm = False
        if metric_benign_claim and not false_alarm_assessment.get("allowed"):
            decision["inconclusive"] = True
            decision["level"] = "low"
            decision["score"] = min(0.3, decision["score"])
            decision["force_reasons"].append("false_alarm_guard_failed")
            blocked_reasons = false_alarm_assessment.get("reasons") or [
                "false alarm guard conditions were not satisfied"
            ]
            for reason in blocked_reasons:
                decision["missing_reasons"].append(
                    {
                        "description": f"False alarm not allowed: {reason}.",
                        "importance": "high",
                        "would_change_verdict": True,
                        "attempted_sources": sorted(attempted_sources),
                        "how_to_get": (
                            "Verify like-for-like source, staging, and mart counts, "
                            "healthy latest runs and quality checks, and cite config, "
                            "calendar, planned-event, or recent-commit evidence that "
                            "explains the expected volume change for the flagged date."
                        ),
                    }
                )
        elif output.verdict == Verdict.no_incident and metric_benign_claim:
            force_false_alarm = True
            decision["reasons"].append(
                "False alarm guard passed: layer counts reconcile, latest runs and "
                "quality checks are healthy, and cited evidence explains the expected "
                "volume change; verdict set to false_alarm."
            )
        elif output.verdict == Verdict.false_alarm:
            decision["reasons"].append(
                "False alarm guard passed: layer counts reconcile, latest runs and "
                "quality checks are healthy, and cited evidence explains the expected "
                "volume change."
            )
        if (
            output.verdict in (Verdict.confirmed, Verdict.probable)
            and not output.affected_assets
        ):
            decision["inconclusive"] = True
            decision["level"] = "low"
            decision["score"] = min(0.3, decision["score"])
            decision["force_reasons"].append("no_verified_affected_asset")
            decision["missing_reasons"].append(
                {
                    "description": "No affected asset claim survived evidence verification.",
                    "importance": "high",
                    "would_change_verdict": True,
                    "attempted_sources": sorted(attempted_sources),
                    "how_to_get": "Query the affected reporting or warehouse asset and cite an exact value or quote.",
                }
            )
        if report.root_unsupported:
            decision["inconclusive"] = True
            decision["level"] = "low"
            decision["score"] = min(0.3, decision["score"])
            decision["force_reasons"].append("root_cause_unverified")
            decision["missing_reasons"].append(
                {
                    "description": "The root-cause claim lacks a quote or value that appears in its cited evidence.",
                    "importance": "high",
                    "would_change_verdict": True,
                    "attempted_sources": sorted(attempted_sources),
                    "how_to_get": "Collect direct evidence containing the root-cause value or quote, or re-run DIAGNOSE after resolving verification feedback.",
                }
            )
        return (
            decision,
            force_false_alarm,
            false_alarm_assessment,
            attempted_sources,
            open_contradictions,
        )

    def _finalize_verified_output(self, output, report, skeptic_output=None):
        failed_details = self._failed_run_details()
        if failed_details and output.verdict not in (
            Verdict.false_alarm,
            Verdict.no_incident,
        ):
            domain_unknown = output.failure_domain == FailureDomain.unknown
            echoes_error = self._root_cause_echoes_error(output, failed_details)
            if domain_unknown or echoes_error:
                reason = (
                    "Failed-run diagnosis had an unknown failure domain"
                    if domain_unknown and not echoes_error
                    else (
                        "Failed-run root cause only repeated the error line"
                        if echoes_error and not domain_unknown
                        else "Failed-run diagnosis had an unknown domain and repeated the error line"
                    )
                )
                fallback = self._evidence_based_output(
                    details=failed_details, reason=reason
                )
                if fallback is not None:
                    update = {}
                    if domain_unknown:
                        update["failure_domain"] = fallback.failure_domain
                    if echoes_error:
                        repaired_root = fallback.root_cause
                        original_mechanism = str(output.root_cause.mechanism or "").strip()
                        if original_mechanism.lower() in {
                            "",
                            "unknown",
                            "none",
                            "undetermined",
                            "unclear",
                            "n/a",
                        }:
                            repaired_root = repaired_root.model_copy(
                                update={"mechanism": original_mechanism or "unknown"}
                            )
                        update["root_cause"] = repaired_root
                        if not output.causal_chain:
                            update["causal_chain"] = fallback.causal_chain
                        if not output.timeline:
                            update["timeline"] = fallback.timeline
                        if not output.affected_assets:
                            update["affected_assets"] = fallback.affected_assets
                        if not output.missing_evidence:
                            update["missing_evidence"] = fallback.missing_evidence
                    if update:
                        output = output.model_copy(update=update)
                        report = verify_diagnosis_output(
                            output, self.evidence_store, incident=self.incident
                        )
                        self._fallback_used = True
                        self._fallback_reason = reason
        attempted_sources = {
            str(item.get("tool"))
            for item in self.tool_call_history
            if item.get("tool")
        }
        (
            decision,
            force_false_alarm,
            false_alarm_assessment,
            attempted_sources,
            open_contradictions,
        ) = self._confidence_decision(
            output, report, attempted_sources, honor_output_inconclusive=True
        )
        degraded_run = any(
            item.get("kind") == "degraded_run" for item in failed_details
        )
        real_incident_evidence = bool(failed_details)
        root_certainty = RootCauseCertainty.unknown
        merge_decision = {
            **decision,
            "inconclusive": decision.get("inconclusive"),
            "missing_reasons": list(decision.get("missing_reasons") or []),
        }
        if real_incident_evidence:
            preserve_benign = (not degraded_run) and (
                bool(
                    output.verdict == Verdict.false_alarm
                    and (
                        not self.volume_assessment.get("applicable")
                        or false_alarm_assessment.get("allowed")
                    )
                )
                or bool(
                    output.verdict == Verdict.no_incident and force_false_alarm
                )
            )
            if preserve_benign:
                final_verdict = (
                    Verdict.false_alarm
                    if output.verdict == Verdict.no_incident
                    else output.verdict
                )
                decision["inconclusive"] = False
                incident_status = IncidentStatus.false_alarm
                root_certainty = RootCauseCertainty.confirmed
                decision["reasons"].append(
                    "Verified benign model diagnosis preserved; failed-run evidence "
                    "does not replace a valid false-alarm conclusion."
                )
            else:
                repaired = False
                if not output.root_cause.evidence_ids or not output.affected_assets:
                    try:
                        fallback = self._evidence_based_output(
                            details=failed_details,
                            reason=(
                                "Failed-run evidence confirms incident presence; "
                                "supporting diagnosis fields were incomplete"
                            ),
                        )
                    except Exception:
                        fallback = None
                    if fallback is not None:
                        self._fallback_used = True
                        self._fallback_reason = (
                            "Failed-run evidence filled incomplete diagnosis fields"
                        )
                        update = {}
                        if not output.root_cause.evidence_ids:
                            update["root_cause"] = fallback.root_cause
                        if not output.affected_assets:
                            update["affected_assets"] = fallback.affected_assets
                        if not output.causal_chain:
                            update["causal_chain"] = fallback.causal_chain
                        if not output.timeline:
                            update["timeline"] = fallback.timeline
                        if not output.missing_evidence:
                            update["missing_evidence"] = fallback.missing_evidence
                        if update:
                            output = output.model_copy(update=update)
                            report = verify_diagnosis_output(
                                output, self.evidence_store, incident=self.incident
                            )
                            repaired = True
                if repaired:
                    (
                        decision,
                        force_false_alarm,
                        false_alarm_assessment,
                        attempted_sources,
                        open_contradictions,
                    ) = self._confidence_decision(
                        output,
                        report,
                        attempted_sources,
                        honor_output_inconclusive=(
                            output.verdict == Verdict.inconclusive
                        ),
                    )
                    merge_decision = {
                        **decision,
                        "inconclusive": decision.get("inconclusive"),
                        "missing_reasons": list(decision.get("missing_reasons") or []),
                    }
                root_uncertain = bool(
                    decision["inconclusive"]
                    or output.verdict == Verdict.inconclusive
                    or decision["level"] == "low"
                    or output.failure_domain == FailureDomain.unknown
                    or not output.root_cause.evidence_ids
                    or not output.affected_assets
                )
                decision["inconclusive"] = False
                if output.verdict in (Verdict.confirmed, Verdict.probable):
                    final_verdict = output.verdict
                elif output.root_cause.evidence_ids and output.affected_assets:
                    final_verdict = Verdict.confirmed
                else:
                    final_verdict = Verdict.inconclusive
                    decision["inconclusive"] = True
                    decision["missing_reasons"].append(
                        {
                            "description": (
                                "Failed-run evidence confirms incident presence, but "
                                "supporting root-cause and affected-asset evidence is incomplete."
                            ),
                            "importance": "high",
                            "would_change_verdict": False,
                            "attempted_sources": sorted(attempted_sources),
                            "how_to_get": (
                                "Collect direct evidence for the failing run and the "
                                "affected asset."
                            ),
                        }
                    )
                if final_verdict == Verdict.confirmed:
                    allowed_confirmed, blocked_reasons = self._confirmation_basis(
                        output, report
                    )
                    if not allowed_confirmed:
                        final_verdict = Verdict.probable
                        decision["reasons"].append(
                            "Confirmed verdict downgraded to probable: "
                            + "; ".join(blocked_reasons)
                        )
                incident_status = IncidentStatus.real_incident
                if root_uncertain:
                    root_certainty = RootCauseCertainty.unknown
                    decision["reasons"].append(
                        "Failed-run evidence confirms a real incident independently of "
                        "root-cause certainty; root-cause certainty is tracked separately "
                        "from incident presence."
                    )
                else:
                    root_certainty = (
                        RootCauseCertainty.confirmed
                        if final_verdict == Verdict.confirmed
                        else RootCauseCertainty.probable
                    )
        elif decision["inconclusive"] or output.verdict == Verdict.inconclusive:
            final_verdict = Verdict.inconclusive
            report.open_contradictions = max(
                report.open_contradictions, open_contradictions
            )
            incident_status = IncidentStatus.unsure
        else:
            final_verdict = (
                Verdict.false_alarm if force_false_alarm else output.verdict
            )
            if final_verdict in (Verdict.false_alarm, Verdict.no_incident):
                incident_status = IncidentStatus.false_alarm
                root_certainty = RootCauseCertainty.confirmed
            else:
                if final_verdict == Verdict.confirmed:
                    allowed_confirmed, blocked_reasons = self._confirmation_basis(
                        output, report
                    )
                    if not allowed_confirmed:
                        final_verdict = Verdict.probable
                        decision["reasons"].append(
                            "Confirmed verdict downgraded to probable: "
                            + "; ".join(blocked_reasons)
                        )
                incident_status = IncidentStatus.real_incident
                root_certainty = (
                    RootCauseCertainty.unknown
                    if output.failure_domain == FailureDomain.unknown
                    else (
                        RootCauseCertainty.confirmed
                        if final_verdict == Verdict.confirmed
                        else RootCauseCertainty.probable
                    )
                )
        if final_verdict != Verdict.inconclusive:
            decision["force_reasons"] = [
                reason
                for reason in decision.get("force_reasons") or []
                if reason != "requested_inconclusive"
            ]
            decision["inconclusive"] = False
            decision["reasons"] = [
                reason
                for reason in decision.get("reasons") or []
                if not str(reason).startswith("Inconclusive rule triggered:")
            ]
        missing = self._merge_missing_evidence(
            output.missing_evidence,
            skeptic_output,
            merge_decision,
            sorted(attempted_sources),
        )
        confidence = Confidence(
            level=ConfidenceLevel(decision["level"]),
            score=float(decision["score"]),
            reasons=list(decision["reasons"]),
        )
        self.incident_status = incident_status
        self.root_cause_certainty = root_certainty
        decision["incident_status"] = incident_status.value
        decision["root_cause_certainty"] = root_certainty.value
        updated = output.model_copy(
            update={
                "verdict": final_verdict,
                "confidence": confidence,
                "missing_evidence": missing,
                "incident_status": incident_status,
                "root_cause_certainty": root_certainty,
            }
        )
        return updated, decision

    def _skeptic_check_config(self, challenge):
        missing = str(getattr(challenge, "missing_check", "") or "").strip()
        if not missing:
            return None
        tool = str(getattr(challenge, "check_tool", "") or "").strip()
        arguments = getattr(challenge, "check_arguments", {}) or {}
        if not isinstance(arguments, dict):
            arguments = {}
        if tool and tool in self.connector_registry:
            arguments = dict(arguments)
            if not arguments:
                if tool == "sql_select":
                    arguments = {"sql": missing}
                elif tool == "config":
                    arguments = {"name": self.profile.config_primary}
                elif tool in {"permissions", "logs"}:
                    arguments = {"limit": 50}
            return tool, arguments
        lower = missing.lower()
        run_id = self._extract_run_id()
        if (
            lower.startswith(("select ", "with "))
            or "sql_select" in lower
            or lower.startswith(("query ", "count "))
        ):
            if "sql_select" in self.connector_registry:
                return "sql_select", {"sql": missing}
        if any(
            token in lower
            for token in ("permission", "privilege", "grant", "role", "policy")
        ) and "permissions" in self.connector_registry:
            return "permissions", {"limit": 50}
        if any(token in lower for token in ("config", ".yaml", ".yml", "pipeline")) and "config" in self.connector_registry:
            name = (
                "docker-compose.yml"
                if "docker-compose" in lower
                else self.profile.config_primary
            )
            return "config", {"name": name}
        if "log" in lower and "logs" in self.connector_registry:
            arguments = {"level": "ERROR", "limit": 20}
            if run_id:
                arguments["run_id"] = run_id
            return "logs", arguments
        if any(
            token in lower
            for token in ("run history", "run_history", "pipeline_runs", "run record")
        ) and "run_history" in self.connector_registry:
            arguments = {"limit": 10}
            if run_id:
                arguments["run_id"] = run_id
            return "run_history", arguments
        return None

    def _run_skeptic_check(self, challenge):
        config = self._skeptic_check_config(challenge)
        if not config:
            return {"status": "no_check", "ran": False}
        tool, arguments = config
        try:
            evidence, latency_ms = self._call_tool(tool, arguments)
        except ToolCallLimitExceeded:
            return {
                "status": "tool_limit",
                "ran": False,
                "tool": tool,
                "arguments": arguments,
            }
        except Exception as exc:
            self._emit(
                "GATHER",
                state="GATHER",
                status="error",
                decision_summary="Skeptic requested check failed",
                tool_call={
                    "tool": tool,
                    "arguments": arguments,
                    "status": "error",
                },
                tokens=TokenUsage(),
                latency_ms=0.0,
                model=None,
                error={"type": type(exc).__name__, "message": redact_text(str(exc))[:300]},
                attributes={
                    "skeptic_check": True,
                    "missing_check": getattr(challenge, "missing_check", ""),
                },
            )
            return {
                "status": "error",
                "ran": True,
                "tool": tool,
                "arguments": arguments,
                "error": type(exc).__name__,
            }
        self._emit(
            "GATHER",
            state="GATHER",
            status="ok",
            decision_summary=f"Skeptic requested check: {tool}",
            tool_call={
                "tool": tool,
                "arguments": arguments,
                "status": "ok",
                "evidence_id": evidence.get("id"),
                "latency_ms": latency_ms,
            },
            evidence_id=evidence.get("id"),
            evidence_ids=[evidence.get("id")],
            evidence=evidence,
            tokens=TokenUsage(),
            latency_ms=latency_ms,
            model=None,
            attributes={
                "skeptic_check": True,
                "missing_check": getattr(challenge, "missing_check", ""),
            },
        )
        content = self._evidence_content(evidence.get("id"))
        available = True
        has_rows = False
        if isinstance(content, dict):
            available = content.get("available", True) is not False
            records = content.get("records")
            rows = content.get("rows")
            if isinstance(records, list):
                has_rows = bool(records)
            elif isinstance(rows, list):
                has_rows = bool(rows)
            else:
                has_rows = bool(content) and available
        elif content is not None:
            has_rows = bool(content)
        return {
            "status": "resolved" if available and has_rows else "unresolved",
            "ran": True,
            "tool": tool,
            "arguments": arguments,
            "evidence_id": evidence.get("id"),
        }

    def _sanitize_root_trigger(self, output):
        trigger = str(output.root_cause.trigger or "").strip()
        if trigger.lower() in {"", "unknown"}:
            return output, False
        root = output.root_cause.model_copy(update={"trigger": "unknown"})
        return output.model_copy(update={"root_cause": root}), True

    def _apply_skeptic_review(self, output, report, skeptic):
        if skeptic is None:
            return (
                output,
                report,
                {"root_contradictions": 0, "ignored_objections": 0, "checks": []},
            )
        removals = {
            "causal_step": set(),
            "timeline_entry": set(),
            "affected_asset": set(),
            "rejected_hypothesis": set(),
        }
        list_attrs = {
            "causal_step": "causal_chain",
            "timeline_entry": "timeline",
            "affected_asset": "affected_assets",
            "rejected_hypothesis": "rejected_hypotheses",
        }
        root_contradictions = 0
        ignored = 0
        notes = list(report.contradiction_notes)
        pruned = list(report.pruned)
        checks = []
        check_cache = {}
        sanitized_root = False
        challenges = [
            ("contradiction", item)
            for item in (getattr(skeptic, "contradictions", None) or [])
        ] + [
            ("unsupported", item)
            for item in (getattr(skeptic, "unsupported_claims", None) or [])
        ]
        for category, challenge in challenges:
            target = (
                getattr(challenge, "target", "")
                or getattr(challenge, "claim", "")
                or getattr(challenge, "objection", "")
            )
            kind, index = find_claim_target(target, output)
            valid_ids = [
                evidence_id
                for evidence_id in (getattr(challenge, "evidence_ids", None) or [])
                if evidence_id in self.evidence_store
            ]
            missing_check = str(
                getattr(challenge, "missing_check", "") or ""
            ).strip()
            check_result = None
            if not valid_ids and missing_check:
                check_config = self._skeptic_check_config(challenge)
                cache_key = (
                    missing_check,
                    json.dumps(check_config or {}, sort_keys=True, default=str),
                )
                if cache_key not in check_cache:
                    check_cache[cache_key] = self._run_skeptic_check(challenge)
                    checks.append(
                        {
                            **check_cache[cache_key],
                            "missing_check": missing_check,
                        }
                    )
                check_result = check_cache[cache_key]
                if check_result.get("evidence_id"):
                    valid_ids = [check_result["evidence_id"]]
            if not valid_ids and not missing_check:
                ignored += 1
                continue
            objection = (
                getattr(challenge, "objection", "")
                or getattr(challenge, "reason", "")
                or target
            )
            if not valid_ids and missing_check:
                if category == "contradiction" and kind == "root_cause":
                    root_contradictions += 1
                    notes.append(
                        "Skeptic root contradiction unresolved after check: "
                        + str(objection)[:180]
                    )
                elif (
                    category == "unsupported"
                    and kind == "root_cause"
                    and not sanitized_root
                ):
                    output, changed = self._sanitize_root_trigger(output)
                    sanitized_root = sanitized_root or changed
                    if changed:
                        pruned.append("skeptic:root_cause.trigger")
                continue
            if category == "contradiction":
                if kind == "root_cause":
                    if check_result and check_result.get("status") == "resolved":
                        continue
                    root_contradictions += 1
                    notes.append(f"Skeptic root contradiction: {str(objection)[:180]}")
                elif kind in removals and index is not None:
                    items = getattr(output, list_attrs[kind], [])
                    if index < len(items):
                        removals[kind].add(index)
                        label = f"skeptic:{kind}[{index}]"
                        if label not in pruned:
                            pruned.append(label)
                    else:
                        ignored += 1
                else:
                    ignored += 1
            else:
                if kind in removals and index is not None:
                    items = getattr(output, list_attrs[kind], [])
                    if index < len(items):
                        removals[kind].add(index)
                        label = f"skeptic:{kind}[{index}]"
                        if label not in pruned:
                            pruned.append(label)
                    else:
                        ignored += 1
                elif kind == "root_cause" and not sanitized_root:
                    output, changed = self._sanitize_root_trigger(output)
                    sanitized_root = sanitized_root or changed
                    if changed:
                        pruned.append("skeptic:root_cause.trigger")
                else:
                    ignored += 1
        if any(removals.values()):
            output = prune_side_claims(output, removals)
        fresh = verify_diagnosis_output(
            output, self.evidence_store, incident=self.incident
        )
        fresh.pruned = list(dict.fromkeys(pruned + fresh.pruned))
        fresh.root_contradictions = root_contradictions
        fresh.open_contradictions = root_contradictions + (
            0 if fresh.timing_ok else 1
        )
        fresh.contradiction_notes = notes + [
            note for note in fresh.contradiction_notes if note not in notes
        ]
        return (
            output,
            fresh,
            {
                "root_contradictions": root_contradictions,
                "ignored_objections": ignored,
                "checks": checks,
            },
        )

    def _skeptic_context(self, output, report):
        return wrap_untrusted(
            {
                "incident": self._incident_digest(),
                "proposed_diagnosis": output.model_dump(mode="json"),
                "verification_report": report.to_dict(),
                "evidence": self._evidence_excerpts(
                    max_chars=180, only_new=True, mark_sent=True
                ),
                "known_evidence_ids": self._known_evidence_ids(),
                "database_role_confirmation": self._database_role_digest(),
                "source_data_range": self.source_data_range,
                "bootstrap_summary": self._prompt_bootstrap_summary(),
                "rule_trace": self._rule_trace_digest(),
                "setting_history": self._setting_history_digest(),
            }
        )

    def _run_skeptic(self, output, report):
        context = self._skeptic_context(output, report)
        try:
            result = self._call_model(
                "SKEPTIC",
                "skeptic",
                {
                    "context_json": json.dumps(
                        context, indent=2, sort_keys=True, default=str
                    )
                },
                SkepticOutput,
                is_diagnosis=True,
            )
        except (TokenBudgetExceeded, ModelCallFailed, TokenBudgetReserveReached) as exc:
            cause = getattr(exc, "cause", None)
            skeptic_invalid_output = (
                isinstance(exc, ModelCallFailed)
                and self._is_invalid_model_output(exc)
                and output.verdict != Verdict.inconclusive
            )
            if skeptic_invalid_output:
                self._skeptic_validation_error = exc
            self._emit(
                "SKEPTIC",
                state="DIAGNOSE",
                status="fallback",
                decision_summary="Skeptic model call failed; keeping deterministic verification results.",
                tokens=getattr(cause, "usage", TokenUsage()),
                latency_ms=getattr(cause, "latency_ms", 0.0),
                model=getattr(
                    cause, "model", self.settings.model
                ),
                error={"type": type(exc).__name__, "message": redact_text(str(exc))[:300]},
                attributes={
                    "skeptic_attempted": True,
                    "skeptic_call_failed": True,
                    "skeptic_validation_failed": skeptic_invalid_output,
                    "validation_errors": self._validation_error_details(exc),
                },
            )
            return None
        self._emit(
            "SKEPTIC",
            state="DIAGNOSE",
            status="ok",
            decision_summary=result.value.assessment
            or "Skeptic review completed.",
            tokens=result.usage,
            latency_ms=result.latency_ms,
            model=result.model,
            attributes={
                "skeptic_verdict": result.value.verdict,
                "contradictions": len(result.value.contradictions),
                "unsupported_claims": len(result.value.unsupported_claims),
                "missing_evidence": len(result.value.missing_evidence),
                "attempts": result.attempts,
                "fresh_context": True,
            },
        )
        return result.value

    def _build_diagnosis(
        self,
        output,
        model_name,
        latency_ms,
        attempts,
        llm_used=True,
        stop_reason=None,
        generator=None,
    ):
        now = self._now()
        timeline = list(output.timeline)
        if timeline:
            timeline.sort(key=lambda entry: (entry.timestamp, entry.description))
        evidence_ids = list(self.evidence_order)
        rejected = list(output.rejected_hypotheses)
        existing_rejected = {item.hypothesis_id for item in rejected}
        for hypothesis in self.hypotheses:
            if (
                hypothesis.status in (HypothesisStatus.refuted, HypothesisStatus.rejected)
                and hypothesis.id not in existing_rejected
            ):
                rejected.append(
                    RejectedHypothesis(
                        hypothesis_id=hypothesis.id,
                        statement=hypothesis.statement,
                        failure_domain=hypothesis.failure_domain,
                        component=hypothesis.component,
                        reason_rejected=hypothesis.rejection_reason or "refuted by evaluation",
                        contradicting_evidence_ids=list(hypothesis.contradicting_evidence_ids),
                        score_at_rejection=hypothesis.score,
                    )
                )
        onset = output.root_cause.onset_at
        if onset is None:
            onset = timeline[0].timestamp if timeline else now
        root_cause = output.root_cause.model_copy(update={"onset_at": onset})
        root_cause = self._augment_root_cause_with_role(root_cause)
        impact = assess_impact(
            output.model_copy(update={"root_cause": root_cause}),
            incident=self.incident,
            lineage_walk=self.lineage_walk,
        )
        if output.verdict == Verdict.false_alarm:
            severity_reasons = list(impact.severity_reasons)
            severity_reasons.append(
                "Confirmed false alarm: severity set to lowest tier SEV4."
            )
            impact = impact.model_copy(
                update={
                    "severity": Severity.info,
                    "severity_tier": "SEV4",
                    "severity_score": 0.0,
                    "severity_reasons": severity_reasons,
                }
            )
        degraded_run = any(
            item.get("kind") == "degraded_run" for item in self._failed_run_details()
        )
        if degraded_run and output.verdict != Verdict.false_alarm:
            severity_reasons = list(impact.severity_reasons)
            severity_reasons.append(
                "Successful run with repeated retries or abnormal duration: "
                "severity set to low."
            )
            impact = impact.model_copy(
                update={
                    "severity": Severity.low,
                    "severity_tier": "SEV4",
                    "severity_score": 1.0,
                    "severity_reasons": severity_reasons,
                }
            )
        diagnosis = Diagnosis(
            incident_id=self.incident.incident_id,
            trace_id=self.trace.trace_id,
            generated_at=now,
            window=DiagnosisWindow(
                start=self.incident.window_start, end=self.incident.window_end
            ),
            verdict=output.verdict,
            failure_domain=output.failure_domain,
            severity=impact.severity,
            severity_tier=impact.severity_tier,
            incident_status=output.incident_status or self.incident_status,
            root_cause_certainty=output.root_cause_certainty
            or self.root_cause_certainty,
            root_cause=root_cause,
            causal_chain=list(output.causal_chain),
            timeline=list(timeline),
            affected_assets=list(output.affected_assets),
            confidence=output.confidence,
            rejected_hypotheses=rejected,
            missing_evidence=list(output.missing_evidence),
            impact=impact,
            evidence=[self.evidence_store[item] for item in evidence_ids],
            metadata=DiagnosisMetadata(
                generator=generator or model_name or self.settings.model,
                llm_used=bool(llm_used),
                signal_count=len(evidence_ids),
                duration_ms=round((now - self.started_at).total_seconds() * 1000.0, 3)
                if self.started_at
                else 0.0,
                stop_reason=stop_reason
                if stop_reason is not None
                else self.stopped_reason,
                tool_calls=self.tool_calls,
                tokens_used=self.tokens_used,
                model=model_name or self.settings.model,
                prompt_version=self.settings.prompt_version,
                seed=self.settings.seed,
                replay=self.replay,
                hypotheses_count=len(self.hypotheses),
                tokens_by_step=self._tokens_by_step(),
                source_data_range=self.source_data_range,
                rounds=self.rounds,
                git_repo=(self.git_repo_check or {}).get("repo"),
                git_repo_verified=(self.git_repo_check or {}).get("verified"),
                setting_history=list(self.setting_history or []),
                signal_groups=self._signal_groups_digest(),
                rejected_write_attempts=list(self.rejected_write_attempts),
                flagged_evidence_ids=sorted(self.flagged_evidence_ids),
                false_alarm_assessment=dict(self.false_alarm_assessment or {}),
                incident_status=output.incident_status or self.incident_status,
                root_cause_certainty=output.root_cause_certainty
                or self.root_cause_certainty,
                error=self._primary_llm_error(),
                validation_errors=list(getattr(self, "validation_errors", [])),
                fallback=bool(getattr(self, "_fallback_used", False)),
                fallback_reason=str(getattr(self, "_fallback_reason", "") or ""),
                llm_successes=int(getattr(self, "model_successes", 0)),
                run_analysis=dict(self.run_analysis or {}),
                upstream_inspection=dict(self.upstream_inspection or {}),
            ),
        )
        validate_diagnosis(diagnosis, evidence_ids)
        return diagnosis

    def _request_model_recommendation(self, diagnosis, roots=None):
        diagnosis_payload = diagnosis.model_dump(mode="json")
        diagnosis_payload.pop("evidence", None)
        evidence_payload = []
        for item in diagnosis.evidence:
            if not isinstance(item, dict):
                continue
            entry = {
                key: item.get(key)
                for key in ("id", "source", "arguments", "timestamp", "sha256", "injection_flags")
                if item.get(key) is not None
            }
            content = item.get("masked_content", item.get("content"))
            try:
                preview = json.dumps(content, sort_keys=True, default=str)
            except Exception:
                preview = str(content)
            if len(preview) > 1400:
                preview = preview[:1400] + "...[truncated]"
            entry["content_preview"] = preview
            evidence_payload.append(entry)
        remediation_profile = {}
        if self.profile is not None:
            permission_file = self.profile.get("remediation.permission_file")
            if permission_file:
                remediation_profile["permission_file"] = permission_file
        evidence_map = {
            item.get("id"): item
            for item in diagnosis.evidence
            if isinstance(item, dict) and item.get("id")
        }
        cited_files = source_file_excerpts(
            diagnosis,
            evidence_map,
            roots or [],
        )
        context = wrap_untrusted(
            {
                "diagnosis": diagnosis_payload,
                "evidence": evidence_payload,
                "cited_source_files": cited_files,
                "lineage": self._lineage_digest(),
                "profile_remediation": remediation_profile,
                "known_evidence_ids": [
                    item.get("id") for item in diagnosis.evidence if isinstance(item, dict)
                ],
                "note": (
                    "Deterministic recommender rules did not fit this cause or returned "
                    "only escalate; propose a read-only fix from the cited source files "
                    "when the cited mechanism supports one."
                ),
            }
        )
        return self._call_model(
            "RECOMMEND",
            "recommend",
            {"context_json": json.dumps(context, indent=2, sort_keys=True, default=str)},
            ModelRecommendationOutput,
            record_error=False,
        )

    def _missing_signal_run_references(self):
        metadata = self.incident.metadata if self.incident else {}
        signal_records = self._metadata_signal_records(metadata)
        groups = []
        if isinstance(metadata, dict):
            if isinstance(metadata.get("signal_groups"), list):
                groups.extend(
                    item for item in metadata["signal_groups"] if isinstance(item, dict)
                )
            if isinstance(metadata.get("primary_signal_group"), dict):
                groups.append(metadata["primary_signal_group"])
        return find_missing_signal_runs(
            signal_records=signal_records,
            run_id_hint=self._extract_run_id(),
            signal_groups=groups,
            evidence_store=self.evidence_store,
            bootstrap_evidence_ids=self.bootstrap_evidence_ids,
            profile=self.profile,
        )

    def _missing_run_missing_evidence(self, findings):
        related = [item.id for item in self.hypotheses]
        entries = []
        for finding in findings or []:
            for record in finding.get("records") or []:
                if not isinstance(record, dict):
                    continue
                entries.append(
                    MissingEvidence(
                        description=str(record.get("description") or ""),
                        importance=str(record.get("importance") or "high"),
                        would_change_verdict=bool(
                            record.get("would_change_verdict", True)
                        ),
                        attempted_sources=[
                            str(item)
                            for item in (record.get("attempted_sources") or [])
                        ],
                        related_hypothesis_ids=related,
                        how_to_get=str(record.get("how_to_get") or ""),
                    )
                )
        return entries

    def _apply_missing_run_reference_gate(self, diagnosis, evidence_ids):
        findings = self._missing_signal_run_references()
        self.missing_run_references = findings
        if not findings:
            return diagnosis
        known = set(evidence_ids or []) | {
            item.get("id")
            for item in diagnosis.evidence
            if isinstance(item, dict) and item.get("id")
        }
        missing = list(diagnosis.missing_evidence)
        seen = {str(item.description).strip().lower() for item in missing}
        for entry in self._missing_run_missing_evidence(findings):
            key = str(entry.description).strip().lower()
            if key and key not in seen:
                missing.append(entry)
                seen.add(key)
        run_labels = ", ".join(
            str(item.get("run_id")) for item in findings if item.get("run_id")
        )
        reason = (
            f"Inconclusive: the run named in the signal ({run_labels}) was not found in run "
            "history, checks or logs; the missing records and how to check them are listed "
            "in missing_evidence."
        )
        reasons = list(diagnosis.confidence.reasons)
        if reason not in reasons:
            reasons.append(reason)
        root_ids = [
            eid for eid in diagnosis.root_cause.evidence_ids if eid in known
        ]
        if not root_ids:
            root_ids = [
                item.get("id")
                for item in diagnosis.evidence[:3]
                if isinstance(item, dict) and item.get("id") in known
            ]
        if not root_ids:
            root_ids = [eid for eid in (evidence_ids or [])[:3] if eid in known]
        component = str(diagnosis.root_cause.component or "").strip()
        if not component or component.lower() == "unknown":
            component = (
                (self.incident.assets[0] if self.incident and self.incident.assets else "")
                or (
                    self.incident.services[0]
                    if self.incident and self.incident.services
                    else ""
                )
                or "unknown"
            )
        onset = (
            diagnosis.root_cause.onset_at
            or self._symptom_time_hint()
            or self._now()
        )
        root_cause = RootCause(
            summary=(
                f"Run {run_labels} named in the incident signal could not be found in run "
                "history, checks, or logs; incident presence cannot be ruled out."
            ),
            component=str(component),
            mechanism="missing records for the signal-referenced run",
            trigger="unknown",
            onset_at=onset,
            evidence_ids=root_ids,
            evidence_quote="",
        )
        metadata = diagnosis.metadata.model_copy(
            update={
                "missing_run_references": findings,
                "incident_status": IncidentStatus.unsure,
                "root_cause_certainty": RootCauseCertainty.unknown,
            }
        )
        updated = diagnosis.model_copy(
            update={
                "verdict": Verdict.inconclusive,
                "failure_domain": FailureDomain.unknown,
                "incident_status": IncidentStatus.unsure,
                "root_cause_certainty": RootCauseCertainty.unknown,
                "root_cause": root_cause,
                "causal_chain": [],
                "affected_assets": [],
                "confidence": Confidence(
                    level=ConfidenceLevel.low,
                    score=min(float(diagnosis.confidence.score), 0.30),
                    reasons=reasons,
                ),
                "missing_evidence": missing,
                "metadata": metadata,
            }
        )
        validate_diagnosis(updated, evidence_ids)
        return updated

    def _finalize_with_recommendation(self, diagnosis, evidence_ids):
        self.state = AgentState.RECOMMEND
        diagnosis = self._apply_missing_run_reference_gate(diagnosis, evidence_ids)
        diagnosis_evidence = {
            item.get("id"): item
            for item in diagnosis.evidence
            if isinstance(item, dict) and item.get("id")
        }
        roots = []
        for root in (
            self.bundle_dir,
            getattr(self.connector_context, "runtime_repo", None),
            getattr(self.settings, "runtime_repo", None),
            getattr(self.connector_context, "platform_root", None),
            getattr(self.settings, "platform_root", None),
            getattr(self.connector_context, "workspace_root", None),
            getattr(self.settings, "workspace_root", None),
        ):
            if root is not None:
                roots.append(root)
        status = "ok"
        error_payload = None
        info = {}
        model_result = None
        try:
            options, next_checks, info = build_recommendations(
                diagnosis=diagnosis,
                evidence_store=diagnosis_evidence,
                profile=self.profile,
                lineage_walk=self.lineage_walk,
                setting_history=self.setting_history,
                rule_trace=self.rule_trace,
                roots=roots,
                flagged_evidence_ids=self.flagged_evidence_ids,
                incident=self.incident,
            )
            if needs_model_recommendation(diagnosis, options, diagnosis_evidence):
                info["model_fallback_attempted"] = True
                try:
                    model_result = self._request_model_recommendation(
                        diagnosis, roots=roots
                    )
                    model_options = build_model_recommendation_options(
                        model_result.value,
                        diagnosis,
                        diagnosis_evidence,
                        profile=self.profile,
                        lineage_walk=self.lineage_walk,
                        roots=roots,
                        risky_ids=recommendation_risky_ids(
                            diagnosis, self.flagged_evidence_ids
                        ),
                        start_index=1,
                        max_options=3,
                    )
                    fix_types = {
                        RemediationType.code,
                        RemediationType.config,
                        RemediationType.infrastructure,
                        RemediationType.permission,
                        RemediationType.data_correction,
                    }
                    safe_model_options = [
                        item
                        for item in model_options
                        if item.type in fix_types
                        and item.safe
                        and not item.diff_withheld
                    ]
                    if safe_model_options:
                        merged = []
                        for index, item in enumerate(safe_model_options[:3], start=1):
                            item = apply_probable_label(
                                item, diagnosis, diagnosis_evidence
                            )
                            if item.id == f"opt-{index}":
                                merged.append(item)
                            else:
                                merged.append(item.model_copy(update={"id": f"opt-{index}"}))
                        validate_recommendations(
                            merged, next_checks, diagnosis, diagnosis_evidence
                        )
                        options = merged
                        info = summarize_recommendation_options(
                            options, next_checks, inconclusive=False
                        )
                    info["model_fallback_attempted"] = True
                    info["model_fallback_used"] = True
                    info["model_fallback_proposals"] = len(model_result.value.options)
                    info["model_fallback_options"] = len(model_options)
                except Exception as exc:
                    info["model_fallback_error"] = (
                        f"{type(exc).__name__}: {redact_text(str(exc))[:300]}"
                    )
            validate_recommendations(options, next_checks, diagnosis, diagnosis_evidence)
            updated = diagnosis.model_copy(
                update={"recommendations": options, "next_checks": next_checks}
            )
            validate_diagnosis(updated, evidence_ids)
        except Exception as exc:
            status = "error"
            error_payload = {
                "type": type(exc).__name__,
                "message": redact_text(str(exc))[:500],
            }
            updated = diagnosis
        self._emit(
            "RECOMMEND",
            state="RECOMMEND",
            status=status,
            decision_summary=(
                f"RECOMMEND proposed {info.get('option_count', 0)} read-only option(s) and "
                f"{info.get('next_check_count', 0)} next check(s); nothing applied."
                if status == "ok"
                else "RECOMMEND failed to build a valid recommendation package."
            ),
            evidence_ids=list(evidence_ids),
            tokens=model_result.usage if model_result is not None else TokenUsage(),
            latency_ms=model_result.latency_ms if model_result is not None else 0.0,
            model=model_result.model if model_result is not None else None,
            error=error_payload,
            attributes={
                **(info or {}),
                "state": "RECOMMEND",
                "read_only": True,
                "applied": False,
                "recommendation_ids": [item.id for item in updated.recommendations],
                "recommendation_types": [item.type.value for item in updated.recommendations],
                "next_check_ids": [item.id for item in updated.next_checks],
            },
        )
        return updated

    def _result(self, diagnosis):
        return AgentRunResult(
            trace_id=self.trace.trace_id,
            incident_id=self.incident.incident_id,
            diagnosis=diagnosis,
            hypotheses=self.hypotheses,
            evidence_ids=list(self.evidence_order),
            trace_events=list(self.trace.events),
            trace_path=str(self.trace.path) if self.trace.path else None,
            model_responses_path=str(self.record_responses_path)
            if self.record_responses_path
            else None,
            tool_calls=self.tool_calls,
            tokens_used=self.tokens_used,
            tokens_by_step=self._tokens_by_step(),
            stopped_reason=self.stopped_reason,
            replay=self.replay,
        )

    def run(self, incident, human_guidance=None):
        if isinstance(incident, IncidentContext):
            incident_data = incident.model_dump(mode="json")
        else:
            incident_data = incident
        sanitized_incident, _stats = sanitize_payload(incident_data)
        self.incident = IncidentContext.model_validate(sanitized_incident)
        self.human_guidance = (
            redact_text(str(human_guidance)).strip()[:4000] if human_guidance else None
        ) or None
        started = self._now()
        trace_id = f"trc-{started.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
        self.trace = TraceWriter(
            self.trace_path,
            trace_id,
            self.incident.incident_id,
            self.settings,
            seed=self.settings.seed,
        )
        self.started_at = started
        self.state = AgentState.TRIAGE
        self.evidence_store = {}
        self.evidence_order = []
        self.tool_call_history = []
        self.hypotheses = []
        self.triage = None
        self.selected_playbooks = []
        self.lineage_walk = None
        self.lineage_attempted = False
        self.tool_calls = 0
        self.tokens_used = 0
        self.model_call_index = 0
        self.stopped_reason = ""
        self.planned_tool = None
        self.running_summary = []
        self.last_actual_model = None
        self.evidence_sent = set()
        self.rounds = 0
        self.source_data_range = None
        self.bootstrap_summary = ""
        self.bootstrap_evidence_ids = {}
        self.rule_trace = None
        self.setting_history = []
        self.git_repo_check = None
        self.database_role_confirmation = None
        self.permission_role_checked = False
        self.signal_groups = []
        self.signal_records = []
        self.metric_targets = []
        self.volume_assessment = {}
        self.false_alarm_assessment = {}
        self.incident_status = None
        self.root_cause_certainty = None
        self.flagged_evidence_ids = set()
        self.rejected_write_attempts = []
        self.missing_run_references = []
        self.validation_errors = []
        self._skeptic_validation_error = None
        self._wall_started_monotonic = time.monotonic()
        self.loop_backs = 0
        if self.human_guidance:
            self._emit(
                "HUMAN_GUIDANCE",
                state="TRIAGE",
                status="ok",
                decision_summary="Human reviewer guidance supplied for this rerun.",
                tokens=TokenUsage(),
                latency_ms=0.0,
                model=None,
                attributes={
                    "guidance": self.human_guidance,
                    "source": "send_back_comment",
                },
            )
        try:
            self._bootstrap_standard_evidence()
        except ToolCallLimitExceeded:
            pass
        self._group_signals_into_incident()
        if not self.generic_investigation:
            self.generic_investigation = bool(self.signal_records) and not self._has_known_signal()
        try:
            self._bootstrap_generic_discovery()
        except ToolCallLimitExceeded:
            pass
        try:
            self._bootstrap_metric_signal_evidence()
        except ToolCallLimitExceeded:
            pass
        try:
            self.run_analysis = analyze_failed_run(
                self.evidence_store, profile=self.profile
            )
            if self.run_analysis.get("summary"):
                self.bootstrap_summary = (
                    (self.bootstrap_summary or "")
                    + "\n"
                    + str(self.run_analysis["summary"])
                )[:3600]
        except Exception:
            self.run_analysis = {}

        while self.state != AgentState.DIAGNOSE:
            if self._wall_clock_exceeded():
                return self._stop_for_wall_clock(self.state)
            try:
                if self.state == AgentState.TRIAGE:
                    self._step_triage()
                elif self.state == AgentState.HYPOTHESISE:
                    self._step_hypothesise()
                elif self.state == AgentState.PLAN_TESTS:
                    self._step_plan_tests()
                elif self.state == AgentState.GATHER:
                    self._step_gather()
                elif self.state == AgentState.EVALUATE:
                    self._step_evaluate()
                else:
                    raise AgentError(f"unknown state: {self.state}")
            except ModelCallFailed as exc:
                cause = exc.cause
                quota_error = isinstance(cause, LLMQuotaError)
                if (
                    quota_error or exc.state not in ("EVALUATE", "RECOMMEND")
                ) and not any(
                    item.get("state") == exc.state
                    and item.get("message") == redact_text(str(exc))[:500]
                    for item in self.llm_errors
                ):
                    self._record_llm_error(
                        exc.state,
                        "LLMQuotaError"
                        if quota_error
                        else "LLMValidationError",
                        str(exc),
                        quota=quota_error,
                    )
                self._emit(
                    exc.state,
                    state=exc.state,
                    status="fallback",
                    decision_summary=f"{exc.state} model output failed validation after retry; failing safely",
                    tokens=getattr(cause, "usage", TokenUsage()),
                    latency_ms=getattr(cause, "latency_ms", 0.0),
                    model=getattr(cause, "model", self.settings.model),
                    error={"type": "LLMValidationError", "message": redact_text(str(exc))[:500]},
                    attributes={
                        "attempts": len(getattr(cause, "attempts", []) or []),
                        "errors": [redact_text(str(item))[:300] for item in getattr(cause, "errors", [])],
                    },
                )
                if exc.state == "PLAN_TESTS" and self._is_invalid_model_output(exc):
                    return self._fail_safe_diagnosis(
                        "PLAN_TESTS model output invalid after retry; "
                        "building an inconclusive diagnosis from gathered evidence",
                        failed_state=exc.state,
                        error=exc,
                        stop_reason="model_validation_failed",
                        force_inconclusive=True,
                    )
                if exc.state in ("PLAN_TESTS", "EVALUATE"):
                    self.stopped_reason = f"{exc.state.lower()}_model_failed"
                    self.planned_tool = None
                    self._add_summary(
                        f"{exc.state} model output failed; continuing to DIAGNOSE with gathered evidence"
                    )
                    self.state = AgentState.DIAGNOSE
                    continue
                return self._fail_safe_diagnosis(
                    f"{exc.state} model output invalid after retry",
                    failed_state=exc.state,
                    error=exc,
                    stop_reason=(
                        "quota_error"
                        if isinstance(cause, LLMQuotaError)
                        else "model_validation_failed"
                    ),
                )
            except TokenBudgetReserveReached as exc:
                state_value = self.state.value if isinstance(self.state, AgentState) else str(self.state)
                self.stopped_reason = "token_budget_reserved"
                self._emit(
                    state_value,
                    state=state_value,
                    status="skipped",
                    decision_summary=(
                        "Token budget reserve reached; stopping gathering to reserve "
                        "budget for final diagnosis."
                    ),
                    error={"type": "TokenBudgetReserveReached", "message": str(exc)},
                    attributes={
                        "tokens_used": self.tokens_used,
                        "token_budget": self.settings.token_budget,
                        "diagnosis_reserve_tokens": self.settings.diagnosis_reserve_tokens,
                    },
                )
                if (
                    self.state in (AgentState.PLAN_TESTS, AgentState.GATHER)
                    and self.rounds >= 1
                ):
                    self.planned_tool = None
                    self.state = AgentState.EVALUATE
                else:
                    self.state = AgentState.DIAGNOSE
            except TokenBudgetExceeded as exc:
                state_value = self.state.value if isinstance(self.state, AgentState) else str(self.state)
                self._emit(
                    state_value,
                    state=state_value,
                    status="fallback",
                    decision_summary=f"Token budget reached; failing safely: {exc}",
                    error={"type": "TokenBudgetExceeded", "message": str(exc)},
                    attributes={"tokens_used": self.tokens_used, "token_budget": self.settings.token_budget},
                )
                return self._fail_safe_diagnosis(
                    "token budget exhausted",
                    failed_state=str(self.state),
                    error=exc,
                    stop_reason="token_budget_exceeded",
                )
            except ToolCallLimitExceeded as exc:
                self.stopped_reason = "tool_call_limit"
                self._emit(
                    "GATHER",
                    state="GATHER",
                    status="skipped",
                    decision_summary=f"Tool call limit reached; moving to diagnosis: {exc}",
                    error={"type": "ToolCallLimitExceeded", "message": str(exc)},
                    attributes={"tool_calls": self.tool_calls, "max_tool_calls": self.settings.max_tool_calls},
                )
                self.state = AgentState.DIAGNOSE
        return self._step_diagnose()

    def _step_triage(self):
        context = wrap_untrusted(
            {
                "incident": self._incident_digest(),
                "connectors": self._connector_descriptors(),
                "playbooks": self.playbook_library.catalog(),
                "signal_groups": self._signal_groups_digest(),
                "source_data_range": self.source_data_range,
                "bootstrap_summary": self._prompt_bootstrap_summary(),
                "rule_trace": self._rule_trace_digest(),
                "setting_history": self._setting_history_digest(),
                "database_role_confirmation": self._database_role_digest(),
                "running_summary": self._running_summary_text(),
                "known_evidence_ids": self._known_evidence_ids(),
            }
        )
        result = self._call_model(
            "TRIAGE",
            "triage",
            {"context_json": json.dumps(context, indent=2, sort_keys=True, default=str)},
            TriageOutput,
        )
        self.triage = result.value
        requested_playbooks = list(result.value.playbook_ids or [])
        self.selected_playbooks = select_playbooks(
            requested_ids=requested_playbooks,
            symptom=" ".join(
                [
                    str(self.incident.symptom or ""),
                    str(result.value.primary_symptom or ""),
                ]
            ),
            hypothesis_areas=result.value.initial_hypothesis_areas,
            library=self.playbook_library,
        )
        self._add_summary(
            f"TRIAGE: {result.value.incident_summary} playbooks="
            f"{[item.id for item in self.selected_playbooks]}"
        )
        self._emit(
            "TRIAGE",
            state="TRIAGE",
            status="ok",
            decision_summary=result.value.incident_summary,
            tokens=result.usage,
            latency_ms=result.latency_ms,
            model=result.model,
            attributes={
                "attempts": result.attempts,
                "primary_symptom": result.value.primary_symptom,
                "affected_components": result.value.affected_components,
                "recommended_connectors": result.value.recommended_connectors,
                "playbooks_selected": [item.id for item in self.selected_playbooks],
                "playbook_fallback_used": any(
                    item.id == "generic_fallback" for item in self.selected_playbooks
                ),
            },
        )
        self.state = AgentState.HYPOTHESISE

    def _step_hypothesise(self):
        context = wrap_untrusted(
            {
                "incident": self._incident_digest(),
                "triage": self._triage_digest(),
                "playbooks": self._playbook_digest(detail="full"),
                "signal_groups": self._signal_groups_digest(),
                "source_data_range": self.source_data_range,
                "bootstrap_summary": self._prompt_bootstrap_summary(),
                "rule_trace": self._rule_trace_digest(),
                "setting_history": self._setting_history_digest(),
                "database_role_confirmation": self._database_role_digest(),
                "running_summary": self._running_summary_text(),
                "known_evidence_ids": self._known_evidence_ids(),
                "evidence": self._evidence_excerpts(
                    max_chars=200, only_new=True, mark_sent=True
                ),
            }
        )
        result = self._call_model(
            "HYPOTHESISE",
            "hypothesise",
            {"context_json": json.dumps(context, indent=2, sort_keys=True, default=str)},
            HypothesiseOutput,
        )
        self.hypotheses = result.value.hypotheses
        self._add_summary(
            "HYPOTHESISE: "
            + ", ".join(
                f"{item.id}{'(no-incident)' if item.is_no_incident else ''}"
                for item in self.hypotheses
            )
        )
        self._emit(
            "HYPOTHESISE",
            state="HYPOTHESISE",
            status="ok",
            decision_summary=(
                f"Generated {len(self.hypotheses)} competing hypotheses including "
                f"{sum(1 for item in self.hypotheses if item.is_no_incident)} no-incident hypothesis"
            ),
            tokens=result.usage,
            latency_ms=result.latency_ms,
            model=result.model,
            attributes={
                "attempts": result.attempts,
                "hypothesis_ids": [item.id for item in self.hypotheses],
                "no_incident_ids": [item.id for item in self.hypotheses if item.is_no_incident],
            },
        )
        self.state = AgentState.PLAN_TESTS

    def _step_plan_tests(self):
        try:
            self._confirm_database_role_from_config()
        except Exception:
            pass
        if self.tool_calls >= self.settings.max_tool_calls:
            self.stopped_reason = "tool_call_limit"
            self._emit(
                "PLAN_TESTS",
                state="PLAN_TESTS",
                status="skipped",
                decision_summary="Tool call limit reached; moving to diagnosis.",
                attributes={"tool_calls": self.tool_calls},
            )
            self.state = AgentState.DIAGNOSE
            return
        if self.rounds >= self.settings.max_rounds:
            self.stopped_reason = "round_limit"
            self._emit(
                "PLAN_TESTS",
                state="PLAN_TESTS",
                status="skipped",
                decision_summary="Round limit reached; moving to diagnosis.",
                attributes={"rounds": self.rounds},
            )
            self.state = AgentState.DIAGNOSE
            return
        context = wrap_untrusted(
            {
                "incident": self._incident_digest(),
                "triage": self._triage_digest(),
                "playbooks": self._playbook_digest(detail="brief"),
                "signal_groups": self._signal_groups_digest(),
                "hypotheses": self._hypotheses_digest(),
                "source_data_range": self.source_data_range,
                "bootstrap_summary": self._prompt_bootstrap_summary(),
                "rule_trace": self._rule_trace_digest(),
                "setting_history": self._setting_history_digest(),
                "database_role_confirmation": self._database_role_digest(),
                "evidence": self._evidence_excerpts(
                    max_chars=220, only_new=True, mark_sent=True
                ),
                "known_evidence_ids": self._known_evidence_ids(),
                "lineage": self._lineage_digest(),
                "timeline": self._timeline_digest(),
                "running_summary": self._running_summary_text(),
                "previous_tool_calls": self._tool_history_digest(),
                "schema_catalog": self._schema_digest(),
                "sql_select_contract": self._sql_select_contract(),
                "limits": {
                    "tool_calls_used": self.tool_calls,
                    "max_tool_calls": self.settings.max_tool_calls,
                    "tokens_used": self.tokens_used,
                    "token_budget": self.settings.token_budget,
                    "diagnosis_reserve_tokens": self.settings.diagnosis_reserve_tokens,
                    "gather_budget_remaining": max(
                        0, self._gather_budget_limit() - self.tokens_used
                    ),
                    "rounds_used": self.rounds,
                    "max_rounds": self.settings.max_rounds,
                },
                "connectors": self._connector_descriptors(),
            }
        )
        result = self._call_model(
            "PLAN_TESTS",
            "plan_tests",
            {"context_json": json.dumps(context, indent=2, sort_keys=True, default=str)},
            PlanTestsOutput,
            extra_validator=self._validate_plan,
        )
        self.planned_tool = result.value.tool_call
        self._add_summary(
            f"PLAN_TESTS: next={self.planned_tool.tool} rationale={self.planned_tool.rationale[:200]}"
        )
        self._emit(
            "PLAN_TESTS",
            state="PLAN_TESTS",
            status="ok",
            decision_summary=result.value.decision_summary or result.value.tool_call.rationale,
            tool_call={
                "tool": result.value.tool_call.tool,
                "arguments": result.value.tool_call.arguments,
                "status": "planned",
                "rationale": result.value.tool_call.rationale,
                "discriminates": result.value.tool_call.discriminates,
                "targets": result.value.tool_call.targets,
                "separation_score": result.value.tool_call.separation_score,
            },
            tokens=result.usage,
            latency_ms=result.latency_ms,
            model=result.model,
            attributes={
                "attempts": result.attempts,
                "tool": result.value.tool_call.tool,
                "targets": result.value.tool_call.targets,
                "discriminates": result.value.tool_call.discriminates,
            },
        )
        self.state = AgentState.GATHER

    def _maybe_inspect_upstream(self):
        if self.upstream_inspected:
            return
        self.upstream_inspected = True
        if "sql_select" not in self.connector_registry:
            return
        triggers = self.playbook_library.upstream_inspection_triggers()
        if not should_inspect(self.incident, self.evidence_store, triggers):
            return
        tables = schema_tables(self.evidence_store)
        if not tables:
            return
        assets = list(getattr(self.incident, "assets", []) or [])
        if self.triage is not None:
            assets.extend(list(getattr(self.triage, "affected_components", []) or []))
        target = {}
        for asset in assets:
            target = immediate_upstream(asset, self.lineage_walk, tables)
            if target:
                break
        if not target:
            target = immediate_upstream("", self.lineage_walk, tables)
        if not target:
            return
        sql = build_inspection_sql(
            target.get("table"), target.get("columns"), target.get("primary_key")
        )
        if not sql:
            return
        arguments = {"sql": sql, "limit": 1}
        try:
            evidence, latency_ms = self._call_tool("sql_select", arguments)
        except ToolCallLimitExceeded:
            raise
        except Exception as exc:
            self._emit(
                "GATHER",
                state="GATHER",
                status="error",
                decision_summary="Upstream input inspection failed; continuing.",
                tool_call={
                    "tool": "sql_select",
                    "arguments": arguments,
                    "status": "error",
                },
                tokens=TokenUsage(),
                latency_ms=0.0,
                model=None,
                error={"type": type(exc).__name__, "message": redact_text(str(exc))[:300]},
                attributes={
                    "automatic": True,
                    "purpose": "upstream_input_inspection",
                },
            )
            return
        payload = self._evidence_content(evidence.get("id")) or {}
        summary = inspection_summary(target, payload)
        self.upstream_inspection = {
            "seed": target.get("seed"),
            "table": target.get("table"),
            "columns_checked": target.get("columns", [])[:12],
            "sql": sql,
            "result": payload,
            "evidence_id": evidence.get("id"),
            "summary": summary,
        }
        if summary:
            self._add_summary(summary)
            self.bootstrap_summary = (
                (self.bootstrap_summary or "") + "\n" + summary
            )[:3800]
        self._emit(
            "GATHER",
            state="GATHER",
            status="ok",
            decision_summary=(
                "Inspected the immediate upstream input for missing, null, or "
                f"duplicate values: {target.get('table')}"
            ),
            tool_call={
                "tool": "sql_select",
                "arguments": arguments,
                "status": "ok",
                "evidence_id": evidence.get("id"),
                "latency_ms": latency_ms,
            },
            evidence_id=evidence.get("id"),
            evidence_ids=[evidence.get("id")],
            evidence=evidence,
            tokens=TokenUsage(),
            latency_ms=latency_ms,
            model=None,
            attributes={
                "automatic": True,
                "purpose": "upstream_input_inspection",
                "upstream_table": target.get("table"),
                "seed": target.get("seed"),
            },
        )

    def _step_gather(self):
        if not self.lineage_attempted:
            self.lineage_attempted = True
            if "lineage" in self.connector_registry:
                try:
                    evidence, latency_ms = self._call_tool("lineage", {})
                    lineage_data = evidence.get("masked_content", evidence.get("content"))
                    non_lineage_evidence = [
                        item
                        for item in self._evidence_list()
                        if item.get("source") != "lineage" and item.get("id") != evidence.get("id")
                    ]
                    terms = extract_lineage_terms(
                        self.incident,
                        triage=self.triage,
                        hypotheses=self.hypotheses,
                        evidence_list=non_lineage_evidence,
                    )
                    self.lineage_walk = walk_lineage(lineage_data, terms)
                    self._add_summary(
                        "GATHER lineage: seeds="
                        f"{self.lineage_walk.get('seeds', [])[:5]} upstream="
                        f"{self.lineage_walk.get('upstream_order', [])[:8]}"
                    )
                    self._emit(
                        "GATHER",
                        state="GATHER",
                        status="ok",
                        decision_summary=(
                            "Walked lineage upstream from the symptom: "
                            f"{len(self.lineage_walk.get('nodes', []))} nodes, "
                            f"seeds={self.lineage_walk.get('seeds', [])}"
                        ),
                        tool_call={
                            "tool": "lineage",
                            "arguments": {},
                            "status": "ok",
                            "evidence_id": evidence.get("id"),
                            "latency_ms": latency_ms,
                        },
                        evidence_id=evidence.get("id"),
                        evidence_ids=[evidence.get("id")],
                        evidence=evidence,
                        tokens=TokenUsage(),
                        latency_ms=latency_ms,
                        model=None,
                        attributes={
                            "automatic": True,
                            "lineage": self._lineage_digest(),
                        },
                    )
                except ToolCallLimitExceeded:
                    raise
                except Exception as exc:
                    self._emit(
                        "GATHER",
                        state="GATHER",
                        status="error",
                        decision_summary="Automatic lineage collection failed; continuing with planned tests.",
                        tool_call={
                            "tool": "lineage",
                            "arguments": {},
                            "status": "error",
                        },
                        tokens=TokenUsage(),
                        latency_ms=0.0,
                        model=None,
                        error={"type": type(exc).__name__, "message": redact_text(str(exc))[:300]},
                        attributes={"automatic": True},
                    )
        self._maybe_inspect_upstream()
        if self.planned_tool is None:
            self.state = AgentState.EVALUATE
            return
        if self.tool_calls >= self.settings.max_tool_calls:
            raise ToolCallLimitExceeded(
                f"tool call limit {self.settings.max_tool_calls} reached"
            )
        tool_name = self.planned_tool.tool
        arguments = self.planned_tool.arguments
        try:
            evidence, latency_ms = self._call_tool(tool_name, arguments)
            compact = self._compact_content(
                evidence.get("masked_content", evidence.get("content")), max_chars=300
            )
            self._add_summary(f"GATHER {tool_name}: {compact}")
            self._emit(
                "GATHER",
                state="GATHER",
                status="ok",
                decision_summary=(
                    self.planned_tool.rationale
                    or f"Executed {tool_name} to separate competing hypotheses."
                ),
                tool_call={
                    "tool": tool_name,
                    "arguments": arguments,
                    "status": "ok",
                    "evidence_id": evidence.get("id"),
                    "latency_ms": latency_ms,
                    "discriminates": self.planned_tool.discriminates,
                    "targets": self.planned_tool.targets,
                },
                evidence_id=evidence.get("id"),
                evidence_ids=[evidence.get("id")],
                evidence=evidence,
                tokens=TokenUsage(),
                latency_ms=latency_ms,
                model=None,
                attributes={
                    "automatic": False,
                    "discriminates": self.planned_tool.discriminates,
                    "targets": self.planned_tool.targets,
                },
            )
        except ToolCallLimitExceeded:
            raise
        except Exception as exc:
            self._add_summary(
                f"GATHER {tool_name} failed: {redact_text(str(exc))[:300]}"
            )
            self._emit(
                "GATHER",
                state="GATHER",
                status="error",
                decision_summary=f"Tool call {tool_name} failed; continuing to evaluation.",
                tool_call={
                    "tool": tool_name,
                    "arguments": arguments,
                    "status": "error",
                },
                tokens=TokenUsage(),
                latency_ms=0.0,
                model=None,
                error={"type": type(exc).__name__, "message": redact_text(str(exc))[:300]},
                attributes={"automatic": False},
            )
        self.planned_tool = None
        self.state = AgentState.EVALUATE

    def _step_evaluate(self):
        try:
            self._confirm_database_role_from_config()
        except Exception:
            pass
        context = wrap_untrusted(
            {
                "incident": self._incident_digest(),
                "triage": self._triage_digest(),
                "playbooks": self._playbook_digest(detail="brief"),
                "signal_groups": self._signal_groups_digest(),
                "hypotheses": self._hypotheses_digest(),
                "source_data_range": self.source_data_range,
                "bootstrap_summary": self._prompt_bootstrap_summary(),
                "rule_trace": self._rule_trace_digest(),
                "setting_history": self._setting_history_digest(),
                "database_role_confirmation": self._database_role_digest(),
                "evidence": self._evidence_excerpts(
                    max_chars=180,
                    only_new=True,
                    mark_sent=True,
                    always_sources=self.profile.expected_change_sources(),
                ),
                "known_evidence_ids": self._known_evidence_ids(),
                "lineage": self._lineage_digest(),
                "timeline": self._timeline_digest(),
                "running_summary": self._running_summary_text(),
                "previous_tool_calls": self._tool_history_digest(),
                "limits": {
                    "tool_calls_used": self.tool_calls,
                    "max_tool_calls": self.settings.max_tool_calls,
                    "tokens_used": self.tokens_used,
                    "token_budget": self.settings.token_budget,
                    "diagnosis_reserve_tokens": self.settings.diagnosis_reserve_tokens,
                    "rounds_used": self.rounds,
                    "max_rounds": self.settings.max_rounds,
                },
            }
        )
        result = self._call_model(
            "EVALUATE",
            "evaluate",
            {"context_json": json.dumps(context, indent=2, sort_keys=True, default=str)},
            EvaluateOutput,
            extra_validator=self._validate_evaluate,
            record_error=False,
        )
        evaluations = {}
        temporal_only_blocked = []
        commit_terms = ("commit", "deploy", "deployment", "release", "version")
        for evaluation in result.value.evaluations:
            sources_support = self._sources_for_ids(evaluation.supporting_evidence_ids)
            sources_contra = self._sources_for_ids(evaluation.contradicting_evidence_ids)
            hypothesis_obj = next(
                (item for item in self.hypotheses if item.id == evaluation.hypothesis_id),
                None,
            )
            claim_text = " ".join(
                str(value or "").lower()
                for value in (
                    getattr(hypothesis_obj, "statement", ""),
                    getattr(hypothesis_obj, "mechanism", ""),
                    getattr(hypothesis_obj, "trigger", ""),
                )
            )
            commit_claim = any(term in claim_text for term in commit_terms)
            if (
                evaluation.status in (HypothesisStatus.supported, HypothesisStatus.selected)
                and commit_claim
                and evaluation.supporting_evidence_ids
                and sources_support
                and all(source == "git_history" for source in sources_support)
            ):
                temporal_only_blocked.append(
                    {
                        "hypothesis_id": evaluation.hypothesis_id,
                        "action": "support_blocked_temporal_only",
                    }
                )
                evaluation = evaluation.model_copy(
                    update={
                        "status": HypothesisStatus.active,
                        "score": min(float(evaluation.score or 0.0), 0.49),
                        "rationale": (
                            (evaluation.rationale or "")
                            + " Temporal commit proximity alone is not direct proof; a direct test is still required."
                        ).strip(),
                    }
                )
            if (
                evaluation.status in (HypothesisStatus.refuted, HypothesisStatus.rejected)
                and evaluation.contradicting_evidence_ids
                and sources_contra
                and all(source == "git_history" for source in sources_contra)
            ):
                temporal_only_blocked.append(
                    {
                        "hypothesis_id": evaluation.hypothesis_id,
                        "action": "rejection_blocked_temporal_only",
                    }
                )
                evaluation = evaluation.model_copy(
                    update={
                        "status": HypothesisStatus.active,
                        "score": max(float(evaluation.score or 0.0), 0.5),
                        "rationale": (
                            (evaluation.rationale or "")
                            + " Rejection requires a direct test; commit timing alone does not refute the hypothesis."
                        ).strip(),
                    }
                )
            evaluations[evaluation.hypothesis_id] = evaluation
        for hypothesis in self.hypotheses:
            evaluation = evaluations.get(hypothesis.id)
            if evaluation is None:
                continue
            hypothesis.supporting_evidence_ids = list(evaluation.supporting_evidence_ids)
            hypothesis.contradicting_evidence_ids = list(evaluation.contradicting_evidence_ids)
            hypothesis.missing_evidence = list(evaluation.missing_evidence)
            hypothesis.score = evaluation.score
            hypothesis.status = evaluation.status
            if evaluation.status in (HypothesisStatus.refuted, HypothesisStatus.rejected):
                hypothesis.rejection_reason = evaluation.rationale or hypothesis.rejection_reason
            else:
                hypothesis.rejection_reason = None
        supported = [
            item
            for item in self.hypotheses
            if item.status in (HypothesisStatus.supported, HypothesisStatus.selected)
        ]
        stop_condition = False
        if len(supported) == 1:
            winner = supported[0]
            rivals = [item for item in self.hypotheses if item.id != winner.id]
            stop_condition = bool(rivals) and all(
                item.status in (HypothesisStatus.refuted, HypothesisStatus.rejected)
                for item in rivals
            )
        self.rounds += 1
        statuses = {item.id: item.status.value for item in self.hypotheses}
        self._add_summary(
            f"EVALUATE round {self.rounds}: statuses={statuses} stop_condition={stop_condition}"
        )
        self._emit(
            "EVALUATE",
            state="EVALUATE",
            status="ok",
            decision_summary=result.value.decision_summary
            or "Evaluated hypotheses against collected evidence.",
            tokens=result.usage,
            latency_ms=result.latency_ms,
            model=result.model,
            evidence_ids=list(self.evidence_order),
            attributes={
                "attempts": result.attempts,
                "statuses": statuses,
                "model_requested_stop": result.value.stop,
                "stop_condition_met": stop_condition,
                "selected_hypothesis_id": result.value.selected_hypothesis_id,
                "temporal_only_blocked": temporal_only_blocked,
                "rounds": self.rounds,
                "max_rounds": self.settings.max_rounds,
            },
        )
        if stop_condition:
            self.stopped_reason = "hypotheses_separated"
            self.state = AgentState.DIAGNOSE
        elif self.rounds >= self.settings.max_rounds:
            self.stopped_reason = "round_limit"
            self.state = AgentState.DIAGNOSE
        elif self.tool_calls >= self.settings.max_tool_calls:
            self.stopped_reason = "tool_call_limit"
            self.state = AgentState.DIAGNOSE
        elif self.tokens_used >= self.settings.token_budget:
            self.stopped_reason = "token_budget_exceeded"
            self.state = AgentState.DIAGNOSE
        elif self.tokens_used >= self._gather_budget_limit():
            self.stopped_reason = "token_budget_reserved"
            self.state = AgentState.DIAGNOSE
        else:
            self.loop_backs += 1
            self._emit(
                "LOOP_BACK",
                state="PLAN_TESTS",
                status="ok",
                decision_summary=(
                    f"Loop back {self.loop_backs}: EVALUATE -> PLAN_TESTS for round "
                    f"{self.rounds + 1}."
                ),
                attributes={
                    "loop_back": True,
                    "loop_back_count": self.loop_backs,
                    "from_state": "EVALUATE",
                    "to_state": "PLAN_TESTS",
                    "round": self.rounds,
                    "next_round": self.rounds + 1,
                    "max_rounds": self.settings.max_rounds,
                    "tokens_used": self.tokens_used,
                    "tool_calls": self.tool_calls,
                    "wall_clock_elapsed_seconds": round(
                        self._wall_clock_elapsed(), 3
                    ),
                },
            )
            self.state = AgentState.PLAN_TESTS

    def _step_diagnose(self):
        if self._wall_clock_exceeded():
            return self._stop_for_wall_clock(self.state)
        try:
            self._confirm_database_role_from_config()
        except Exception:
            pass
        if self.tokens_used >= self.settings.token_budget:
            return self._fail_safe_diagnosis(
                "token budget exhausted before diagnosis",
                failed_state="DIAGNOSE",
                stop_reason="token_budget_exceeded",
            )
        if not self.stopped_reason:
            self.stopped_reason = "forced_diagnosis"
        base_context = {
            "incident": self._incident_digest(),
            "triage": self._triage_digest(),
            "playbooks": self._playbook_digest(detail="brief"),
            "signal_groups": self._signal_groups_digest(),
            "hypotheses": self._hypotheses_digest(),
            "source_data_range": self.source_data_range,
            "bootstrap_summary": self._prompt_bootstrap_summary(),
            "rule_trace": self._rule_trace_digest(),
            "setting_history": self._setting_history_digest(),
            "database_role_confirmation": self._database_role_digest(),
            "evidence": self._evidence_excerpts(
                max_chars=200,
                only_new=True,
                mark_sent=True,
                always_sources=self.profile.expected_change_sources(),
            ),
            "known_evidence_ids": self._known_evidence_ids(),
            "lineage": self._lineage_digest(),
            "timeline": self._timeline_digest(),
            "running_summary": self._running_summary_text(),
            "previous_tool_calls": self._tool_history_digest(),
            "stop_reason": self.stopped_reason,
            "limits": {
                "tool_calls_used": self.tool_calls,
                "max_tool_calls": self.settings.max_tool_calls,
                "tokens_used": self.tokens_used,
                "token_budget": self.settings.token_budget,
                "diagnosis_reserve_tokens": self.settings.diagnosis_reserve_tokens,
                "rounds_used": self.rounds,
                "max_rounds": self.settings.max_rounds,
            },
        }
        context = wrap_untrusted(base_context)
        try:
            result = self._call_model(
                "DIAGNOSE",
                "diagnose",
                {"context_json": json.dumps(context, indent=2, sort_keys=True, default=str)},
                DiagnoseOutput,
                extra_validator=self._validate_diagnose_output,
                is_diagnosis=True,
            )
        except TokenBudgetExceeded as exc:
            self._emit(
                "DIAGNOSE",
                state="DIAGNOSE",
                status="fallback",
                decision_summary=f"Token budget exhausted during diagnosis; failing safely: {exc}",
                error={"type": "TokenBudgetExceeded", "message": str(exc)},
                attributes={
                    "tokens_used": self.tokens_used,
                    "token_budget": self.settings.token_budget,
                },
            )
            return self._fail_safe_diagnosis(
                "token budget exhausted during final diagnosis",
                failed_state="DIAGNOSE",
                error=exc,
                stop_reason="token_budget_exceeded",
            )
        except ModelCallFailed as exc:
            cause = exc.cause
            if not any(
                item.get("state") == "DIAGNOSE"
                and item.get("message") == redact_text(str(exc))[:500]
                for item in self.llm_errors
            ):
                self._record_llm_error(
                    "DIAGNOSE",
                    "LLMQuotaError"
                    if isinstance(cause, LLMQuotaError)
                    else "LLMValidationError",
                    str(exc),
                    quota=isinstance(cause, LLMQuotaError),
                )
            self._emit(
                "DIAGNOSE",
                state="DIAGNOSE",
                status="fallback",
                decision_summary="Diagnosis model output failed validation after retry; failing safely.",
                tokens=getattr(cause, "usage", TokenUsage()),
                latency_ms=getattr(cause, "latency_ms", 0.0),
                model=getattr(cause, "model", self.settings.model),
                error={"type": "LLMValidationError", "message": redact_text(str(exc))[:500]},
                attributes={
                    "attempts": len(getattr(cause, "attempts", []) or []),
                    "errors": [redact_text(str(item))[:300] for item in getattr(cause, "errors", [])],
                },
            )
            return self._fail_safe_diagnosis(
                "DIAGNOSE model output invalid after retry",
                failed_state="DIAGNOSE",
                error=exc,
                stop_reason=(
                    "quota_error"
                    if isinstance(cause, LLMQuotaError)
                    else "model_validation_failed"
                ),
            )
        diagnose_usage = result.usage
        final_model_result = result
        diagnose_attempts = result.attempts
        output = self._prepare_diagnose_output(result.value)
        report = verify_diagnosis_output(
            output, self.evidence_store, incident=self.incident
        )
        retry_used = False
        if report.needs_retry:
            retry_used = True
            feedback_context = wrap_untrusted(
                {
                    **base_context,
                    "verifier_feedback": report.to_dict(),
                    "verifier_instruction": (
                        "The deterministic verifier found unsupported or timing-invalid claims. "
                        "Return a corrected diagnosis using only existing evidence ids, exact "
                        "evidence quotes or values, and a cause that precedes the symptom."
                    ),
                }
            )
            try:
                retry_result = self._call_model(
                    "DIAGNOSE",
                    "diagnose",
                    {
                        "context_json": json.dumps(
                            feedback_context, indent=2, sort_keys=True, default=str
                        )
                    },
                    DiagnoseOutput,
                    extra_validator=self._validate_diagnose_output,
                    is_diagnosis=True,
                )
                diagnose_usage = diagnose_usage + retry_result.usage
                diagnose_attempts += retry_result.attempts
                final_model_result = retry_result
                output = self._prepare_diagnose_output(retry_result.value)
                report = verify_diagnosis_output(
                    output, self.evidence_store, incident=self.incident
                )
            except TokenBudgetExceeded as exc:
                self._emit(
                    "VERIFY",
                    state="DIAGNOSE",
                    status="fallback",
                    decision_summary="Verifier requested one DIAGNOSE retry, but token budget was exhausted.",
                    error={"type": type(exc).__name__, "message": redact_text(str(exc))[:300]},
                    attributes={"retry_requested": True, "retry_used": False},
                )
            except ModelCallFailed as exc:
                self._emit(
                    "VERIFY",
                    state="DIAGNOSE",
                    status="fallback",
                    decision_summary="Verifier requested one DIAGNOSE retry, but the retry failed validation.",
                    error={"type": type(exc).__name__, "message": redact_text(str(exc))[:300]},
                    attributes={"retry_requested": True, "retry_used": False},
                )
        output = apply_verified_quotes(output, report)
        if any(claim.status == "unsupported" for claim in report.claims):
            output = prune_unsupported_claims(output, report)
        failed_details = self._failed_run_details()
        if failed_details:
            needs_repair = bool(
                report.root_unsupported
                or (
                    output.verdict in (Verdict.confirmed, Verdict.probable)
                    and (
                        not output.root_cause.evidence_ids
                        or not output.affected_assets
                    )
                )
            )
            if needs_repair:
                fallback = self._evidence_based_output(
                    details=failed_details,
                    reason=(
                        "DIAGNOSE output did not establish a valid real-incident "
                        "diagnosis from gathered evidence"
                    ),
                )
                if fallback is not None:
                    self._fallback_used = True
                    self._fallback_reason = (
                        "DIAGNOSE output did not establish a valid real-incident "
                        "diagnosis from gathered evidence"
                    )
                    preserve_root = bool(
                        output.verdict not in (Verdict.no_incident, Verdict.false_alarm)
                        and not report.root_unsupported
                        and output.root_cause.evidence_ids
                    )
                    if preserve_root:
                        update = {
                            "verdict": Verdict.confirmed,
                            "incident_status": IncidentStatus.real_incident,
                        }
                        if not output.affected_assets:
                            update["affected_assets"] = fallback.affected_assets
                        if not output.causal_chain:
                            update["causal_chain"] = fallback.causal_chain
                        if not output.timeline:
                            update["timeline"] = fallback.timeline
                        if not output.missing_evidence:
                            update["missing_evidence"] = fallback.missing_evidence
                        if output.root_cause.onset_at is None:
                            update["root_cause"] = output.root_cause.model_copy(
                                update={"onset_at": fallback.root_cause.onset_at}
                            )
                        output = output.model_copy(update=update)
                    else:
                        output = fallback
                    report = verify_diagnosis_output(
                        output, self.evidence_store, incident=self.incident
                    )
        elif report.root_unsupported and output.verdict != Verdict.inconclusive:
            sanitized_root = RootCause(
                summary="Root cause claim was not supported by verified evidence.",
                component="unknown",
                mechanism="unsupported root-cause claim removed",
                trigger="unknown",
                onset_at=output.root_cause.onset_at,
                evidence_ids=[],
                evidence_quote="",
            )
            output = output.model_copy(
                update={"root_cause": sanitized_root, "verdict": Verdict.inconclusive}
            )
        self._emit(
            "VERIFY",
            state="DIAGNOSE",
            status="ok"
            if (
                report.timing_ok
                and not report.unknown_evidence_ids
                and report.unverified_claims == 0
            )
            else "warning",
            decision_summary=(
                f"Plain-code verifier checked {len(report.claims)} claims: "
                f"{report.verified_claims} verified, {report.unverified_claims} unsupported, "
                f"{len(report.pruned)} pruned, timing_ok={report.timing_ok}."
            ),
            evidence_ids=list(self.evidence_order),
            tokens=TokenUsage(),
            latency_ms=0.0,
            model=None,
            attributes={
                "retry_used": retry_used,
                "verified_claims": report.verified_claims,
                "unverified_claims": report.unverified_claims,
                "unknown_evidence_ids": report.unknown_evidence_ids,
                "timing_ok": report.timing_ok,
                "timing_message": report.timing_message,
                "cause_time": report.cause_time,
                "symptom_time": report.symptom_time,
                "pruned": report.pruned,
                "open_contradictions": report.open_contradictions,
            },
        )
        skeptic = self._run_skeptic(output, report)
        if self._skeptic_validation_error is not None:
            error = self._skeptic_validation_error
            self._skeptic_validation_error = None
            return self._fail_safe_diagnosis(
                "SKEPTIC model output invalid after retry; "
                "building an inconclusive diagnosis from gathered evidence",
                failed_state="SKEPTIC",
                error=error,
                stop_reason="model_validation_failed",
                force_inconclusive=True,
            )
        skeptic_review = {
            "root_contradictions": 0,
            "ignored_objections": 0,
            "checks": [],
        }
        if skeptic is not None:
            output, report, skeptic_review = self._apply_skeptic_review(
                output, report, skeptic
            )
        output, confidence_decision = self._finalize_verified_output(
            output, report, skeptic_output=skeptic
        )
        self._emit(
            "CONFIDENCE",
            state="DIAGNOSE",
            status="ok" if not confidence_decision["inconclusive"] else "warning",
            decision_summary=(
                f"Code-computed confidence={confidence_decision['level']} "
                f"score={confidence_decision['score']:.2f}; "
                f"inconclusive={confidence_decision['inconclusive']}."
            ),
            evidence_ids=list(self.evidence_order),
            tokens=TokenUsage(),
            latency_ms=0.0,
            model=None,
            attributes={
                "confidence_level": confidence_decision["level"],
                "confidence_score": confidence_decision["score"],
                "confidence_features": confidence_decision["features"],
                "inconclusive": confidence_decision["inconclusive"],
                "force_reasons": confidence_decision["force_reasons"],
                "open_contradictions": report.open_contradictions,
                "root_contradictions": report.root_contradictions,
                "skeptic_verdict": getattr(skeptic, "verdict", None) if skeptic else None,
                "skeptic_ignored_objections": skeptic_review.get(
                    "ignored_objections", 0
                ),
                "skeptic_checks": skeptic_review.get("checks", []),
                "false_alarm_assessment": confidence_decision.get(
                    "false_alarm_assessment"
                )
                or self.false_alarm_assessment,
            },
        )
        try:
            diagnosis = self._build_diagnosis(
                output,
                final_model_result.model,
                final_model_result.latency_ms,
                diagnose_attempts,
            )
        except (ValueError, ValidationError) as exc:
            self._emit(
                "DIAGNOSE",
                state="DIAGNOSE",
                status="fallback",
                decision_summary="Synthesized diagnosis failed invariants; failing safely.",
                tokens=diagnose_usage,
                latency_ms=final_model_result.latency_ms,
                model=final_model_result.model,
                error={"type": type(exc).__name__, "message": redact_text(str(exc))[:500]},
            )
            return self._fail_safe_diagnosis(
                "synthesized diagnosis failed validation",
                failed_state="DIAGNOSE",
                error=exc,
                stop_reason="diagnosis_invariant_failed",
            )
        self._emit(
            "DIAGNOSE",
            state="DIAGNOSE",
            status="ok",
            decision_summary=(
                output.decision_summary
                or output.root_cause.summary
                or "Diagnosis synthesized."
            ),
            tokens=diagnose_usage,
            latency_ms=final_model_result.latency_ms,
            model=final_model_result.model,
            evidence_ids=list(self.evidence_order),
            attributes={
                "attempts": diagnose_attempts,
                "verdict": diagnosis.verdict.value,
                "severity": diagnosis.severity.value,
                "severity_tier": diagnosis.severity_tier,
                "confidence": diagnosis.confidence.score,
                "confidence_level": diagnosis.confidence.level.value,
                "confidence_features": confidence_decision["features"],
                "verification_retry_used": retry_used,
                "pruned_claims": list(report.pruned),
                "skeptic_verdict": getattr(skeptic, "verdict", None) if skeptic else None,
                "open_contradictions": report.open_contradictions,
                "inconclusive": confidence_decision["inconclusive"],
                "stop_reason": self.stopped_reason,
                "impact": diagnosis.impact.model_dump(mode="json")
                if diagnosis.impact
                else None,
            },
        )
        self._emit(
            "IMPACT",
            state="DIAGNOSE",
            status="ok",
            decision_summary=(
                f"First affected component {diagnosis.impact.first_affected_component}; "
                f"severity {diagnosis.impact.severity_tier} ({diagnosis.severity.value}) from business "
                f"impact, affected assets, data loss risk, ongoing state, SLA breach, and "
                f"downstream spread {diagnosis.impact.downstream_spread}."
                if diagnosis.impact
                else "Impact assessment unavailable."
            ),
            evidence_ids=list(self.evidence_order),
            tokens=TokenUsage(),
            latency_ms=0.0,
            model=None,
            attributes={
                "first_affected_component": diagnosis.impact.first_affected_component
                if diagnosis.impact
                else None,
                "upstream_impact": diagnosis.impact.upstream_impact
                if diagnosis.impact
                else [],
                "downstream_impact": diagnosis.impact.downstream_impact
                if diagnosis.impact
                else [],
                "business_impact": diagnosis.impact.business_impact
                if diagnosis.impact
                else "",
                "sla_breach": diagnosis.impact.sla_breach if diagnosis.impact else False,
                "downstream_spread": diagnosis.impact.downstream_spread
                if diagnosis.impact
                else 0,
                "severity": diagnosis.severity.value,
                "severity_tier": diagnosis.severity_tier,
                "affected_asset_count": diagnosis.impact.affected_asset_count
                if diagnosis.impact
                else 0,
                "data_loss_risk": diagnosis.impact.data_loss_risk
                if diagnosis.impact
                else "unknown",
                "ongoing": diagnosis.impact.ongoing if diagnosis.impact else None,
                "severity_policy_version": diagnosis.impact.severity_policy_version
                if diagnosis.impact
                else "",
                "severity_reasons": diagnosis.impact.severity_reasons
                if diagnosis.impact
                else [],
            },
        )
        diagnosis = self._finalize_with_recommendation(
            diagnosis, list(self.evidence_order)
        )
        return self._result(diagnosis)


def run_agent(
    incident,
    settings=None,
    llm=None,
    connector_registry=None,
    connector_context=None,
    trace_path=None,
    replay_from=None,
    record_responses_path=None,
    prompt_version=None,
    bundle_dir=None,
    human_guidance=None,
):
    agent = IncidentAgent(
        settings=settings,
        llm=llm,
        connector_registry=connector_registry,
        connector_context=connector_context,
        trace_path=trace_path,
        replay_from=replay_from,
        record_responses_path=record_responses_path,
        prompt_version=prompt_version,
        bundle_dir=bundle_dir,
    )
    return agent.run(incident, human_guidance=human_guidance)
