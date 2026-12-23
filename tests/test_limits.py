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


class FakeClient:
    def __init__(self, responses, total_tokens=10):
        self.responses = list(responses)
        self.calls = 0
        self.message_log = []
        self.kwargs_log = []
        self.total_tokens = total_tokens

    def chat(self, messages, **kwargs):
        self.calls += 1
        self.message_log.append(messages)
        self.kwargs_log.append(dict(kwargs))
        item = self.responses.pop(0)
        content = item if isinstance(item, str) else json.dumps(item)
        return LLMResponse(
            content=content,
            usage=TokenUsage(
                prompt_tokens=self.total_tokens // 2,
                completion_tokens=self.total_tokens - self.total_tokens // 2,
                total_tokens=self.total_tokens,
            ),
            latency_ms=1.0,
            model="fake-model",
            raw={},
        )


class FakeConnector:
    def __init__(self, name, data, evidence_id):
        self.name = name
        self.description = f"fake {name}"
        self.argument_schema = {
            "type": "object",
            "properties": {},
            "additionalProperties": True,
        }
        self.data = data
        self.evidence_id = evidence_id

    def validate_arguments(self, arguments):
        return dict(arguments or {})

    def run(self, arguments=None, **kwargs):
        return {
            "id": self.evidence_id,
            "source": self.name,
            "arguments": arguments or {},
            "timestamp": "2026-01-01T00:00:00Z",
            "content": {"trust": "untrusted", "untrusted": True, "data": self.data},
            "masked_content": self.data,
            "sha256": "a" * 64,
            "injection_flags": [],
        }


def triage():
    return {
        "incident_summary": "orders load failed",
        "primary_symptom": "orders load failed",
        "affected_components": ["orders"],
        "initial_hypothesis_areas": ["data"],
        "recommended_connectors": ["logs"],
        "playbook_ids": ["data_pipeline"],
    }


def hypotheses():
    return {
        "hypotheses": [
            {
                "id": "hyp-1",
                "statement": "An upstream ingestion failure caused the drop.",
                "failure_domain": "data",
                "component": "orders",
                "mechanism": "job failed",
                "trigger": "unknown",
                "predictions": ["logs show failure"],
                "disproof": ["logs show success"],
                "is_no_incident": False,
                "prior": 0.4,
            },
            {
                "id": "hyp-2",
                "statement": "A configuration change caused the drop.",
                "failure_domain": "configuration",
                "component": "orders",
                "mechanism": "changed config",
                "trigger": "deployment",
                "predictions": ["config changed"],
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
                "prior": 0.3,
            },
        ]
    }


def plan():
    return {
        "decision_summary": "Check logs.",
        "tool_call": {
            "tool": "logs",
            "arguments": {"limit": 5},
            "rationale": "Read logs.",
            "discriminates": {},
            "separation_score": 0.5,
            "targets": [],
        },
    }


def evaluate_active():
    return {
        "decision_summary": "Still evaluating.",
        "evaluations": [
            {
                "hypothesis_id": item,
                "status": "active",
                "score": 0.3,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": [],
                "missing_evidence": [],
                "rationale": "insufficient evidence",
            }
            for item in ("hyp-1", "hyp-2", "hyp-no")
        ],
        "stop": False,
        "selected_hypothesis_id": None,
    }


def evaluate_separated():
    return {
        "decision_summary": "Ingestion failure is supported; rivals are refuted.",
        "evaluations": [
            {
                "hypothesis_id": "hyp-1",
                "status": "supported",
                "score": 0.9,
                "supporting_evidence_ids": ["ev:logs:empty"],
                "contradicting_evidence_ids": [],
                "missing_evidence": [],
                "rationale": "logs support failure",
            },
            {
                "hypothesis_id": "hyp-2",
                "status": "refuted",
                "score": 0.1,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": ["ev:logs:empty"],
                "missing_evidence": [],
                "rationale": "logs refute config hypothesis",
            },
            {
                "hypothesis_id": "hyp-no",
                "status": "refuted",
                "score": 0.1,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": ["ev:logs:empty"],
                "missing_evidence": [],
                "rationale": "logs refute no-incident hypothesis",
            },
        ],
        "stop": True,
        "selected_hypothesis_id": "hyp-1",
    }


