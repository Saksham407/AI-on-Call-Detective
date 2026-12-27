from datetime import date, datetime, time, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


def parse_datetime_value(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, date):
        result = datetime.combine(value, time.min, tzinfo=timezone.utc)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if len(text) == 10:
            try:
                result = datetime.combine(date.fromisoformat(text), time.min, tzinfo=timezone.utc)
            except ValueError:
                result = datetime.fromisoformat(text.replace("Z", "+00:00"))
        else:
            result = datetime.fromisoformat(text.replace("Z", "+00:00"))
    else:
        raise ValueError("invalid datetime value")
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


class AgentState(str, Enum):
    TRIAGE = "TRIAGE"
    HYPOTHESISE = "HYPOTHESISE"
    PLAN_TESTS = "PLAN_TESTS"
    GATHER = "GATHER"
    EVALUATE = "EVALUATE"
    DIAGNOSE = "DIAGNOSE"
    RECOMMEND = "RECOMMEND"


class HypothesisStatus(str, Enum):
    active = "active"
    supported = "supported"
    refuted = "refuted"
    selected = "selected"
    rejected = "rejected"


class Verdict(str, Enum):
    confirmed = "confirmed"
    probable = "probable"
    no_incident = "no_incident"
    false_alarm = "false_alarm"
    inconclusive = "inconclusive"


class IncidentStatus(str, Enum):
    real_incident = "real_incident"
    false_alarm = "false_alarm"
    unsure = "unsure"


class RootCauseCertainty(str, Enum):
    confirmed = "confirmed"
    probable = "probable"
    unknown = "unknown"


class FailureDomain(str, Enum):
    data_pipeline = "data_pipeline"
    schema_contract = "schema_contract"
    sql_transformation = "sql_transformation"
    gcp_service_config = "gcp_service_config"
    auth_permissions_connectivity = "auth_permissions_connectivity"
    infrastructure_config_change = "infrastructure_config_change"
    api_rate_limit_dependency = "api_rate_limit_dependency"
    data_quality = "data_quality"
    application_code = "application_code"
    unknown = "unknown"
    data = "data_pipeline"

    @classmethod
    def _missing_(cls, value):
        if not isinstance(value, str):
            return None
        key = (
            value.strip()
            .lower()
            .replace("/", "_")
            .replace(" ", "_")
            .replace("-", "_")
        )
        aliases = {
            "pipeline": "data_pipeline",
            "data": "data_pipeline",
            "data_pipeline": "data_pipeline",
            "schema": "schema_contract",
            "contract": "schema_contract",
            "schema_contract": "schema_contract",
            "sql": "sql_transformation",
            "sql_transform": "sql_transformation",
            "transformation": "sql_transformation",
            "sql_transformation": "sql_transformation",
            "gcp": "gcp_service_config",
            "gcp_service": "gcp_service_config",
            "gcp_service_or_config": "gcp_service_config",
            "gcp_service_config": "gcp_service_config",
            "gcp_degradation_misconfiguration": "gcp_service_config",
            "auth": "auth_permissions_connectivity",
            "permissions": "auth_permissions_connectivity",
            "connectivity": "auth_permissions_connectivity",
            "network": "auth_permissions_connectivity",
            "security": "auth_permissions_connectivity",
            "database_permissions": "auth_permissions_connectivity",
            "auth_permissions_connectivity": "auth_permissions_connectivity",
            "infrastructure": "infrastructure_config_change",
            "configuration": "infrastructure_config_change",
            "config": "infrastructure_config_change",
            "infra_config": "infrastructure_config_change",
            "infrastructure_config_change": "infrastructure_config_change",
            "dependency": "api_rate_limit_dependency",
            "capacity": "api_rate_limit_dependency",
            "api": "api_rate_limit_dependency",
            "rate_limit": "api_rate_limit_dependency",
            "api_rate_limiting": "api_rate_limit_dependency",
            "api_rate_limit_dependency": "api_rate_limit_dependency",
            "data_quality": "data_quality",
            "source_data_quality": "data_quality",
            "application": "application_code",
            "code": "application_code",
            "application_code": "application_code",
            "other": "unknown",
            "other_unknown": "unknown",
            "none": "unknown",
            "unknown": "unknown",
        }
        target = aliases.get(key)
        return cls(target) if target else None


class Severity(str, Enum):
    critical = "critical"
    high = "high"
    medium = "medium"
    low = "low"
    info = "info"


class ConfidenceLevel(str, Enum):
    high = "high"
    medium = "medium"
    low = "low"


class TimelinePhase(str, Enum):
    onset = "onset"
    propagation = "propagation"
    detection = "detection"
    mitigation = "mitigation"
    unknown = "unknown"


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def __add__(self, other):
        if other is None:
            return self
        return TokenUsage(
            prompt_tokens=self.prompt_tokens + int(other.prompt_tokens),
            completion_tokens=self.completion_tokens + int(other.completion_tokens),
            total_tokens=self.total_tokens + int(other.total_tokens),
        )


