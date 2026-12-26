import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.config import DEFAULT_PROMPT_VERSION, AgentSettings
from agent.llm import LLMResponse
from agent.prompts import PromptLibrary
from agent.schemas import EvaluateOutput, HypothesiseOutput, TokenUsage
from agent.state_machine import IncidentAgent

HIST_ID = "ev:git_history:recent"
LOG_ID = "ev:logs:failed"


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        item = self.responses.pop(0)
        content = item if isinstance(item, str) else json.dumps(item)
        return LLMResponse(
            content=content,
            usage=TokenUsage(prompt_tokens=20, completion_tokens=20, total_tokens=40),
            latency_ms=2.0,
            model="fake-model",
            raw={},
        )


class DynamicConnector:
    def __init__(self, name, handler):
        self.name = name
        self.description = name
        self.handler = handler
        self.calls = []

    def validate_arguments(self, arguments):
        return dict(arguments or {})

    def run(self, arguments=None, **kwargs):
        arguments = dict(arguments or {})
        self.calls.append(arguments)
        return self.handler(arguments)


def fake_evidence(evidence_id, source, data, arguments=None):
    return {
        "id": evidence_id,
        "source": source,
        "arguments": arguments or {},
        "timestamp": "2026-01-01T00:00:06Z",
        "content": {"trust": "untrusted", "data": data},
        "masked_content": data,
        "sha256": "1" * 64,
    }


def connectors():
    history_data = {
        "available": True,
        "records": [
            {
                "hash": "abc123",
                "date": "2026-01-01T00:00:04Z",
                "subject": "Change orders calculation",
                "paths": ["config/pipeline.yaml"],
            }
        ],
    }
    logs_data = {
        "available": True,
        "records": [
            {
                "run_id": "run-1",
                "ts": "2026-01-01T00:00:05Z",
                "level": "ERROR",
                "service": "orders",
                "message": "job failed",
            }
        ],
    }
    return {
        "logs": DynamicConnector(
            "logs", lambda args: fake_evidence(LOG_ID, "logs", logs_data, args)
        ),
        "git_history": DynamicConnector(
            "git_history",
            lambda args: fake_evidence(HIST_ID, "git_history", history_data, args),
        ),
        "git_diff": DynamicConnector(
            "git_diff",
            lambda args: fake_evidence(
                "ev:git_diff:head",
                "git_diff",
                {"available": True, "commit": args.get("commit"), "diff": "context only"},
                args,
            ),
        ),
        "config": DynamicConnector(
            "config",
            lambda args: fake_evidence(
                "ev:config:pipeline",
                "config",
                {"path": "config/pipeline.yaml", "data": {}},
                args,
            ),
        ),
        "schema": DynamicConnector(
            "schema",
            lambda args: fake_evidence(
                "ev:schema:catalog", "schema", {"available": True, "records": []}, args
            ),
        ),
        "lineage": DynamicConnector(
            "lineage",
            lambda args: fake_evidence(
                "ev:lineage:default",
                "lineage",
                {"available": True, "sources": [], "datasets": []},
                args,
            ),
        ),
        "run_history": DynamicConnector(
            "run_history",
            lambda args: fake_evidence(
                "ev:run_history:runs",
                "run_history",
                {
                    "available": True,
                    "records": [
                        {
                            "run_id": "run-1",
                            "pipeline_name": "orders",
                            "status": "failed",
                            "started_at": "2026-01-01T00:00:01Z",
                            "finished_at": "2026-01-01T00:00:05Z",
                            "error_message": "job failed",
                        }
                    ],
                },
                args,
            ),
        ),
    }


def incident():
    return {
        "incident_id": "INC-COMMIT-1",
        "services": ["orders"],
        "assets": ["marts.orders_summary"],
        "symptom": "orders summary totals dropped after a recent change",
        "severity": "high",
        "window": {
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-01-01T00:10:00Z",
        },
    }


def triage():
    return {
        "incident_summary": "Orders summary totals dropped.",
        "primary_symptom": "orders summary totals dropped",
        "affected_components": ["orders", "marts.orders_summary"],
        "initial_hypothesis_areas": ["configuration", "data", "no incident"],
        "recommended_connectors": ["git_history", "logs"],
        "playbook_ids": ["data_pipeline"],
    }


def hypotheses():
    return {
        "hypotheses": [
            {
                "id": "hyp-commit",
                "statement": "A recent commit caused the summary drop.",
                "failure_domain": "configuration",
                "component": "marts.orders_summary",
                "mechanism": "changed calculation logic",
                "trigger": "commit",
                "predictions": ["a commit changed the calculation"],
                "disproof": ["the diff does not change the calculation"],
                "is_no_incident": False,
                "prior": 0.4,
            },
            {
                "id": "hyp-data",
                "statement": "Upstream data stopped arriving.",
                "failure_domain": "data",
                "component": "orders",
                "mechanism": "missing input rows",
                "trigger": "upstream failure",
                "predictions": ["failed ingestion run"],
                "disproof": ["rows arrive and run succeeds"],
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
                "disproof": ["failed run observed"],
                "is_no_incident": True,
                "prior": 0.3,
            },
        ]
    }


def plan():
    return {
        "decision_summary": "List recent commits near the failure.",
        "tool_call": {
            "tool": "git_history",
            "arguments": {"limit": 5},
            "rationale": "Check commit timing.",
            "discriminates": {"hyp-commit": "recent commit", "hyp-data": "no commit"},
            "separation_score": 0.5,
            "targets": ["hyp-commit", "hyp-data", "hyp-no"],
        },
    }