def diagnose_inconclusive():
    return {
        "verdict": "inconclusive",
        "failure_domain": "unknown",
        "severity": "info",
        "root_cause": {
            "summary": "Insufficient evidence.",
            "component": "unknown",
            "mechanism": "round limit reached",
            "trigger": "unknown",
            "onset_at": None,
            "evidence_ids": [],
        },
        "causal_chain": [],
        "timeline": [],
        "affected_assets": [],
        "confidence": {"level": "low", "score": 0.1, "reasons": ["insufficient evidence"]},
        "rejected_hypotheses": [],
        "missing_evidence": [
            {
                "description": "No direct evidence collected.",
                "importance": "high",
                "would_change_verdict": True,
                "attempted_sources": ["logs"],
                "related_hypothesis_ids": ["hyp-1"],
                "how_to_get": "Run a read-only confirming query.",
            }
        ],
        "decision_summary": "Inconclusive.",
    }


def skeptic():
    return {
        "assessment": "No contradiction.",
        "verdict": "uncontradicted",
        "contradictions": [],
        "unsupported_claims": [],
        "missing_evidence": [],
        "residual_uncertainty": [],
    }


def make_settings(tmp, max_rounds=2, max_wall_clock_seconds=900):
    return AgentSettings(
        model="fake-model",
        workspace_root=Path(tmp),
        platform_root=Path(tmp) / "platform",
        runtime_repo=Path(tmp) / "runtime",
        artifacts_dir=Path(tmp) / "platform" / "artifacts",
        token_budget=200000,
        diagnosis_reserve_tokens=1000,
        max_tokens=512,
        max_rounds=max_rounds,
        max_wall_clock_seconds=max_wall_clock_seconds,
    )


def make_connectors():
    logs = FakeConnector(
        "logs",
        {"records": [], "row_count": 0, "truncated": False},
        "ev:logs:empty",
    )
    lineage = FakeConnector(
        "lineage",
        {"datasets": [], "sources": []},
        "ev:lineage:empty",
    )
    return {"logs": logs, "lineage": lineage}