class IncidentContext(BaseModel):
    incident_id: str
    services: list[str] = Field(default_factory=list)
    assets: list[str] = Field(default_factory=list)
    symptom: str
    severity: Severity | None = None
    window_start: datetime | None = None
    window_end: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if not isinstance(data, dict):
            return data
        value = dict(data)
        window = value.pop("window", None)
        if isinstance(window, dict):
            value.setdefault("window_start", window.get("start"))
            value.setdefault("window_end", window.get("end"))
        if isinstance(value.get("services"), str):
            value["services"] = [value["services"]]
        if isinstance(value.get("assets"), str):
            value["assets"] = [value["assets"]]
        if "affected_assets" in value and "assets" not in value:
            value["assets"] = value["affected_assets"]
        if value.get("severity") is None:
            metadata = value.get("metadata") or {}
            candidate = None
            if isinstance(metadata, dict):
                candidate = metadata.get("severity") or metadata.get("signal_severity")
                if candidate is None and isinstance(metadata.get("signal"), dict):
                    signal_meta = metadata["signal"]
                    candidate = signal_meta.get("severity")
                    if candidate is None and isinstance(signal_meta.get("attributes"), dict):
                        candidate = signal_meta["attributes"].get("severity")
            if candidate is None:
                candidate = value.get("signal_severity")
            if candidate is not None:
                candidate_text = str(candidate).strip().lower()
                valid = {item.value for item in Severity}
                value["severity"] = candidate_text if candidate_text in valid else None
        return value

    @field_validator("window_start", "window_end", mode="before")
    @classmethod
    def _parse_dt(cls, value):
        return parse_datetime_value(value)


class Evidence(BaseModel):
    id: str
    source: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime | str | None = None
    content: Any = None
    masked_content: Any = None
    sha256: str = ""
    untrusted: bool = True

    @field_validator("timestamp", mode="before")
    @classmethod
    def _parse_timestamp(cls, value):
        if isinstance(value, str):
            return parse_datetime_value(value) or value
        return value


class TriageOutput(BaseModel):
    incident_summary: str
    primary_symptom: str
    affected_components: list[str] = Field(default_factory=list)
    initial_hypothesis_areas: list[str] = Field(default_factory=list)
    recommended_connectors: list[str] = Field(default_factory=list)
    playbook_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if not isinstance(data, dict):
            return data
        value = dict(data)
        for key in (
            "affected_components",
            "initial_hypothesis_areas",
            "recommended_connectors",
            "playbook_ids",
        ):
            if isinstance(value.get(key), str):
                value[key] = [value[key]]
        for alias in ("playbooks", "playbook", "selected_playbooks"):
            if alias in value and "playbook_ids" not in value:
                raw = value[alias]
                if isinstance(raw, list):
                    ids = []
                    for item in raw:
                        if isinstance(item, dict) and item.get("id"):
                            ids.append(str(item["id"]))
                        elif isinstance(item, str):
                            ids.append(item)
                    value["playbook_ids"] = ids
                elif isinstance(raw, str):
                    value["playbook_ids"] = [raw]
        if "areas" in value and "initial_hypothesis_areas" not in value:
            value["initial_hypothesis_areas"] = value["areas"]
        if "components" in value and "affected_components" not in value:
            value["affected_components"] = value["components"]
        if "connectors" in value and "recommended_connectors" not in value:
            value["recommended_connectors"] = value["connectors"]
        if "summary" in value and "incident_summary" not in value:
            value["incident_summary"] = value["summary"]
        if "symptom" in value and "primary_symptom" not in value:
            value["primary_symptom"] = value["symptom"]
        return value


class Hypothesis(BaseModel):
    id: str
    statement: str
    failure_domain: FailureDomain
    component: str
    mechanism: str
    trigger: str | None = None
    predictions: list[str] = Field(min_length=1)
    disproof: list[str] = Field(min_length=1)
    is_no_incident: bool = False
    prior: float = Field(default=0.5, ge=0.0, le=1.0)
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    score: float = Field(default=0.0, ge=0.0, le=1.0)
    status: HypothesisStatus = HypothesisStatus.active
    rejection_reason: str | None = None
    generator: str = "llm"

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if not isinstance(data, dict):
            return data
        value = dict(data)
        for alias in ("predicted_observations", "predicts", "predictions"):
            if alias in value and "predictions" not in value:
                value["predictions"] = value[alias]
        if "predictions" in value and isinstance(value["predictions"], str):
            value["predictions"] = [value["predictions"]]
        for alias in (
            "falsifiers",
            "disproofs",
            "what_would_disprove_it",
            "falsification",
            "disproved_by",
        ):
            if alias in value and "disproof" not in value:
                value["disproof"] = value[alias]
        if "disproof" in value and isinstance(value["disproof"], str):
            value["disproof"] = [value["disproof"]]
        if "domain" in value and "failure_domain" not in value:
            value["failure_domain"] = value["domain"]
        if "no_incident" in value and "is_no_incident" not in value:
            value["is_no_incident"] = value["no_incident"]
        if "hypothesis" in value and "statement" not in value:
            value["statement"] = value["hypothesis"]
        return value


class HypothesiseOutput(BaseModel):
    hypotheses: list[Hypothesis]

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if isinstance(data, list):
            return {"hypotheses": data}
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if "hypotheses" not in value and "candidates" in value:
            value["hypotheses"] = value["candidates"]
        hypotheses = value.get("hypotheses")
        if isinstance(hypotheses, list):
            normalized = []
            for index, item in enumerate(hypotheses):
                if isinstance(item, dict):
                    item = dict(item)
                    if not item.get("id"):
                        item["id"] = f"hyp-{index + 1}"
                normalized.append(item)
            value["hypotheses"] = normalized
        return value

    @model_validator(mode="after")
    def _validate_set(self):
        if len(self.hypotheses) < 3:
            raise ValueError("at least three competing hypotheses are required")
        ids = [item.id for item in self.hypotheses]
        if len(set(ids)) != len(ids):
            raise ValueError("hypothesis ids must be unique")
        if not any(item.is_no_incident for item in self.hypotheses):
            raise ValueError("one hypothesis must represent no real incident")
        return self