def evaluate_temporal_only():
    return {
        "decision_summary": "Commit is close in time and rivals are rejected by timing.",
        "evaluations": [
            {
                "hypothesis_id": "hyp-commit",
                "status": "supported",
                "score": 0.9,
                "supporting_evidence_ids": [HIST_ID],
                "contradicting_evidence_ids": [],
                "missing_evidence": [],
                "rationale": "A commit is close to the failure time.",
            },
            {
                "hypothesis_id": "hyp-data",
                "status": "refuted",
                "score": 0.1,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": [HIST_ID],
                "missing_evidence": [],
                "rationale": "No commit timing supports this.",
            },
            {
                "hypothesis_id": "hyp-no",
                "status": "refuted",
                "score": 0.05,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": [HIST_ID],
                "missing_evidence": [],
                "rationale": "Commit timing contradicts no incident.",
            },
        ],
        "stop": True,
        "selected_hypothesis_id": "hyp-commit",
    }


def diagnose_inconclusive():
    return {
        "verdict": "inconclusive",
        "failure_domain": "unknown",
        "severity": "medium",
        "root_cause": {
            "summary": "Commit timing alone is insufficient to establish causation.",
            "component": "orders",
            "mechanism": "unknown",
            "trigger": "unknown",
            "onset_at": "2026-01-01T00:00:05Z",
            "evidence_ids": [],
            "evidence_quote": "",
        },
        "causal_chain": [],
        "timeline": [],
        "affected_assets": [],
        "confidence": {"level": "low", "score": 0.2, "reasons": ["direct test missing"]},
        "rejected_hypotheses": [],
        "missing_evidence": [
            {
                "description": "No direct test shows the commit changed the calculation.",
                "importance": "high",
                "would_change_verdict": True,
                "attempted_sources": ["git_history"],
                "how_to_get": "Inspect the diff and current calculation setting.",
            }
        ],
        "decision_summary": "Inconclusive: commit timing is not proof.",
    }


def skeptic():
    return {
        "assessment": "No contradictions.",
        "verdict": "uncontradicted",
        "contradictions": [],
        "unsupported_claims": [],
        "missing_evidence": [],
        "residual_uncertainty": [],
    }


class CommitCausationTests(unittest.TestCase):
    def test_temporal_commit_evidence_cannot_support_or_refute(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = AgentSettings(
                model="fake-model",
                workspace_root=root,
                platform_root=root / "platform",
                runtime_repo=root / "runtime" / "platform-repo",
                artifacts_dir=root / "artifacts",
                token_budget=200000,
                diagnosis_reserve_tokens=1000,
                max_tokens=512,
                max_rounds=1,
                max_tool_calls=25,
            )
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    evaluate_temporal_only(),
                    diagnose_inconclusive(),
                    skeptic(),
                ]
            )
            agent = IncidentAgent(
                settings=settings,
                llm=client,
                connector_registry=connectors(),
                trace_path=root / "trace.jsonl",
            )
            result = agent.run(incident())
            statuses = {item.id: item.status.value for item in result.hypotheses}
            self.assertEqual(statuses["hyp-commit"], "active")
            self.assertEqual(statuses["hyp-data"], "active")
            self.assertEqual(statuses["hyp-no"], "active")
            evaluate_event = next(
                event for event in result.trace_events if event.step == "EVALUATE"
            )
            actions = {
                (item["hypothesis_id"], item["action"])
                for item in evaluate_event.attributes["temporal_only_blocked"]
            }
            self.assertIn(("hyp-commit", "support_blocked_temporal_only"), actions)
            self.assertIn(("hyp-data", "rejection_blocked_temporal_only"), actions)
            self.assertIn(("hyp-no", "rejection_blocked_temporal_only"), actions)
            self.assertEqual(result.stopped_reason, "round_limit")
            self.assertNotIn("commit", result.diagnosis.root_cause.summary.lower())
            self.assertNotIn("abc123", result.diagnosis.root_cause.summary.lower())

    def test_refuted_evaluation_requires_contradicting_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = AgentSettings(
                model="fake-model",
                workspace_root=root,
                platform_root=root / "platform",
                runtime_repo=root / "runtime" / "platform-repo",
                artifacts_dir=root / "artifacts",
            )
            agent = IncidentAgent(
                settings=settings,
                llm=FakeClient([]),
                connector_registry=connectors(),
                trace_path=root / "t.jsonl",
            )
            agent.evidence_store = {HIST_ID: {"id": HIST_ID, "source": "git_history"}}
            agent.hypotheses = HypothesiseOutput.model_validate(hypotheses()).hypotheses
            payload = evaluate_temporal_only()
            payload["evaluations"][1]["contradicting_evidence_ids"] = []
            with self.assertRaises(ValueError):
                agent._validate_evaluate(EvaluateOutput.model_validate(payload))

    def test_prompt_version_bumped_with_commit_causation_rules(self):
        self.assertEqual(DEFAULT_PROMPT_VERSION, "v2")
        text = "\n".join(
            PromptLibrary("v2").raw(name)
            for name in ("hypothesise", "plan_tests", "evaluate", "diagnose")
        ).lower()
        self.assertIn("temporal", text)
        self.assertIn("direct test", text)
        self.assertTrue((ROOT / "agent" / "prompts" / "v1" / "evaluate.md").is_file())


if __name__ == "__main__":
    unittest.main()