class WallClockAndLoopBackTests(unittest.TestCase):
    def test_wall_clock_limit_stops_run_and_is_recorded_in_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient([])
            agent = IncidentAgent(
                settings=make_settings(tmp, max_wall_clock_seconds=0),
                llm=client,
                connector_registry=make_connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(
                {
                    "incident_id": "INC-LIMIT-1",
                    "services": ["orders"],
                    "symptom": "orders load failed",
                    "window": {
                        "start": "2026-01-01T00:00:00Z",
                        "end": "2026-01-01T00:10:00Z",
                    },
                }
            )
            self.assertEqual(result.stopped_reason, "wall_clock_limit")
            self.assertEqual(result.tokens_used, 0)
            self.assertEqual(client.calls, 0)
            skipped = [
                event
                for event in result.trace_events
                if event.status == "skipped"
                and event.attributes.get("stop_reason") == "wall_clock_limit"
            ]
            self.assertTrue(skipped)
            self.assertEqual(skipped[0].attributes["wall_clock_limit_seconds"], 0)
            self.assertEqual(result.diagnosis.metadata.stop_reason, "wall_clock_limit")

    def test_every_loop_back_is_recorded_in_trace(self):
        responses = [triage(), hypotheses()]
        for _ in range(3):
            responses.extend([plan(), evaluate_active()])
        responses.extend([diagnose_inconclusive(), skeptic()])
        with tempfile.TemporaryDirectory() as tmp:
            agent = IncidentAgent(
                settings=make_settings(tmp, max_rounds=3),
                llm=FakeClient(responses),
                connector_registry=make_connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(
                {
                    "incident_id": "INC-LOOP-1",
                    "services": ["orders"],
                    "symptom": "orders load failed",
                    "window": {
                        "start": "2026-01-01T00:00:00Z",
                        "end": "2026-01-01T00:10:00Z",
                    },
                }
            )
            loop_backs = [
                event for event in result.trace_events if event.step == "LOOP_BACK"
            ]
            self.assertEqual(len(loop_backs), 2)
            self.assertEqual(agent.loop_backs, 2)
            for index, event in enumerate(loop_backs, start=1):
                self.assertTrue(event.attributes["loop_back"])
                self.assertEqual(event.attributes["loop_back_count"], index)
                self.assertEqual(event.attributes["from_state"], "EVALUATE")
                self.assertEqual(event.attributes["to_state"], "PLAN_TESTS")
            trace_text = (Path(tmp) / "trace.jsonl").read_text(encoding="utf-8")
            self.assertEqual(trace_text.count("LOOP_BACK"), 2)

    def test_default_wall_clock_limit_is_fifteen_minutes(self):
        default = AgentSettings()
        self.assertEqual(default.max_wall_clock_seconds, 900)
        self.assertEqual(default.max_wall_clock_seconds, 15 * 60)
        self.assertEqual(default.token_budget, 120000)
        self.assertGreaterEqual(
            default.diagnosis_reserve_tokens, default.diagnosis_max_tokens
        )

    def test_evaluate_cannot_consume_diagnosis_reserve(self):
        responses = [
            triage(),
            hypotheses(),
            plan(),
            evaluate_active(),
            diagnose_inconclusive(),
            skeptic(),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(responses, total_tokens=20000)
            agent = IncidentAgent(
                settings=make_settings(tmp, max_rounds=3),
                llm=client,
                connector_registry=make_connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            agent.settings = AgentSettings(
                **{
                    **agent.settings.__dict__,
                    "token_budget": 120000,
                    "diagnosis_reserve_tokens": 40000,
                }
            )
            result = agent.run(
                {
                    "incident_id": "INC-RIVALS-1",
                    "services": ["orders"],
                    "symptom": "orders load failed",
                    "window": {
                        "start": "2026-01-01T00:00:00Z",
                        "end": "2026-01-01T00:10:00Z",
                    },
                }
            )
            evaluate_events = [
                event for event in result.trace_events if event.step == "EVALUATE"
            ]
            self.assertEqual(len(evaluate_events), 1)
            self.assertEqual(evaluate_events[0].status, "ok")
            self.assertEqual(result.stopped_reason, "token_budget_reserved")
            gather_steps = ("TRIAGE", "HYPOTHESISE", "PLAN_TESTS", "EVALUATE")
            gather_tokens = sum(
                result.tokens_by_step.get(step, 0) for step in gather_steps
            )
            self.assertEqual(gather_tokens, 80000)
            self.assertLessEqual(
                gather_tokens, 120000 - 40000
            )
            self.assertEqual(result.tokens_by_step.get("DIAGNOSE", 0), 20000)
            self.assertIn(
                ("DIAGNOSE", "ok"), [(e.step, e.status) for e in result.trace_events]
            )
            diagnosis_index = next(
                index
                for index, entry in enumerate(client.message_log)
                if "Synthesize the final diagnosis" in entry[-1]["content"]
            )
            self.assertEqual(
                client.kwargs_log[diagnosis_index]["max_tokens"],
                AgentSettings().diagnosis_max_tokens,
            )
            self.assertEqual(result.diagnosis.verdict.value, "inconclusive")

    def test_prompt_context_is_compact_and_omits_heavy_fields(self):
        responses = [
            triage(),
            hypotheses(),
            plan(),
            evaluate_separated(),
            diagnose_inconclusive(),
            skeptic(),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(responses)
            agent = IncidentAgent(
                settings=make_settings(tmp, max_rounds=1),
                llm=client,
                connector_registry=make_connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(
                {
                    "incident_id": "INC-COMPACT-1",
                    "services": ["orders"],
                    "symptom": "orders load failed",
                    "window": {
                        "start": "2026-01-01T00:00:00Z",
                        "end": "2026-01-01T00:10:00Z",
                    },
                    "metadata": {
                        "signal": {
                            "id": "sig-1",
                            "name": "pipeline.job_failure",
                            "timestamp": "2026-01-01T00:05:00Z",
                            "labels": {"run_id": "ing-1"},
                            "attributes": {
                                "severity": "critical",
                                "message": "job failed",
                                "baseline": {"baseline_weeks": 99, "values": [1, 2, 3]},
                            },
                        }
                    },
                }
            )
            self.assertEqual(result.stopped_reason, "hypotheses_separated")
            triage_prompt = client.message_log[0][-1]["content"]
            hypothesise_prompt = client.message_log[1][-1]["content"]
            evaluate_prompt = client.message_log[3][-1]["content"]
            for prompt in (triage_prompt, hypothesise_prompt, evaluate_prompt):
                self.assertNotIn("baseline_weeks", prompt)
            self.assertIn("selected_playbooks", hypothesise_prompt)
            self.assertIn("selected_playbooks", evaluate_prompt)
            self.assertNotIn("schema_catalog", hypothesise_prompt)
            self.assertNotIn("schema_catalog", evaluate_prompt)
            self.assertNotIn("sql_select_contract", evaluate_prompt)
            self.assertLess(len(hypothesise_prompt), 30000)


if __name__ == "__main__":
    unittest.main()