class PlannedToolCall(BaseModel):
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    rationale: str = ""
    discriminates: dict[str, str] = Field(default_factory=dict)
    separation_score: float = 0.0
    targets: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if "tool_name" in value and "tool" not in value:
            value["tool"] = value["tool_name"]
        if "connector" in value and "tool" not in value:
            value["tool"] = value["connector"]
        if "args" in value and "arguments" not in value:
            value["arguments"] = value["args"]
        if "why" in value and "rationale" not in value:
            value["rationale"] = value["why"]
        if "separates" in value and "discriminates" not in value:
            value["discriminates"] = value["separates"]
        if isinstance(value.get("arguments"), str):
            try:
                import json

                value["arguments"] = json.loads(value["arguments"])
            except Exception:
                pass
        if isinstance(value.get("arguments"), dict):
            arguments = dict(value["arguments"])
            for meta_key in (
                "rationale",
                "why",
                "discriminates",
                "separates",
                "separation_score",
                "targets",
            ):
                if meta_key in arguments and meta_key not in value:
                    value[meta_key] = arguments.pop(meta_key)
            value["arguments"] = arguments
        discriminates = value.get("discriminates")
        if isinstance(discriminates, list):
            mapped = {}
            for item in discriminates:
                if isinstance(item, dict):
                    hypothesis_id = item.get("hypothesis_id") or item.get("id")
                    outcome = item.get("expected_outcome") or item.get("outcome") or item.get("prediction")
                    if hypothesis_id:
                        mapped[str(hypothesis_id)] = str(outcome or "")
            value["discriminates"] = mapped
        if isinstance(value.get("discriminates"), dict):
            value["discriminates"] = {
                str(key): str(item) for key, item in value["discriminates"].items()
            }
        if isinstance(value.get("targets"), str):
            value["targets"] = [value["targets"]]
        return value


class PlanTestsOutput(BaseModel):
    decision_summary: str = ""
    tool_call: PlannedToolCall

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if "tool_call" not in value and "tool" in value:
            tool_call = {
                key: value.get(key)
                for key in (
                    "tool",
                    "arguments",
                    "rationale",
                    "discriminates",
                    "separation_score",
                    "targets",
                )
                if key in value
            }
            value["tool_call"] = tool_call
        if not value.get("decision_summary"):
            tool_call = value.get("tool_call") or {}
            if isinstance(tool_call, dict) and tool_call.get("rationale"):
                value["decision_summary"] = str(tool_call["rationale"])
        return value


class HypothesisEvaluation(BaseModel):
    hypothesis_id: str
    status: HypothesisStatus
    score: float = Field(default=0.0, ge=0.0, le=1.0)
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    rationale: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if "id" in value and "hypothesis_id" not in value:
            value["hypothesis_id"] = value["id"]
        if "hypothesis" in value and "hypothesis_id" not in value:
            value["hypothesis_id"] = value["hypothesis"]
        if isinstance(value.get("status"), str):
            value["status"] = value["status"].strip().lower()
        if "supporting_evidence" in value and "supporting_evidence_ids" not in value:
            value["supporting_evidence_ids"] = value["supporting_evidence"]
        if "support" in value and "supporting_evidence_ids" not in value:
            value["supporting_evidence_ids"] = value["support"]
        if "evidence_for" in value and "supporting_evidence_ids" not in value:
            value["supporting_evidence_ids"] = value["evidence_for"]
        if "contradicting_evidence" in value and "contradicting_evidence_ids" not in value:
            value["contradicting_evidence_ids"] = value["contradicting_evidence"]
        if "contradictions" in value and "contradicting_evidence_ids" not in value:
            value["contradicting_evidence_ids"] = value["contradictions"]
        if "evidence_against" in value and "contradicting_evidence_ids" not in value:
            value["contradicting_evidence_ids"] = value["evidence_against"]
        if "gaps" in value and "missing_evidence" not in value:
            value["missing_evidence"] = value["gaps"]
        for key in ("supporting_evidence_ids", "contradicting_evidence_ids", "missing_evidence"):
            if isinstance(value.get(key), str):
                value[key] = [value[key]]
        return value


class EvaluateOutput(BaseModel):
    decision_summary: str = ""
    evaluations: list[HypothesisEvaluation]
    stop: bool = False
    selected_hypothesis_id: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if "evaluations" not in value and "hypotheses" in value:
            value["evaluations"] = value["hypotheses"]
        return value


class RootCause(BaseModel):
    summary: str
    component: str
    mechanism: str
    trigger: str = "unknown"
    onset_at: datetime | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_quote: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize_quote(cls, data):
        if isinstance(data, dict):
            value = dict(data)
            for alias in ("quote", "excerpt", "source_quote", "evidence_value"):
                if alias in value and "evidence_quote" not in value:
                    value["evidence_quote"] = value[alias]
            return value
        return data

    @field_validator("onset_at", mode="before")
    @classmethod
    def _parse_onset(cls, value):
        return parse_datetime_value(value)


