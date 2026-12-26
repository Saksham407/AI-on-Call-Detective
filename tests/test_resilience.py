import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.config import AgentSettings
from agent.llm import LLMResponse
from agent.schemas import TokenUsage
from agent.state_machine import IncidentAgent

RUN_EVIDENCE_ID = "ev:run_history:failed"
LOG_EVIDENCE_ID = "ev:logs:error"
MODEL = "fake-model"


def evidence(name, evidence_id, data, arguments=None):
    return {
        "id": evidence_id,
        "source": name,
        "arguments": arguments or {},
        "timestamp": "2026-01-01T00:00:05Z",
        "content": {"trust": "untrusted", "untrusted": True, "data": data},
        "masked_content": data,
        "sha256": "9" * 64,
    }


class DynamicConnector:
    def __init__(self, name, handler):
        self.name = name
        self.description = f"fake {name}"
        self.argument_schema = {
            "type": "object",
            "properties": {},
            "additionalProperties": True,
        }
        self.handler = handler

    def validate_arguments(self, arguments):
        return dict(arguments or {})

    def run(self, arguments=None, **kwargs):
        return self.handler(dict(arguments or {}))


def connectors(with_error=True):
    def run_history(args):
        return evidence(
            "run_history",
            RUN_EVIDENCE_ID,
            {
                "available": True,
                "records": [
                    {
                        "run_id": "run-42",
                        "pipeline_name": "orders_load",
                        "status": "failed",
                        "started_at": "2026-01-01T00:00:01Z",
                        "finished_at": "2026-01-01T00:00:05Z",
                        "error_message": (
                            "permission denied for table shipments"
                            if with_error
                            else None
                        ),
                    }
                ],
            },
            args,
        )

    def logs(args):
        records = []
        if with_error:
            records = [
                {
                    "ts": "2026-01-01T00:00:05Z",
                    "level": "ERROR",
                    "event": "ingestion_failed",
                    "message": "permission denied for table shipments",
                }
            ]
        return evidence(
            "logs",
            LOG_EVIDENCE_ID,
            {"available": True, "records": records},
            args,
        )

    return {
        "run_history": DynamicConnector("run_history", run_history),
        "logs": DynamicConnector("logs", logs),
    }


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.message_log = []
        self.kwargs_log = []

    def chat(self, messages, **kwargs):
        self.calls += 1
        self.message_log.append(messages)
        self.kwargs_log.append(dict(kwargs))
        item = self.responses.pop(0)
        content = item if isinstance(item, str) else json.dumps(item)
        return LLMResponse(
            content=content,
            usage=TokenUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
            latency_ms=1.0,
            model=MODEL,
            raw={},
        )


def make_settings(tmp):
    return AgentSettings(
        model=MODEL,
        workspace_root=Path(tmp),
        platform_root=Path(tmp) / "platform",
        runtime_repo=Path(tmp) / "runtime" / "platform-repo",
        artifacts_dir=Path(tmp) / "platform" / "artifacts",
        token_budget=200000,
        diagnosis_reserve_tokens=1000,
        max_tokens=512,
        max_rounds=2,
    )


def incident_context():
    return {
        "incident_id": "INC-RECOVERY-1",
        "services": ["orders"],
        "assets": ["ops.pipeline_runs"],
        "symptom": "orders ingestion load failed",
        "window": {
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-01-01T00:10:00Z",
        },
        "metadata": {
            "run_id": "run-42",
            "signal": {
                "id": "sig-1",
                "name": "pipeline.job_failure",
                "timestamp": "2026-01-01T00:00:05Z",
                "labels": {"run_id": "run-42"},
                "attributes": {"severity": "critical", "message": "job failed"},
            },
        },
    }


def triage():
    return {
        "incident_summary": "Orders ingestion job failed.",
        "primary_symptom": "orders ingestion load failed",
        "affected_components": ["orders"],
        "initial_hypothesis_areas": ["data", "configuration"],
        "recommended_connectors": ["run_history", "logs"],
        "playbook_ids": ["data_pipeline"],
    }


