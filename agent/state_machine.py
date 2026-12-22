import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from agent.config import AgentSettings
from agent.llm import (
    LLMValidationError,
    OpenAICompatibleClient,
    ReplayClient,
    ResponseRecorder,
    ValidatingLLM,
)
from agent.lineage import extract_lineage_terms, walk_lineage
from agent.prompts import PromptLibrary
from agent.schemas import (
    AffectedAsset,
    AgentRunResult,
    AgentState,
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
    IncidentContext,
    MissingEvidence,
    PlanTestsOutput,
    RejectedHypothesis,
    RootCause,
    Severity,
    TriageOutput,
    Verdict,
    TokenUsage,
    validate_diagnosis,
)
from agent.timeline import build_timeline, parse_timestamp
from agent.trace import TraceWriter, utc_now
from connectors import ConnectorContext, all_connectors
from safety.masking import redact_text, sanitize_payload
from safety.untrusted import wrap_untrusted


class AgentError(Exception):
    pass


class ToolCallLimitExceeded(AgentError):
    pass


class TokenBudgetExceeded(AgentError):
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
    ):
        overrides = {}
        if prompt_version:
            overrides["prompt_version"] = prompt_version
        self.settings = settings or AgentSettings.from_env(**overrides)
        self.replay = replay_from is not None
        self.prompts = PromptLibrary(self.settings.prompt_version)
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
        if connector_registry is None:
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

    def _connector_descriptors(self):
        return [
            self._connector_descriptor(name)
            for name in self._tool_names()
            if self._connector_descriptor(name) is not None
        ]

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

    def _evidence_digest(self, max_string=500):
        items = []
        for evidence in self._evidence_list():
            items.append(
                {
                    "id": evidence.get("id"),
                    "source": evidence.get("source"),
                    "arguments": _shrink(evidence.get("arguments") or {}, max_string=max_string),
                    "timestamp": evidence.get("timestamp"),
                    "sha256": evidence.get("sha256"),
                    "content": _shrink(
                        evidence.get("masked_content", evidence.get("content")),
                        max_string=max_string,
                    ),
                }
            )
        return wrap_untrusted(items)

    def _timeline(self):
        return build_timeline(self._evidence_list())

    def _hypotheses_digest(self):
        return [item.model_dump(mode="json") for item in self.hypotheses]

    def _emit(self, *args, **kwargs):
        return self.trace.emit(*args, **kwargs)

    def _on_attempt(self, state, log_item):
        return None

    def _call_model(self, state, prompt_name, variables, schema, extra_validator=None):
        if self.tokens_used >= self.settings.token_budget:
            raise TokenBudgetExceeded(
                f"token budget {self.settings.token_budget} exhausted"
            )
        messages = self.prompts.messages(prompt_name, **variables)
        call_index = self.model_call_index
        self.model_call_index += 1
        try:
            result = self.validator.generate(
                state,
                messages,
                schema,
                extra_validator=extra_validator,
                call_index=call_index,
            )
        except LLMValidationError as exc:
            self.tokens_used += int(exc.usage.total_tokens)
            raise ModelCallFailed(state, str(exc), cause=exc) from exc
        self.tokens_used += int(result.usage.total_tokens)
        return result

    def _call_tool(self, name, arguments):
        if name not in self.connector_registry:
            raise AgentToolError(f"unknown tool: {name}")
        if self.tool_calls >= self.settings.max_tool_calls:
            raise ToolCallLimitExceeded(
                f"tool call limit {self.settings.max_tool_calls} reached"
            )
        self.tool_calls += 1
        started = time.perf_counter()
        try:
            validated = self._validate_tool_arguments(name, arguments)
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
            self.tool_call_history.append(
                {
                    "tool": name,
                    "arguments": _shrink(arguments or {}, max_string=300),
                    "status": "error",
                    "error": type(exc).__name__,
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

    def _fail_safe_diagnosis(self, reason, failed_state=None, error=None, stop_reason=None):
        now = self._now()
        timeline = self._timeline()
        onset = timeline[0]["timestamp"] if timeline else now
        evidence_ids = list(self.evidence_order)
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
        diagnosis = Diagnosis(
            incident_id=self.incident.incident_id,
            trace_id=self.trace.trace_id,
            generated_at=now,
            window=DiagnosisWindow(
                start=self.incident.window_start, end=self.incident.window_end
            ),
            verdict=Verdict.insufficient_evidence,
            failure_domain=FailureDomain.unknown,
            severity=Severity.info,
            root_cause=root_cause,
            causal_chain=[],
            timeline=timeline,
            affected_assets=[],
            confidence=confidence,
            rejected_hypotheses=rejected,
            missing_evidence=missing,
            evidence=[self.evidence_store[item] for item in evidence_ids],
            metadata=DiagnosisMetadata(
                generator=(self.settings.model if self.model_call_index else "none"),
                llm_used=bool(self.model_call_index),
                signal_count=len(evidence_ids),
                duration_ms=round((now - self.started_at).total_seconds() * 1000.0, 3)
                if self.started_at
                else 0.0,
                stop_reason=stop_reason or "fail_safe",
                tool_calls=self.tool_calls,
                tokens_used=self.tokens_used,
                model=self.settings.model,
                prompt_version=self.settings.prompt_version,
                seed=self.settings.seed,
                replay=self.replay,
                hypotheses_count=len(self.hypotheses),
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
                "verdict": Verdict.insufficient_evidence.value,
                "stop_reason": stop_reason or "fail_safe",
            },
            error=error_payload,
        )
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
            stopped_reason=stop_reason or "fail_safe",
            replay=self.replay,
        )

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
        for key in tool_call.discriminates:
            if key not in hypothesis_ids:
                raise ValueError(f"discriminates references unknown hypothesis: {key}")
        for key in tool_call.targets:
            if key not in hypothesis_ids:
                raise ValueError(f"targets references unknown hypothesis: {key}")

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
        if value.verdict == Verdict.insufficient_evidence:
            if not value.missing_evidence:
                raise ValueError("insufficient_evidence requires missing_evidence")
            if value.confidence.level not in (ConfidenceLevel.low, ConfidenceLevel.medium):
                raise ValueError("insufficient_evidence requires low or medium confidence")
        if not value.confidence.reasons:
            raise ValueError("confidence reasons must not be empty")

    def _build_diagnosis(self, output, model_name, latency_ms, attempts):
        now = self._now()
        timeline = output.timeline or self._timeline()
        timeline_dicts = [entry.model_dump(mode="json") for entry in timeline]
        if timeline_dicts:
            timeline = [entry for entry in timeline]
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
        diagnosis = Diagnosis(
            incident_id=self.incident.incident_id,
            trace_id=self.trace.trace_id,
            generated_at=now,
            window=DiagnosisWindow(
                start=self.incident.window_start, end=self.incident.window_end
            ),
            verdict=output.verdict,
            failure_domain=output.failure_domain,
            severity=output.severity,
            root_cause=root_cause,
            causal_chain=list(output.causal_chain),
            timeline=list(timeline),
            affected_assets=list(output.affected_assets),
            confidence=output.confidence,
            rejected_hypotheses=rejected,
            missing_evidence=list(output.missing_evidence),
            evidence=[self.evidence_store[item] for item in evidence_ids],
            metadata=DiagnosisMetadata(
                generator=model_name or self.settings.model,
                llm_used=True,
                signal_count=len(evidence_ids),
                duration_ms=round((now - self.started_at).total_seconds() * 1000.0, 3)
                if self.started_at
                else 0.0,
                stop_reason=self.stopped_reason,
                tool_calls=self.tool_calls,
                tokens_used=self.tokens_used,
                model=model_name or self.settings.model,
                prompt_version=self.settings.prompt_version,
                seed=self.settings.seed,
                replay=self.replay,
                hypotheses_count=len(self.hypotheses),
            ),
        )
        validate_diagnosis(diagnosis, evidence_ids)
        return diagnosis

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
            stopped_reason=self.stopped_reason,
            replay=self.replay,
        )

    def run(self, incident):
        if isinstance(incident, IncidentContext):
            self.incident = incident
        else:
            self.incident = IncidentContext.model_validate(incident)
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
        self.lineage_walk = None
        self.lineage_attempted = False
        self.tool_calls = 0
        self.tokens_used = 0
        self.model_call_index = 0
        self.stopped_reason = ""
        self.planned_tool = None

        while self.state != AgentState.DIAGNOSE:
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
                return self._fail_safe_diagnosis(
                    f"{exc.state} model output invalid after retry",
                    failed_state=exc.state,
                    error=exc,
                    stop_reason="model_validation_failed",
                )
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
                "incident": self.incident.model_dump(mode="json"),
                "connectors": self._connector_descriptors(),
            }
        )
        result = self._call_model(
            "TRIAGE",
            "triage",
            {"context_json": json.dumps(context, indent=2, sort_keys=True, default=str)},
            TriageOutput,
        )
        self.triage = result.value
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
            },
        )
        self.state = AgentState.HYPOTHESISE

    def _step_hypothesise(self):
        context = wrap_untrusted(
            {
                "incident": self.incident.model_dump(mode="json"),
                "triage": self.triage.model_dump(mode="json") if self.triage else None,
                "connectors": self._connector_descriptors(),
                "evidence": self._evidence_digest(),
            }
        )
        result = self._call_model(
            "HYPOTHESISE",
            "hypothesise",
            {"context_json": json.dumps(context, indent=2, sort_keys=True, default=str)},
            HypothesiseOutput,
        )
        self.hypotheses = result.value.hypotheses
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
        context = wrap_untrusted(
            {
                "incident": self.incident.model_dump(mode="json"),
                "triage": self.triage.model_dump(mode="json") if self.triage else None,
                "hypotheses": self._hypotheses_digest(),
                "evidence": self._evidence_digest(),
                "lineage": self.lineage_walk,
                "timeline": self._timeline(),
                "previous_tool_calls": self.tool_call_history,
                "limits": {
                    "tool_calls_used": self.tool_calls,
                    "max_tool_calls": self.settings.max_tool_calls,
                    "tokens_used": self.tokens_used,
                    "token_budget": self.settings.token_budget,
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
                        tokens=TokenUsage(),
                        latency_ms=latency_ms,
                        model=None,
                        attributes={
                            "automatic": True,
                            "lineage": self.lineage_walk,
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
        context = wrap_untrusted(
            {
                "incident": self.incident.model_dump(mode="json"),
                "triage": self.triage.model_dump(mode="json") if self.triage else None,
                "hypotheses": self._hypotheses_digest(),
                "evidence": self._evidence_digest(),
                "lineage": self.lineage_walk,
                "timeline": self._timeline(),
                "previous_tool_calls": self.tool_call_history,
            }
        )
        result = self._call_model(
            "EVALUATE",
            "evaluate",
            {"context_json": json.dumps(context, indent=2, sort_keys=True, default=str)},
            EvaluateOutput,
            extra_validator=self._validate_evaluate,
        )
        evaluations = {item.hypothesis_id: item for item in result.value.evaluations}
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
                "statuses": {item.id: item.status.value for item in self.hypotheses},
                "model_requested_stop": result.value.stop,
                "stop_condition_met": stop_condition,
                "selected_hypothesis_id": result.value.selected_hypothesis_id,
            },
        )
        if stop_condition:
            self.stopped_reason = "hypotheses_separated"
            self.state = AgentState.DIAGNOSE
        elif self.tool_calls >= self.settings.max_tool_calls:
            self.stopped_reason = "tool_call_limit"
            self.state = AgentState.DIAGNOSE
        elif self.tokens_used >= self.settings.token_budget:
            self.stopped_reason = "token_budget_exceeded"
            self.state = AgentState.DIAGNOSE
        else:
            self.state = AgentState.PLAN_TESTS

    def _step_diagnose(self):
        if self.tokens_used >= self.settings.token_budget:
            return self._fail_safe_diagnosis(
                "token budget exhausted before diagnosis",
                failed_state="DIAGNOSE",
                stop_reason="token_budget_exceeded",
            )
        if not self.stopped_reason:
            self.stopped_reason = "forced_diagnosis"
        context = wrap_untrusted(
            {
                "incident": self.incident.model_dump(mode="json"),
                "triage": self.triage.model_dump(mode="json") if self.triage else None,
                "hypotheses": self._hypotheses_digest(),
                "evidence": self._evidence_digest(),
                "lineage": self.lineage_walk,
                "timeline": self._timeline(),
                "previous_tool_calls": self.tool_call_history,
                "stop_reason": self.stopped_reason,
                "limits": {
                    "tool_calls_used": self.tool_calls,
                    "max_tool_calls": self.settings.max_tool_calls,
                    "tokens_used": self.tokens_used,
                    "token_budget": self.settings.token_budget,
                },
            }
        )
        try:
            result = self._call_model(
                "DIAGNOSE",
                "diagnose",
                {"context_json": json.dumps(context, indent=2, sort_keys=True, default=str)},
                DiagnoseOutput,
                extra_validator=self._validate_diagnose_output,
            )
        except ModelCallFailed as exc:
            cause = exc.cause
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
                stop_reason="model_validation_failed",
            )
        try:
            diagnosis = self._build_diagnosis(
                result.value,
                result.model,
                result.latency_ms,
                result.attempts,
            )
        except (ValueError, ValidationError) as exc:
            self._emit(
                "DIAGNOSE",
                state="DIAGNOSE",
                status="fallback",
                decision_summary="Synthesized diagnosis failed invariants; failing safely.",
                tokens=result.usage,
                latency_ms=result.latency_ms,
                model=result.model,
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
                result.value.decision_summary
                or result.value.root_cause.summary
                or "Diagnosis synthesized."
            ),
            tokens=result.usage,
            latency_ms=result.latency_ms,
            model=result.model,
            evidence_ids=list(self.evidence_order),
            attributes={
                "attempts": result.attempts,
                "verdict": diagnosis.verdict.value,
                "confidence": diagnosis.confidence.score,
                "stop_reason": self.stopped_reason,
            },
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
    )
    return agent.run(incident)