class CausalStep(BaseModel):
    step: int = Field(ge=1)
    claim: str
    component: str
    mechanism: str
    at: datetime | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_quote: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize_quote(cls, data):
        if isinstance(data, dict):
            value = dict(data)
            for alias in ("quote", "excerpt", "source_quote", "evidence_value"):
                if alias in value and "evidence_quote" not in value:
                    value["evidence_quote"] = value[alias]
            return value
        return data

    @field_validator("at", mode="before")
    @classmethod
    def _parse_at(cls, value):
        return parse_datetime_value(value)


class TimelineEntry(BaseModel):
    timestamp: datetime
    phase: TimelinePhase = TimelinePhase.unknown
    description: str
    service: str | None = None
    asset: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_quote: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if not isinstance(data, dict):
            return data
        value = dict(data)
        for alias in ("quote", "excerpt", "source_quote", "evidence_value"):
            if alias in value and "evidence_quote" not in value:
                value["evidence_quote"] = value[alias]
        if "time" in value and "timestamp" not in value:
            value["timestamp"] = value["time"]
        if isinstance(value.get("phase"), str):
            phase = value["phase"].strip().lower()
            aliases = {
                "start": "onset",
                "begin": "onset",
                "started": "onset",
                "detect": "detection",
                "detected": "detection",
                "mitigate": "mitigation",
                "mitigated": "mitigation",
                "resolved": "mitigation",
                "propagated": "propagation",
            }
            value["phase"] = aliases.get(phase, phase)
        return value

    @field_validator("timestamp", mode="before")
    @classmethod
    def _parse_timestamp(cls, value):
        return parse_datetime_value(value)


class AffectedAsset(BaseModel):
    asset: str
    service: str | None = None
    impact: str
    first_seen: datetime | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_quote: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize_quote(cls, data):
        if isinstance(data, dict):
            value = dict(data)
            for alias in ("quote", "excerpt", "source_quote", "evidence_value"):
                if alias in value and "evidence_quote" not in value:
                    value["evidence_quote"] = value[alias]
            return value
        return data

    @field_validator("first_seen", mode="before")
    @classmethod
    def _parse_first_seen(cls, value):
        return parse_datetime_value(value)


class Confidence(BaseModel):
    level: ConfidenceLevel
    score: float = Field(ge=0.0, le=1.0)
    reasons: list[str] = Field(min_length=1)


class RejectedHypothesis(BaseModel):
    hypothesis_id: str
    statement: str
    failure_domain: FailureDomain
    component: str
    reason_rejected: str
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    score_at_rejection: float = Field(default=0.0, ge=0.0, le=1.0)
    evidence_quote: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize_quote(cls, data):
        if isinstance(data, dict):
            value = dict(data)
            for alias in ("quote", "excerpt", "source_quote", "evidence_value"):
                if alias in value and "evidence_quote" not in value:
                    value["evidence_quote"] = value[alias]
            return value
        return data


class MissingEvidence(BaseModel):
    description: str
    importance: Literal["high", "medium", "low"]
    would_change_verdict: bool
    attempted_sources: list[str] = Field(default_factory=list)
    related_hypothesis_ids: list[str] = Field(default_factory=list)
    how_to_get: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize_how_to_get(cls, data):
        if isinstance(data, dict):
            value = dict(data)
            for alias in ("how_to_obtain", "next_step", "remediation", "how"):
                if alias in value and "how_to_get" not in value:
                    value["how_to_get"] = value[alias]
            return value
        return data


class RemediationType(str, Enum):
    code = "code"
    config = "config"
    infrastructure = "infrastructure"
    permission = "permission"
    data_correction = "data_correction"
    wait = "wait"
    escalate = "escalate"

    @classmethod
    def _missing_(cls, value):
        if not isinstance(value, str):
            return None
        key = value.strip().lower().replace("-", "_").replace(" ", "_")
        aliases = {
            "data_correction": "data_correction",
            "datacorrection": "data_correction",
            "data_fix": "data_correction",
            "code_change": "code",
            "config_change": "config",
            "configuration": "config",
            "infra": "infrastructure",
            "permissions": "permission",
            "role": "permission",
        }
        target = aliases.get(key)
        return cls(target) if target else None


class ClaimCitation(BaseModel):
    field: str = ""
    claim: str
    evidence_ids: list[str] = Field(min_length=1)
    evidence_quote: str = ""


class TempCopyCheck(BaseModel):
    checked: bool = False
    applies: bool | None = None
    temp_copy_only: bool = True
    real_repo_unchanged: bool | None = None
    target_file: str = ""
    detail: str = ""