def hypotheses():
    return {
        "hypotheses": [
            {
                "id": "hyp-1",
                "statement": "The orders ingestion run failed due to a database permission error.",
                "failure_domain": "data",
                "component": "orders_load",
                "mechanism": "missing table privilege",
                "trigger": "unknown",
                "predictions": ["run_history shows a failed run"],
                "disproof": ["run_history shows success"],
                "is_no_incident": False,
                "prior": 0.4,
            },
            {
                "id": "hyp-2",
                "statement": "A configuration change caused the failure.",
                "failure_domain": "configuration",
                "component": "orders_load",
                "mechanism": "bad setting",
                "trigger": "deployment",
                "predictions": ["config differs"],
                "disproof": ["config unchanged"],
                "is_no_incident": False,
                "prior": 0.3,
            },
            {
                "id": "hyp-no",
                "statement": "No real incident occurred.",
                "failure_domain": "unknown",
                "component": "unknown",
                "mechanism": "normal variation",
                "trigger": "none",
                "predictions": ["all healthy"],
                "disproof": ["failure observed"],
                "is_no_incident": True,
                "prior": 0.2,
            },
        ]
    }


def plan():
    return {
        "decision_summary": "Check logs for the failed run.",
        "tool_call": {
            "tool": "logs",
            "arguments": {"limit": 5},
            "rationale": "Read failure logs.",
            "discriminates": {},
            "separation_score": 0.5,
            "targets": [],
        },
    }


def evaluate_separated():
    return {
        "decision_summary": "The failed run is confirmed; rivals are refuted.",
        "evaluations": [
            {
                "hypothesis_id": "hyp-1",
                "status": "supported",
                "score": 0.9,
                "supporting_evidence_ids": [RUN_EVIDENCE_ID],
                "contradicting_evidence_ids": [],
                "missing_evidence": [],
                "rationale": "failed run recorded",
            },
            {
                "hypothesis_id": "hyp-2",
                "status": "refuted",
                "score": 0.1,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": [RUN_EVIDENCE_ID],
                "missing_evidence": [],
                "rationale": "no config failure",
            },
            {
                "hypothesis_id": "hyp-no",
                "status": "refuted",
                "score": 0.05,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": [RUN_EVIDENCE_ID],
                "missing_evidence": [],
                "rationale": "failed run observed",
            },
        ],
        "stop": True,
        "selected_hypothesis_id": "hyp-1",
    }


def diagnose_confirmed():
    return {
        "verdict": "confirmed",
        "failure_domain": "auth_permissions_connectivity",
        "severity": "high",
        "root_cause": {
            "summary": "Run run-42 failed with permission denied for table shipments.",
            "component": "orders_load",
            "mechanism": "permission denied for table shipments",
            "trigger": "unknown",
            "onset_at": "2026-01-01T00:00:01Z",
            "evidence_ids": [RUN_EVIDENCE_ID, LOG_EVIDENCE_ID],
            "evidence_quote": "permission denied for table shipments",
        },
        "causal_chain": [
            {
                "step": 1,
                "claim": "The orders load run failed with a permission error.",
                "component": "orders_load",
                "mechanism": "permission denied for table shipments",
                "at": "2026-01-01T00:00:01Z",
                "evidence_ids": [RUN_EVIDENCE_ID],
                "evidence_quote": "permission denied for table shipments",
            }
        ],
        "timeline": [
            {
                "timestamp": "2026-01-01T00:00:01Z",
                "phase": "onset",
                "description": "orders load run failed",
                "evidence_ids": [RUN_EVIDENCE_ID],
                "evidence_quote": "permission denied for table shipments",
            }
        ],
        "affected_assets": [
            {
                "asset": "ops.pipeline_runs",
                "service": "orders",
                "impact": "orders load run failed",
                "first_seen": "2026-01-01T00:00:01Z",
                "evidence_ids": [RUN_EVIDENCE_ID],
                "evidence_quote": "permission denied for table shipments",
            }
        ],
        "confidence": {"level": "medium", "score": 0.7, "reasons": ["run_history"]},
        "rejected_hypotheses": [],
        "missing_evidence": [],
        "decision_summary": "Confirmed failed run due to permission error.",
    }