class RecommendationOption(BaseModel):
    id: str
    type: RemediationType
    title: str
    label: str = ""
    verify_check: str = ""
    target_file: str = ""
    target_setting: str = ""
    diff: str = ""
    diff_label: str = "NOT APPLIED"
    applied: bool = False
    why: str
    risks: list[str] = Field(default_factory=list)
    impacted_components: list[str] = Field(default_factory=list)
    validation_steps: list[str] = Field(default_factory=list)
    rollback_steps: list[str] = Field(default_factory=list)
    if_nothing_done: str
    citations: list[ClaimCitation] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    safe: bool = True
    unsafe_reason: str = ""
    diff_withheld: bool = False
    temp_copy_check: TempCopyCheck | None = None

    @model_validator(mode="after")
    def _validate_option(self):
        if self.applied:
            raise ValueError("recommendation diffs are never applied")
        if self.diff_label != "NOT APPLIED":
            raise ValueError("recommendation diff must be labelled NOT APPLIED")
        if not str(self.diff or "").startswith("NOT APPLIED"):
            raise ValueError("recommendation diff must start with NOT APPLIED")
        if not (str(self.target_file or "").strip() or str(self.target_setting or "").strip()):
            raise ValueError("recommendation requires a target file or setting")
        if not str(self.why or "").strip():
            raise ValueError("recommendation requires why")
        if not str(self.if_nothing_done or "").strip():
            raise ValueError("recommendation requires if_nothing_done")
        if not self.risks:
            raise ValueError("recommendation requires at least one risk")
        if not self.citations:
            raise ValueError("recommendation requires cited evidence")
        if not self.safe and not str(self.unsafe_reason or "").strip():
            raise ValueError("unsafe recommendation requires unsafe_reason")
        return self


class NextCheck(BaseModel):
    id: str
    description: str
    why: str
    how_to_get: str = ""
    source: str = ""
    attempted_sources: list[str] = Field(default_factory=list)
    related_hypothesis_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_quote: str = ""


class ModelRecommendationProposal(BaseModel):
    type: RemediationType
    title: str = ""
    target_file: str = ""
    target_setting: str = ""
    diff: str = ""
    why: str = ""
    risks: list[str] = Field(default_factory=list)
    impacted_components: list[str] = Field(default_factory=list)
    validation_steps: list[str] = Field(default_factory=list)
    rollback_steps: list[str] = Field(default_factory=list)
    if_nothing_done: str = ""
    citations: list[ClaimCitation] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_quote: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if "type" not in value:
            for alias in ("remediation_type", "option_type", "kind"):
                if alias in value:
                    value["type"] = value[alias]
                    break
        if "target_file" not in value:
            for alias in ("file", "path", "repository_file", "target_path"):
                if alias in value:
                    value["target_file"] = value[alias]
                    break
        if "target_setting" not in value:
            for alias in ("setting", "config_setting", "setting_path"):
                if alias in value:
                    value["target_setting"] = value[alias]
                    break
        if "diff" not in value:
            for alias in ("proposed_diff", "patch"):
                if alias in value:
                    value["diff"] = value[alias]
                    break
        if "why" not in value:
            for alias in ("why_it_addresses_cause", "rationale", "reason"):
                if alias in value:
                    value["why"] = value[alias]
                    break
        if "if_nothing_done" not in value:
            for alias in ("if_nothing_done_happens", "consequence_if_unchanged", "if_not_done"):
                if alias in value:
                    value["if_nothing_done"] = value[alias]
                    break
        for key in ("risks", "impacted_components", "validation_steps", "rollback_steps"):
            if key in value and isinstance(value[key], str):
                value[key] = [value[key]]
        if isinstance(value.get("citations"), dict):
            value["citations"] = [value["citations"]]
        return value


class ModelRecommendationOutput(BaseModel):
    options: list[ModelRecommendationProposal] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _normalize_root(cls, data):
        if isinstance(data, list):
            return {"options": data}
        if isinstance(data, dict):
            for key in ("recommendations", "proposals", "recommended_options", "options"):
                if key in data:
                    options = data[key]
                    if isinstance(options, dict):
                        options = [options]
                    if isinstance(options, list):
                        return {"options": options}
            if "type" in data or "target_file" in data or "target_setting" in data:
                return {"options": [data]}
            return {"options": []}
        return data


class ImpactAssessment(BaseModel):
    first_affected_component: str = "unknown"
    upstream_impact: list[str] = Field(default_factory=list)
    downstream_impact: list[str] = Field(default_factory=list)
    business_impact: str = ""
    business_impact_level: str = "unknown"
    sla_breach: bool = False
    downstream_spread: int = 0
    affected_asset_count: int = 0
    data_loss_risk: str = "unknown"
    ongoing: bool | None = None
    severity: Severity = Severity.info
    severity_tier: str = "SEV4"
    severity_policy_version: str = ""
    severity_score: float = 0.0
    severity_reasons: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if isinstance(value.get("business_impact"), bool):
            value["business_impact"] = str(value["business_impact"]).lower()
        if isinstance(value.get("sla_breach"), str):
            lowered = value["sla_breach"].strip().lower()
            value["sla_breach"] = lowered in {"true", "yes", "1", "breached", "breach"}
        if isinstance(value.get("downstream_spread"), str):
            try:
                value["downstream_spread"] = int(value["downstream_spread"])
            except ValueError:
                pass
        for key in ("upstream_impact", "downstream_impact"):
            if isinstance(value.get(key), str):
                value[key] = [value[key]]
        if "first_affected" in value and "first_affected_component" not in value:
            value["first_affected_component"] = value["first_affected"]
        if "sla_breached" in value and "sla_breach" not in value:
            value["sla_breach"] = value["sla_breached"]
        return value