def diagnose_inconclusive_unknown_cause():
    return {
        "verdict": "inconclusive",
        "failure_domain": "unknown",
        "severity": "info",
        "root_cause": {
            "summary": "Cause is unknown.",
            "component": "unknown",
            "mechanism": "unknown",
            "trigger": "unknown",
            "onset_at": None,
            "evidence_ids": [],
        },
        "causal_chain": [],
        "timeline": [],
        "affected_assets": [],
        "confidence": {"level": "low", "score": 0.1, "reasons": ["cause unknown"]},
        "rejected_hypotheses": [],
        "missing_evidence": [
            {
                "description": "Root cause is unknown.",
                "importance": "high",
                "would_change_verdict": False,
                "attempted_sources": ["logs"],
                "related_hypothesis_ids": ["hyp-1"],
                "how_to_get": "Inspect logs for the failing stage.",
            }
        ],
        "decision_summary": "Inconclusive.",
    }


def evaluate_one_rival_active():
    payload = evaluate_separated()
    for item in payload["evaluations"]:
        if item["hypothesis_id"] == "hyp-2":
            item.update(
                {
                    "status": "active",
                    "score": 0.5,
                    "supporting_evidence_ids": [],
                    "contradicting_evidence_ids": [],
                    "rationale": "Not yet directly tested.",
                }
            )
    return payload


def skeptic():
    return {
        "assessment": "No contradiction.",
        "verdict": "uncontradicted",
        "contradictions": [],
        "unsupported_claims": [],
        "missing_evidence": [],
        "residual_uncertainty": [],
    }


def extract_context(messages):
    content = messages[-1]["content"]
    marker = "Context:\n"
    index = content.index(marker) + len(marker)
    parsed, _ = json.JSONDecoder().raw_decode(content[index:])
    if isinstance(parsed, dict) and parsed.get("untrusted") is True and "data" in parsed:
        return parsed["data"]
    return parsed