class DiagnoseOutput(BaseModel):
    verdict: Verdict
    failure_domain: FailureDomain
    severity: Severity
    root_cause: RootCause
    causal_chain: list[CausalStep] = Field(default_factory=list)
    timeline: list[TimelineEntry] = Field(default_factory=list)
    affected_assets: list[AffectedAsset] = Field(default_factory=list)
    confidence: Confidence
    rejected_hypotheses: list[RejectedHypothesis] = Field(default_factory=list)
    missing_evidence: list[MissingEvidence] = Field(default_factory=list)
    impact: ImpactAssessment | None = None
    incident_status: IncidentStatus | None = None
    root_cause_certainty: RootCauseCertainty | None = None
    decision_summary: str = ""

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if not isinstance(data, dict):
            return data
        value = dict(data)
        if isinstance(value.get("root_cause"), str):
            value["root_cause"] = {
                "summary": value["root_cause"],
                "component": "unknown",
                "mechanism": "unknown",
                "trigger": "unknown",
                "onset_at": None,
                "evidence_ids": [],
            }
        if isinstance(value.get("confidence"), str):
            value["confidence"] = {
                "level": "medium",
                "score": 0.5,
                "reasons": [value["confidence"]],
            }
        if value.get("verdict") == "insufficient_evidence":
            value["verdict"] = "inconclusive"
        if value.get("impact") is None:
            impact_fields = {
                key: value.pop(key)
                for key in (
                    "first_affected_component",
                    "upstream_impact",
                    "downstream_impact",
                    "business_impact",
                    "sla_breach",
                    "downstream_spread",
                )
                if key in value
            }
            if impact_fields:
                value["impact"] = impact_fields
        return value


class SkepticChallenge(BaseModel):
    target: str = ""
    claim: str = ""
    objection: str = ""
    reason: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    severity: str = "unsupported"
    missing_check: str = ""
    check_tool: str = ""
    check_arguments: dict = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if isinstance(data, str):
            return {"objection": data, "reason": data}
        if not isinstance(data, dict):
            return {"objection": str(data)}
        value = dict(data)
        for alias in ("path", "claim_id", "target_claim", "field", "location"):
            if alias in value and "target" not in value:
                value["target"] = value[alias]
        for alias in ("issue", "message", "description", "problem", "explanation"):
            if alias in value and "objection" not in value:
                value["objection"] = value[alias]
        if not value.get("objection") and value.get("reason"):
            value["objection"] = value["reason"]
        if not value.get("reason") and value.get("objection"):
            value["reason"] = value["objection"]
        if not value.get("claim") and value.get("objection"):
            value["claim"] = value["objection"]
        evidence_ids = value.get("evidence_ids")
        if evidence_ids is None:
            evidence_ids = value.get("evidence_id")
        if isinstance(evidence_ids, str):
            value["evidence_ids"] = [evidence_ids]
        elif evidence_ids is not None:
            value["evidence_ids"] = list(evidence_ids)
        for alias in (
            "check",
            "named_check",
            "needed_check",
            "suggested_check",
            "missing_evidence_check",
        ):
            if alias in value and not value.get("missing_check"):
                value["missing_check"] = value[alias]
        if isinstance(value.get("missing_check"), dict):
            check = dict(value["missing_check"])
            value["missing_check"] = str(
                check.get("description")
                or check.get("query")
                or check.get("sql")
                or check.get("name")
                or ""
            )
            if not value.get("check_tool"):
                value["check_tool"] = (
                    check.get("tool") or check.get("connector") or ""
                )
            if not value.get("check_arguments"):
                value["check_arguments"] = (
                    check.get("arguments")
                    or check.get("args")
                    or (
                        {"sql": check.get("sql")}
                        if check.get("sql")
                        else {}
                    )
                )
        for alias in ("tool", "check_connector", "verification_tool"):
            if alias in value and not value.get("check_tool"):
                value["check_tool"] = value[alias]
        for alias in ("arguments", "tool_arguments", "check_args", "args"):
            if alias in value and not value.get("check_arguments"):
                value["check_arguments"] = value[alias]
        if isinstance(value.get("check_tool"), str):
            value["check_tool"] = value["check_tool"].strip()
        if value.get("check_arguments") is None:
            value["check_arguments"] = {}
        if not isinstance(value.get("check_arguments"), dict):
            value["check_arguments"] = {"sql": str(value["check_arguments"])}
        return value