class RecoveryAndContextTests(unittest.TestCase):
    def test_invalid_diagnose_falls_back_to_valid_evidence_based_diagnosis(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    evaluate_separated(),
                    "not json",
                    "still not json",
                    "truncated json {",
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.stopped_reason, "model_validation_failed")
            diagnosis = result.diagnosis
            self.assertEqual(diagnosis.verdict.value, "confirmed")
            self.assertEqual(diagnosis.failure_domain.value, "auth_permissions_connectivity")
            self.assertEqual(diagnosis.metadata.incident_status.value, "real_incident")
            self.assertEqual(diagnosis.metadata.root_cause_certainty.value, "unknown")
            self.assertIn(RUN_EVIDENCE_ID, diagnosis.root_cause.evidence_ids)
            self.assertEqual(
                diagnosis.root_cause.evidence_quote,
                "permission denied for table shipments",
            )
            self.assertTrue(diagnosis.affected_assets)
            self.assertTrue(diagnosis.missing_evidence)
            self.assertTrue(all(item.how_to_get for item in diagnosis.missing_evidence))
            self.assertEqual(diagnosis.confidence.level.value, "low")
            self.assertEqual(client.calls, 7)
            diagnose_calls = [
                index
                for index, messages in enumerate(client.message_log)
                if "Synthesize the final diagnosis" in messages[-1]["content"]
            ]
            self.assertEqual(len(diagnose_calls), 3)
            for index in diagnose_calls:
                self.assertEqual(
                    client.kwargs_log[index]["max_tokens"],
                    AgentSettings().diagnosis_max_tokens,
                )

    def test_invalid_evaluate_retries_then_continues_to_diagnosis(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    "not json",
                    "still not json",
                    "{",
                    diagnose_confirmed(),
                    skeptic(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.stopped_reason, "evaluate_model_failed")
            self.assertEqual(result.diagnosis.verdict.value, "confirmed")
            self.assertTrue(
                any(
                    event.step == "EVALUATE" and event.status == "fallback"
                    for event in result.trace_events
                )
            )
            evaluate_calls = [
                index
                for index, messages in enumerate(client.message_log)
                if "Evaluate every hypothesis" in messages[-1]["content"]
            ]
            self.assertEqual(len(evaluate_calls), 3)
            for index in evaluate_calls:
                self.assertEqual(
                    client.kwargs_log[index]["max_tokens"],
                    AgentSettings().evaluate_max_tokens,
                )

    def test_failed_run_is_real_incident_even_when_cause_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    evaluate_separated(),
                    diagnose_inconclusive_unknown_cause(),
                    skeptic(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=connectors(with_error=False),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            diagnosis = result.diagnosis
            self.assertNotEqual(diagnosis.verdict.value, "inconclusive")
            self.assertIn(diagnosis.verdict.value, {"confirmed", "probable"})
            self.assertEqual(diagnosis.metadata.incident_status.value, "real_incident")
            self.assertEqual(diagnosis.metadata.root_cause_certainty.value, "unknown")
            self.assertTrue(diagnosis.missing_evidence)
            self.assertIn(RUN_EVIDENCE_ID, diagnosis.root_cause.evidence_ids)
            self.assertTrue(diagnosis.affected_assets)
            self.assertEqual(diagnosis.confidence.level.value, "low")

    def test_prompt_context_stops_resending_evidence_excerpts(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    evaluate_separated(),
                    diagnose_confirmed(),
                    skeptic(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            agent.run(incident_context())
            seen_evidence_ids = []
            contexts = [extract_context(messages) for messages in client.message_log]
            for context in contexts:
                excerpt_ids = [
                    item.get("id")
                    for item in (context.get("evidence") or [])
                    if isinstance(item, dict)
                ]
                seen_evidence_ids.extend(excerpt_ids)
            self.assertEqual(len(seen_evidence_ids), len(set(seen_evidence_ids)))
            for context in contexts[1:]:
                summary = str(context.get("bootstrap_summary") or "")
                self.assertNotIn("RULE_TRACE:", summary)
                self.assertNotIn("DATABASE_ROLE_CONFIG", summary)
                self.assertIsNotNone(context.get("rule_trace"))
                self.assertIsNotNone(context.get("setting_history"))


def diagnose_false_alarm_with_failed_run():
    return {
        "verdict": "false_alarm",
        "failure_domain": "unknown",
        "severity": "info",
        "root_cause": {
            "summary": "Transient permission error was resolved; no incident.",
            "component": "orders_load",
            "mechanism": "transient permission error",
            "trigger": "unknown",
            "onset_at": "2026-01-01T00:00:05Z",
            "evidence_ids": [RUN_EVIDENCE_ID],
            "evidence_quote": "permission denied for table shipments",
        },
        "causal_chain": [],
        "timeline": [],
        "affected_assets": [
            {
                "asset": "orders",
                "service": "orders",
                "impact": "no customer impact",
                "first_seen": "2026-01-01T00:00:05Z",
                "evidence_ids": [RUN_EVIDENCE_ID],
                "evidence_quote": "permission denied for table shipments",
            }
        ],
        "confidence": {"level": "high", "score": 0.9, "reasons": ["run_history"]},
        "rejected_hypotheses": [],
        "missing_evidence": [],
        "decision_summary": "False alarm: transient permission error was resolved.",
    }


class ValidModelOutputPreservationTests(unittest.TestCase):
    def test_valid_false_alarm_model_output_is_not_replaced_by_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    evaluate_separated(),
                    diagnose_false_alarm_with_failed_run(),
                    skeptic(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=connectors(with_error=True),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            diagnosis = result.diagnosis
            self.assertEqual(diagnosis.verdict.value, "false_alarm")
            self.assertEqual(diagnosis.incident_status.value, "false_alarm")
            self.assertEqual(
                diagnosis.root_cause.summary,
                "Transient permission error was resolved; no incident.",
            )
            self.assertFalse(diagnosis.metadata.fallback)

    def test_evidence_based_fallback_is_labeled_in_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    evaluate_separated(),
                    "not json",
                    "still not json",
                    "truncated json {",
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=connectors(with_error=True),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            diagnosis = result.diagnosis
            self.assertTrue(diagnosis.metadata.fallback)
            self.assertIn("DIAGNOSE model output", diagnosis.metadata.fallback_reason)
            self.assertIsNotNone(diagnosis.metadata.error)
            self.assertTrue(
                any(
                    event.step == "DIAGNOSE" and event.status == "fallback"
                    for event in result.trace_events
                )
            )


class ConfirmedVerdictBasisTests(unittest.TestCase):
    def test_confirmed_downgrades_when_a_rival_is_not_refuted(self):
        from dataclasses import replace

        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    evaluate_one_rival_active(),
                    diagnose_confirmed(),
                    skeptic(),
                ]
            )
            settings = replace(make_settings(tmp), max_rounds=1)
            agent = IncidentAgent(
                settings=settings,
                llm=client,
                connector_registry=connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.verdict.value, "probable")
            self.assertEqual(result.diagnosis.metadata.incident_status.value, "real_incident")
            self.assertTrue(
                any(
                    "downgraded" in reason.lower()
                    for reason in result.diagnosis.confidence.reasons
                )
            )

    def test_confirmed_downgrades_without_direct_mechanism_evidence(self):
        output = diagnose_confirmed()
        output["failure_domain"] = "unknown"
        output["root_cause"]["mechanism"] = "unknown"
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    evaluate_separated(),
                    output,
                    skeptic(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.verdict.value, "probable")
            self.assertEqual(result.diagnosis.metadata.incident_status.value, "real_incident")
            self.assertTrue(
                any(
                    "direct verified mechanism" in reason.lower()
                    for reason in result.diagnosis.confidence.reasons
                )
            )


class FailedRunDiagnosisQualityTests(unittest.TestCase):
    def test_unknown_failure_domain_on_failed_run_is_repaired_from_evidence(self):
        output = diagnose_confirmed()
        output["failure_domain"] = "unknown"
        output["root_cause"]["summary"] = (
            "The orders_load job could not read shipments because its database "
            "principal lacked privileges."
        )
        output["root_cause"]["mechanism"] = "missing table privilege"
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    evaluate_separated(),
                    output,
                    skeptic(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(
                result.diagnosis.failure_domain.value, "auth_permissions_connectivity"
            )
            self.assertEqual(
                result.diagnosis.metadata.incident_status.value, "real_incident"
            )

    def test_root_cause_that_only_repeats_error_line_is_enriched(self):
        output = diagnose_confirmed()
        output["root_cause"]["summary"] = "permission denied for table shipments"
        output["root_cause"]["mechanism"] = "permission denied for table shipments"
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    evaluate_separated(),
                    output,
                    skeptic(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            summary = result.diagnosis.root_cause.summary
            self.assertNotEqual(
                summary.strip().lower(), "permission denied for table shipments"
            )
            self.assertIn("permission denied for table shipments", summary)
            self.assertNotEqual(
                result.diagnosis.root_cause.mechanism.strip().lower(),
                "permission denied for table shipments",
            )
            self.assertEqual(
                result.diagnosis.failure_domain.value, "auth_permissions_connectivity"
            )

    def test_failed_run_fallback_with_unmatched_error_line_has_concrete_domain(self):
        registry = connectors(with_error=True)

        def run_history(args):
            return evidence(
                "run_history",
                RUN_EVIDENCE_ID,
                {
                    "available": True,
                    "records": [
                        {
                            "run_id": "run-42",
                            "pipeline_name": "orders_load",
                            "status": "failed",
                            "started_at": "2026-01-01T00:00:01Z",
                            "finished_at": "2026-01-01T00:00:05Z",
                            "error_message": "the load stopped unexpectedly",
                        }
                    ],
                },
                args,
            )

        def logs(args):
            return evidence(
                "logs",
                LOG_EVIDENCE_ID,
                {
                    "available": True,
                    "records": [
                        {
                            "ts": "2026-01-01T00:00:05Z",
                            "run_id": "run-42",
                            "level": "ERROR",
                            "event": "ingestion_failed",
                            "message": "the load stopped unexpectedly",
                        }
                    ],
                },
                args,
            )

        registry["run_history"] = DynamicConnector("run_history", run_history)
        registry["logs"] = DynamicConnector("logs", logs)
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    evaluate_separated(),
                    "not json",
                    "still not json",
                    "truncated json {",
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=registry,
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            diagnosis = result.diagnosis
            self.assertTrue(diagnosis.metadata.fallback)
            self.assertEqual(diagnosis.failure_domain.value, "data_pipeline")
            self.assertIn("the load stopped unexpectedly", diagnosis.root_cause.summary)
            self.assertNotEqual(
                diagnosis.root_cause.summary.strip().lower(),
                "the load stopped unexpectedly",
            )
            self.assertGreater(
                len(diagnosis.root_cause.summary),
                len("Run run-42 failed: the load stopped unexpectedly."),
            )


if __name__ == "__main__":
    unittest.main()