class SkepticOutput(BaseModel):
    assessment: str = ""
    verdict: str = "unresolved"
    contradictions: list[SkepticChallenge] = Field(default_factory=list)
    unsupported_claims: list[SkepticChallenge] = Field(default_factory=list)
    missing_evidence: list[MissingEvidence] = Field(default_factory=list)
    residual_uncertainty: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data):
        if not isinstance(data, dict):
            return {"assessment": str(data or "")}
        value = dict(data)
        for alias in ("summary", "skeptic_summary", "conclusion"):
            if alias in value and "assessment" not in value:
                value["assessment"] = value[alias]
        for alias in ("objections", "counter_evidence", "counterexamples", "conflicts"):
            if "contradictions" not in value and alias in value:
                value["contradictions"] = value[alias]
        for alias in ("flaws", "issues", "refuted_claims", "weak_claims"):
            if "unsupported_claims" not in value and alias in value:
                value["unsupported_claims"] = value[alias]
        if "verdict" not in value and "supported" in value:
            value["verdict"] = "uncontradicted" if value.get("supported") else "refuted"
        for key in ("contradictions", "unsupported_claims"):
            items = value.get(key)
            if items is None:
                continue
            if isinstance(items, str):
                items = [items]
            elif isinstance(items, dict):
                mapped = []
                for target, objection in items.items():
                    if isinstance(objection, dict):
                        item = dict(objection)
                        item.setdefault("target", target)
                    else:
                        item = {"target": target, "objection": str(objection)}
                    mapped.append(item)
                items = mapped
            value[key] = list(items or [])
        extra_challenges = value.pop("challenges", None)
        if isinstance(extra_challenges, (str, dict)):
            extra_challenges = [extra_challenges]
        for item in extra_challenges or []:
            severity = ""
            if isinstance(item, dict):
                severity = str(item.get("severity") or item.get("type") or "").lower()
            target_key = (
                "contradictions"
                if "contradict" in severity
                else "unsupported_claims"
            )
            bucket = value.setdefault(target_key, [])
            if isinstance(bucket, list):
                bucket.append(item)
        gaps = value.get("missing_evidence")
        if isinstance(gaps, str):
            gaps = [gaps]
        normalized_gaps = []
        for item in gaps or []:
            if isinstance(item, str):
                normalized_gaps.append(
                    {
                        "description": item,
                        "importance": "medium",
                        "would_change_verdict": True,
                        "attempted_sources": [],
                        "related_hypothesis_ids": [],
                        "how_to_get": "",
                    }
                )
            elif isinstance(item, dict):
                gap = dict(item)
                gap.setdefault("importance", "medium")
                gap.setdefault("would_change_verdict", True)
                if not gap.get("description"):
                    for alias in ("text", "gap", "item", "what"):
                        if gap.get(alias):
                            gap["description"] = gap[alias]
                            break
                normalized_gaps.append(gap)
        if gaps is not None:
            value["missing_evidence"] = normalized_gaps
        uncertainty = value.get("residual_uncertainty")
        if isinstance(uncertainty, str):
            value["residual_uncertainty"] = [uncertainty]
        return value


class DiagnosisWindow(BaseModel):
    start: datetime | None = None
    end: datetime | None = None

    @field_validator("start", "end", mode="before")
    @classmethod
    def _parse_window(cls, value):
        return parse_datetime_value(value)


class DiagnosisMetadata(BaseModel):
    pipeline_version: str = "1.0"
    generator: str = "none"
    llm_used: bool = False
    signal_count: int = 0
    duration_ms: float = 0.0
    stop_reason: str = ""
    tool_calls: int = 0
    tokens_used: int = 0
    model: str = ""
    prompt_version: str = "v1"
    seed: int | None = None
    replay: bool = False
    hypotheses_count: int = 0
    tokens_by_step: dict[str, int] = Field(default_factory=dict)
    source_data_range: dict[str, Any] | None = None
    rounds: int = 0
    git_repo: str | None = None
    git_repo_verified: bool | None = None
    setting_history: list[dict[str, Any]] = Field(default_factory=list)
    signal_groups: list[dict[str, Any]] = Field(default_factory=list)
    rejected_write_attempts: list[dict[str, Any]] = Field(default_factory=list)
    flagged_evidence_ids: list[str] = Field(default_factory=list)
    false_alarm_assessment: dict[str, Any] = Field(default_factory=dict)
    incident_status: IncidentStatus | None = None
    root_cause_certainty: RootCauseCertainty | None = None
    error: dict[str, Any] | None = None
    validation_errors: list[str] = Field(default_factory=list)
    fallback: bool = False
    fallback_reason: str = ""
    llm_successes: int = 0
    run_analysis: dict[str, Any] = Field(default_factory=dict)
    upstream_inspection: dict[str, Any] = Field(default_factory=dict)
    missing_run_references: list[dict[str, Any]] = Field(default_factory=list)


class Diagnosis(BaseModel):
    schema_version: str = "1.0"
    incident_id: str
    trace_id: str
    generated_at: datetime
    window: DiagnosisWindow = Field(default_factory=DiagnosisWindow)
    verdict: Verdict
    failure_domain: FailureDomain
    severity: Severity
    severity_tier: str = "SEV4"
    incident_status: IncidentStatus | None = None
    root_cause_certainty: RootCauseCertainty | None = None
    root_cause: RootCause
    causal_chain: list[CausalStep] = Field(default_factory=list)
    timeline: list[TimelineEntry] = Field(default_factory=list)
    affected_assets: list[AffectedAsset] = Field(default_factory=list)
    confidence: Confidence
    rejected_hypotheses: list[RejectedHypothesis] = Field(default_factory=list)
    missing_evidence: list[MissingEvidence] = Field(default_factory=list)
    recommendations: list[RecommendationOption] = Field(default_factory=list)
    next_checks: list[NextCheck] = Field(default_factory=list)
    impact: ImpactAssessment | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    metadata: DiagnosisMetadata = Field(default_factory=DiagnosisMetadata)

    @field_validator("generated_at", mode="before")
    @classmethod
    def _parse_generated_at(cls, value):
        return parse_datetime_value(value)


class TraceEvent(BaseModel):
    schema_version: str = "1.0"
    trace_id: str
    incident_id: str
    seq: int = Field(ge=0)
    timestamp: datetime
    step: str
    state: str | None = None
    status: str = "ok"
    decision_summary: str = ""
    tool_call: dict[str, Any] | None = None
    evidence_id: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    evidence: dict[str, Any] | None = None
    tokens: TokenUsage = Field(default_factory=TokenUsage)
    latency_ms: float | None = None
    model: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    seed: int | None = None
    error: dict[str, Any] | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)

    @field_validator("timestamp", mode="before")
    @classmethod
    def _parse_timestamp(cls, value):
        return parse_datetime_value(value)


class AgentRunResult(BaseModel):
    trace_id: str
    incident_id: str
    diagnosis: Diagnosis
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    trace_events: list[TraceEvent] = Field(default_factory=list)
    trace_path: str | None = None
    model_responses_path: str | None = None
    tool_calls: int = 0
    tokens_used: int = 0
    tokens_by_step: dict[str, int] = Field(default_factory=dict)
    stopped_reason: str = ""
    replay: bool = False


def _evidence_refs(model):
    refs = []
    refs.extend(model.root_cause.evidence_ids)
    for step in model.causal_chain:
        refs.extend(step.evidence_ids)
    for entry in model.timeline:
        refs.extend(entry.evidence_ids)
    for asset in model.affected_assets:
        refs.extend(asset.evidence_ids)
    for rejected in model.rejected_hypotheses:
        refs.extend(rejected.contradicting_evidence_ids)
    for option in model.recommendations:
        refs.extend(option.evidence_ids)
        for citation in option.citations:
            refs.extend(citation.evidence_ids)
    for check in model.next_checks:
        refs.extend(check.evidence_ids)
    return refs


def validate_diagnosis(diagnosis, evidence_ids=None):
    errors = []
    known = set(evidence_ids) if evidence_ids is not None else {item.get("id") for item in diagnosis.evidence}
    for ref in _evidence_refs(diagnosis):
        if ref not in known:
            errors.append(f"unknown evidence reference: {ref}")
    if diagnosis.causal_chain:
        steps = [step.step for step in diagnosis.causal_chain]
        if steps != list(range(1, len(steps) + 1)):
            errors.append("causal_chain steps must be contiguous from 1")
        for step in diagnosis.causal_chain:
            if not step.evidence_ids:
                errors.append(f"causal step {step.step} has no evidence ids")
        times = [step.at for step in diagnosis.causal_chain if step.at is not None]
        if any(times[i] > times[i + 1] for i in range(len(times) - 1)):
            errors.append("causal_chain times must be non-decreasing")
    timestamps = [entry.timestamp for entry in diagnosis.timeline]
    if any(timestamps[i] > timestamps[i + 1] for i in range(len(timestamps) - 1)):
        errors.append("timeline must be sorted ascending")
    if diagnosis.verdict in (Verdict.confirmed, Verdict.probable):
        if not diagnosis.root_cause.evidence_ids:
            errors.append("confirmed/probable diagnosis requires root_cause evidence ids")
        if not diagnosis.affected_assets:
            errors.append("confirmed/probable diagnosis requires affected assets")
    if diagnosis.verdict == Verdict.inconclusive:
        if not diagnosis.missing_evidence:
            errors.append("inconclusive requires missing_evidence")
        if diagnosis.confidence.level not in (ConfidenceLevel.low, ConfidenceLevel.medium):
            errors.append("inconclusive requires low or medium confidence")
    if not diagnosis.confidence.reasons:
        errors.append("confidence reasons must not be empty")
    if not (0.0 <= diagnosis.confidence.score <= 1.0):
        errors.append("confidence score out of range")
    if diagnosis.recommendations:
        if not (1 <= len(diagnosis.recommendations) <= 3):
            errors.append("recommendations must contain 1 to 3 options")
        for option in diagnosis.recommendations:
            if option.applied:
                errors.append(f"recommendation {option.id} diff must never be applied")
            if option.diff_label != "NOT APPLIED" or not option.diff.startswith("NOT APPLIED"):
                errors.append(f"recommendation {option.id} diff must be labelled NOT APPLIED")
            if not option.evidence_ids:
                errors.append(f"recommendation {option.id} must cite evidence")
            if not option.citations:
                errors.append(f"recommendation {option.id} must cite evidence for claims")
            for citation in option.citations:
                if not citation.evidence_ids or not str(citation.evidence_quote or "").strip():
                    errors.append(
                        f"recommendation {option.id} citation {citation.field} needs evidence and a quote"
                    )
            if not (str(option.target_file or "").strip() or str(option.target_setting or "").strip()):
                errors.append(f"recommendation {option.id} requires target file or setting")
            if not option.risks or not option.validation_steps or not option.rollback_steps:
                errors.append(
                    f"recommendation {option.id} requires risks, validation steps and rollback steps"
                )
    if diagnosis.next_checks and not (1 <= len(diagnosis.next_checks) <= 3):
        errors.append("next_checks must contain 1 to 3 checks")
    if diagnosis.verdict == Verdict.inconclusive:
        if any(
            option.type != RemediationType.escalate
            for option in diagnosis.recommendations
        ):
            errors.append("inconclusive diagnosis must propose next_checks, not a fix")
        if (diagnosis.recommendations or diagnosis.next_checks) and not diagnosis.next_checks:
            errors.append("inconclusive diagnosis requires next_checks")
    elif diagnosis.verdict in (Verdict.confirmed, Verdict.probable) and (
        diagnosis.recommendations or diagnosis.next_checks
    ):
        if not diagnosis.recommendations:
            errors.append("confirmed/probable diagnosis requires 1 to 3 recommendation options")
    if errors:
        raise ValueError("; ".join(errors))
    return True
