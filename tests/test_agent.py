import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import AgentSettings, IncidentAgent, PromptLibrary, run_agent
from agent.lineage import walk_lineage
from agent.llm import LLMRequestError, LLMResponse, OpenAICompatibleClient
from agent.schemas import (
    DiagnoseOutput,
    EvaluateOutput,
    FailureDomain,
    HypothesisStatus,
    HypothesiseOutput,
    PlanTestsOutput,
    Severity,
    TimelineEntry,
    TokenUsage,
    TriageOutput,
    Verdict,
)
from agent.timeline import build_timeline


MODEL = "deepseek-v4.1-flash-1214"
LINEAGE_EVIDENCE_ID = "ev:lineage:test1"
LOGS_EVIDENCE_ID = "ev:logs:test1"


class FakeClient:
    def __init__(self, responses, model=MODEL):
        self.responses = list(responses)
        self.calls = 0
        self.model = model
        self.message_log = []

    def chat(self, messages, **kwargs):
        self.calls += 1
        self.message_log.append(messages)
        if not self.responses:
            raise LLMRequestError("fake responses exhausted")
        item = self.responses.pop(0)
        if callable(item):
            item = item(messages)
        if isinstance(item, str):
            content = item
        else:
            content = json.dumps(item)
        return LLMResponse(
            content=content,
            usage=TokenUsage(prompt_tokens=12, completion_tokens=18, total_tokens=30),
            latency_ms=5.0,
            model=self.model,
            raw={},
        )


class FakeConnector:
    def __init__(self, name, evidence, description="fake connector"):
        self.name = name
        self.description = description
        self.argument_schema = {
            "type": "object",
            "properties": {"limit": {"type": "integer"}},
            "additionalProperties": False,
        }
        self.evidence = evidence
        self.calls = []

    def validate_arguments(self, arguments):
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be a mapping")
        for key, value in arguments.items():
            if key not in self.argument_schema["properties"]:
                raise ValueError(f"unknown argument: {key}")
            if key == "limit" and not isinstance(value, int):
                raise ValueError("limit must be integer")
        return dict(arguments)

    def run(self, arguments=None, **kwargs):
        self.calls.append(arguments or {})
        return dict(self.evidence)


def fake_lineage_evidence():
    data = {
        "datasets": [
            {
                "name": "marts.orders_summary",
                "layer": "marts",
                "upstream": ["staging.stg_orders"],
            },
            {
                "name": "staging.stg_orders",
                "layer": "staging",
                "upstream": ["raw.orders"],
            },
            {"name": "raw.orders", "layer": "raw", "upstream": ["source-api:/orders"]},
        ],
        "sources": [{"name": "source-api:/orders", "layer": "source"}],
    }
    return {
        "id": LINEAGE_EVIDENCE_ID,
        "source": "lineage",
        "arguments": {},
        "timestamp": "2026-01-01T00:00:01Z",
        "content": {"trust": "untrusted", "untrusted": True, "data": data},
        "masked_content": data,
        "sha256": "1" * 64,
    }


def fake_logs_evidence():
    data = {
        "records": [
            {
                "ts": "2026-01-01T00:00:02Z",
                "service": "orders",
                "message": "job started",
            },
            {
                "ts": "2026-01-01T00:00:05Z",
                "service": "orders",
                "message": "job failed",
            },
        ]
    }
    return {
        "id": LOGS_EVIDENCE_ID,
        "source": "logs",
        "arguments": {"limit": 5},
        "timestamp": "2026-01-01T00:00:06Z",
        "content": {"trust": "untrusted", "untrusted": True, "data": data},
        "masked_content": data,
        "sha256": "2" * 64,
    }


def fake_connectors():
    return {
        "lineage": FakeConnector("lineage", fake_lineage_evidence()),
        "logs": FakeConnector("logs", fake_logs_evidence()),
    }


def triage_response():
    return {
        "incident_summary": "Order totals dropped in the reporting summary.",
        "primary_symptom": "reporting summary totals dropped",
        "affected_components": ["orders", "marts.orders_summary"],
        "initial_hypothesis_areas": ["data", "configuration", "no real incident"],
        "recommended_connectors": ["logs", "lineage"],
    }


def hypotheses_response():
    return {
        "hypotheses": [
            {
                "id": "hyp-1",
                "statement": "An upstream ingestion failure caused the reporting summary drop.",
                "failure_domain": "data",
                "component": "orders",
                "mechanism": "upstream rows stopped arriving",
                "trigger": "unknown",
                "predictions": ["logs show a failed ingestion job"],
                "disproof": ["logs show a successful ingestion and matching row counts"],
                "is_no_incident": False,
                "prior": 0.4,
            },
            {
                "id": "hyp-2",
                "statement": "A configuration change altered the reporting calculation.",
                "failure_domain": "configuration",
                "component": "marts.orders_summary",
                "mechanism": "changed aggregation logic",
                "trigger": "deployment",
                "predictions": ["a recent configuration change precedes the drop"],
                "disproof": ["configuration unchanged and logs show ingestion failure"],
                "is_no_incident": False,
                "prior": 0.3,
            },
            {
                "id": "hyp-no",
                "statement": "No real incident occurred; the change is expected variation.",
                "failure_domain": "unknown",
                "component": "unknown",
                "mechanism": "normal variation",
                "trigger": "none",
                "predictions": ["all components remain healthy and recent runs succeed"],
                "disproof": ["logs show a failed run correlated with the symptom"],
                "is_no_incident": True,
                "prior": 0.3,
            },
        ]
    }


def plan_response():
    return {
        "decision_summary": "Logs best separate an ingestion failure from configuration or no incident.",
        "tool_call": {
            "tool": "logs",
            "arguments": {"limit": 5},
            "rationale": "Check whether the ingestion job failed near the symptom time.",
            "discriminates": {
                "hyp-1": "failed ingestion job near symptom time",
                "hyp-2": "successful job with configuration change",
                "hyp-no": "successful healthy runs",
            },
            "separation_score": 0.9,
            "targets": ["hyp-1", "hyp-2", "hyp-no"],
        },
    }


def evaluate_response():
    return {
        "decision_summary": "Ingestion failure is supported; configuration and no-incident are refuted.",
        "evaluations": [
            {
                "hypothesis_id": "hyp-1",
                "status": "supported",
                "score": 0.9,
                "supporting_evidence_ids": [LOGS_EVIDENCE_ID],
                "contradicting_evidence_ids": [],
                "missing_evidence": [],
                "rationale": "Logs show the job failed near the symptom time.",
            },
            {
                "hypothesis_id": "hyp-2",
                "status": "refuted",
                "score": 0.1,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": [LOGS_EVIDENCE_ID],
                "missing_evidence": [],
                "rationale": "The evidence points to the job failure rather than a configuration change.",
            },
            {
                "hypothesis_id": "hyp-no",
                "status": "refuted",
                "score": 0.05,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": [LOGS_EVIDENCE_ID],
                "missing_evidence": [],
                "rationale": "The failed job contradicts the no-incident hypothesis.",
            },
        ],
        "stop": True,
        "selected_hypothesis_id": "hyp-1",
    }


def diagnose_response():
    return {
        "verdict": "probable",
        "failure_domain": "data",
        "severity": "medium",
        "root_cause": {
            "summary": "The orders job failed and stopped producing summary data.",
            "component": "orders",
            "mechanism": "failed ingestion job",
            "trigger": "unknown",
            "onset_at": "2026-01-01T00:00:05Z",
            "evidence_ids": [LOGS_EVIDENCE_ID],
            "evidence_quote": "job failed",
        },
        "causal_chain": [
            {
                "step": 1,
                "claim": "The orders job failed.",
                "component": "orders",
                "mechanism": "failed ingestion job",
                "at": "2026-01-01T00:00:05Z",
                "evidence_ids": [LOGS_EVIDENCE_ID],
                "evidence_quote": "job failed",
            }
        ],
        "timeline": [
            {
                "timestamp": "2026-01-01T00:00:02Z",
                "phase": "onset",
                "description": "orders job started",
                "service": "orders",
                "asset": "raw.orders",
                "evidence_ids": [LOGS_EVIDENCE_ID],
                "evidence_quote": "job started",
            },
            {
                "timestamp": "2026-01-01T00:00:05Z",
                "phase": "detection",
                "description": "orders job failed",
                "service": "orders",
                "asset": "raw.orders",
                "evidence_ids": [LOGS_EVIDENCE_ID],
                "evidence_quote": "job failed",
            },
        ],
        "affected_assets": [
            {
                "asset": "marts.orders_summary",
                "service": "orders",
                "impact": "reporting totals dropped",
                "first_seen": "2026-01-01T00:00:05Z",
                "evidence_ids": [LOGS_EVIDENCE_ID],
                "evidence_quote": "job failed",
            }
        ],
        "confidence": {
            "level": "high",
            "score": 0.88,
            "reasons": [f"Logs evidence {LOGS_EVIDENCE_ID} directly shows the failed job."],
        },
        "rejected_hypotheses": [
            {
                "hypothesis_id": "hyp-2",
                "statement": "Configuration change caused the drop.",
                "failure_domain": "configuration",
                "component": "marts.orders_summary",
                "reason_rejected": "Logs support an ingestion failure instead.",
                "contradicting_evidence_ids": [LOGS_EVIDENCE_ID],
                "score_at_rejection": 0.1,
                "evidence_quote": "job failed",
            },
            {
                "hypothesis_id": "hyp-no",
                "statement": "No real incident occurred.",
                "failure_domain": "unknown",
                "component": "unknown",
                "reason_rejected": "A failed job is observed.",
                "contradicting_evidence_ids": [LOGS_EVIDENCE_ID],
                "score_at_rejection": 0.05,
                "evidence_quote": "job failed",
            },
        ],
        "missing_evidence": [],
        "decision_summary": "Probable ingestion failure in orders.",
    }


def skeptic_response():
    return {
        "assessment": "No contradiction found in the cited logs evidence.",
        "verdict": "uncontradicted",
        "contradictions": [],
        "unsupported_claims": [],
        "missing_evidence": [],
        "residual_uncertainty": [],
    }


def success_responses():
    return [
        triage_response(),
        hypotheses_response(),
        plan_response(),
        evaluate_response(),
        diagnose_response(),
        skeptic_response(),
    ]


def inconclusive_response():
    return {
        "verdict": "inconclusive",
        "failure_domain": "unknown",
        "severity": "info",
        "root_cause": {
            "summary": "Insufficient evidence.",
            "component": "unknown",
            "mechanism": "budget reserve",
            "trigger": "unknown",
            "onset_at": None,
            "evidence_ids": [],
        },
        "causal_chain": [],
        "timeline": [],
        "affected_assets": [],
        "confidence": {
            "level": "low",
            "score": 0.1,
            "reasons": ["Evidence is insufficient."],
        },
        "rejected_hypotheses": [],
        "missing_evidence": [
            {
                "description": "More evidence is required.",
                "importance": "high",
                "would_change_verdict": True,
                "attempted_sources": [],
                "related_hypothesis_ids": ["hyp-1", "hyp-2", "hyp-no"],
            }
        ],
        "decision_summary": "Inconclusive.",
    }


def make_settings(tmp, **overrides):
    values = {
        "model": MODEL,
        "workspace_root": Path(tmp),
        "platform_root": Path(tmp) / "platform",
        "runtime_repo": Path(tmp) / "runtime" / "platform-repo",
        "artifacts_dir": Path(tmp) / "platform" / "artifacts",
        "max_tokens": 512,
        "token_budget": 200000,
        "diagnosis_reserve_tokens": 20000,
        "max_tool_calls": 25,
    }
    values.update(overrides)
    return AgentSettings(**values)


def incident_context():
    return {
        "incident_id": "INC-TEST-001",
        "services": ["orders"],
        "assets": ["marts.orders_summary"],
        "symptom": "reporting summary totals dropped",
        "window": {"start": "2026-01-01T00:00:00Z", "end": "2026-01-01T00:10:00Z"},
    }


class FlexibleFakeConnector:
    def __init__(self, name, evidence_factory):
        self.name = name
        self.description = f"fake {name}"
        self.argument_schema = {
            "type": "object",
            "properties": {},
            "additionalProperties": True,
        }
        self.evidence_factory = evidence_factory

    def validate_arguments(self, arguments):
        return dict(arguments or {})

    def run(self, arguments=None, **kwargs):
        return self.evidence_factory(arguments or {})


def bootstrap_connectors():
    def evidence(name, data, arguments=None, evidence_id=None):
        return {
            "id": evidence_id or f"ev:{name}:boot",
            "source": name,
            "arguments": arguments or {},
            "timestamp": "2026-01-01T00:00:00Z",
            "content": {"trust": "untrusted", "untrusted": True, "data": data},
            "masked_content": data,
            "sha256": "3" * 64,
        }

    return {
        "run_history": FlexibleFakeConnector(
            "run_history",
            lambda args: evidence("run_history", {"records": [{"run_id": "run-1", "status": "failed"}]}, args),
        ),
        "sql_select": FlexibleFakeConnector(
            "sql_select",
            lambda args: evidence(
                "sql_select",
                (
                    {
                        "records": [
                            {
                                "source_start_date": "2026-01-01",
                                "source_end_date": "2026-01-10",
                                "source_rows": 100,
                            }
                        ]
                    }
                    if "raw.shipments" in str(args.get("sql") or "")
                    else {
                        "records": [
                            {
                                "metric_name": "check_x",
                                "metric_value": 1,
                                "threshold": 10,
                                "passed": False,
                            }
                        ]
                    }
                ),
                args,
                evidence_id="ev:sql_select:" + ("range" if "raw.shipments" in str(args.get("sql") or "") else "failed"),
            ),
        ),
        "logs": FlexibleFakeConnector(
            "logs",
            lambda args: evidence("logs", {"records": [{"level": "ERROR", "message": "job failed"}]}, args, LOGS_EVIDENCE_ID),
        ),
        "git_history": FlexibleFakeConnector(
            "git_history",
            lambda args: evidence("git_history", {"records": [{"hash": "abc", "subject": "recent change"}]}, args),
        ),
        "git_diff": FlexibleFakeConnector(
            "git_diff",
            lambda args: evidence("git_diff", {"paths": ["config/pipeline.yaml"], "diff": "recent diff"}, args),
        ),
        "config": FlexibleFakeConnector(
            "config",
            lambda args: evidence(
                "config",
                {"path": "config/pipeline.yaml", "format": "yaml", "data": {"quality": {"min_rows": 10}}},
                args,
            ),
        ),
        "lineage": FlexibleFakeConnector(
            "lineage",
            lambda args: fake_lineage_evidence(),
        ),
    }


def setting_history_connectors(failed_record=None):
    def evidence(name, data, arguments=None, evidence_id=None):
        return {
            "id": evidence_id or f"ev:{name}:setting",
            "source": name,
            "arguments": arguments or {},
            "timestamp": "2026-12-22T23:38:48Z",
            "content": {"trust": "untrusted", "untrusted": True, "data": data},
            "masked_content": data,
            "sha256": "8" * 64,
        }

    config_data = {
        "path": "config/pipeline.yaml",
        "format": "yaml",
        "data": {
            "quality": {
                "min_summary_rows": 50000,
                "min_summary_dates": 21,
            },
            "database": {"dsn_env": "DATABASE_URL"},
        },
    }
    run_data = {
        "records": [
            {
                "run_id": "run-1",
                "status": "failed",
                "checks": {"summary_populated": False},
                "error_message": "critical data quality failures: summary_populated",
            }
        ]
    }
    diff_text = (
        "commit newcommit\n"
        "--- a/config/pipeline.yaml\n"
        "+++ b/config/pipeline.yaml\n"
        "@@ -1 +1 @@\n"
        "-  min_summary_rows: 100\n"
        "+  min_summary_rows: 50000\n"
    )

    def sql_evidence(args):
        records = []
        if failed_record:
            records = [failed_record]
        return evidence(
            "sql_select",
            {
                "available": True,
                "columns": ["metric_name", "metric_value", "threshold", "passed"],
                "records": records,
                "row_count": len(records),
                "truncated": False,
            },
            args,
            "ev:sql_select:failed",
        )

    def git_history_evidence(args):
        return evidence(
            "git_history",
            {
                "available": True,
                "records": [
                    {
                        "hash": "newcommit",
                        "date": "2026-12-22T23:38:48Z",
                        "subject": "Raise summary threshold",
                        "author": "P*** M***",
                        "email": "m***@platform.invalid",
                    }
                ],
                "row_count": 1,
                "truncated": False,
            },
            args,
            "ev:git_history:setting",
        )

    def git_diff_evidence(args):
        commit = args.get("commit")
        evidence_id = (
            "ev:git_diff:head" if commit == "HEAD" else "ev:git_diff:newcommit"
        )
        return evidence(
            "git_diff",
            {
                "available": True,
                "commit": commit,
                "diff": diff_text,
                "paths": ["config/pipeline.yaml"],
                "repo": "platform-repo",
                "truncated": False,
            },
            args,
            evidence_id,
        )

    return {
        "run_history": FlexibleFakeConnector(
            "run_history",
            lambda args: evidence(
                "run_history", run_data, args, "ev:run_history:setting"
            ),
        ),
        "sql_select": FlexibleFakeConnector("sql_select", sql_evidence),
        "logs": FlexibleFakeConnector(
            "logs",
            lambda args: evidence(
                "logs",
                {"records": [{"service": "orders", "message": "job failed"}]},
                args,
                LOGS_EVIDENCE_ID,
            ),
        ),
        "git_history": FlexibleFakeConnector("git_history", git_history_evidence),
        "git_diff": FlexibleFakeConnector("git_diff", git_diff_evidence),
        "config": FlexibleFakeConnector(
            "config",
            lambda args: evidence(
                "config", config_data, args, "ev:config:setting"
            ),
        ),
        "lineage": FlexibleFakeConnector(
            "lineage", lambda args: fake_lineage_evidence()
        ),
    }


class AgentStateMachineTests(unittest.TestCase):
    def test_missing_data_source_still_produces_inconclusive_report(self):
        unavailable_logs = {
            "id": LOGS_EVIDENCE_ID,
            "source": "logs",
            "arguments": {"limit": 5},
            "timestamp": "2026-01-01T00:00:06Z",
            "content": {
                "trust": "untrusted",
                "untrusted": True,
                "data": {
                    "available": False,
                    "missing": True,
                    "records": [],
                    "error": "logs source unavailable",
                },
            },
            "masked_content": {
                "available": False,
                "missing": True,
                "records": [],
                "error": "logs source unavailable",
            },
            "sha256": "2" * 64,
        }
        registry = fake_connectors()
        registry["logs"] = FakeConnector("logs", unavailable_logs)
        diagnose = json.loads(json.dumps(diagnose_response()))
        diagnose["root_cause"].update(
            {
                "summary": "The logs source is unavailable for this incident.",
                "mechanism": "logs source unavailable",
                "evidence_quote": "logs source unavailable",
            }
        )
        diagnose["causal_chain"][0].update(
            {
                "claim": "The logs source is unavailable.",
                "mechanism": "logs source unavailable",
                "evidence_quote": "logs source unavailable",
            }
        )
        for entry in diagnose["timeline"]:
            entry.update(
                {
                    "description": "logs source unavailable",
                    "evidence_quote": "logs source unavailable",
                }
            )
        for asset in diagnose["affected_assets"]:
            asset.update(
                {
                    "impact": "logs source unavailable",
                    "evidence_quote": "logs source unavailable",
                }
            )
        for rejected in diagnose["rejected_hypotheses"]:
            rejected.update(
                {
                    "reason_rejected": "logs source unavailable",
                    "evidence_quote": "logs source unavailable",
                }
            )
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage_response(),
                    hypotheses_response(),
                    plan_response(),
                    evaluate_response(),
                    diagnose,
                    skeptic_response(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=registry,
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.verdict, Verdict.inconclusive)
            self.assertEqual(result.diagnosis.confidence.level.value, "low")
            self.assertTrue(result.diagnosis.missing_evidence)
            confidence_event = next(
                event for event in result.trace_events if event.step == "CONFIDENCE"
            )
            self.assertFalse(
                confidence_event.attributes["confidence_features"][
                    "direct_confirming_query"
                ]
            )
            self.assertEqual(
                confidence_event.attributes["confidence_features"]["source_types"], []
            )

    def test_full_loop_generates_diagnosis_trace_and_replays(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            trace_path = tmp_path / "trace.jsonl"
            responses_path = tmp_path / "responses.jsonl"
            client = FakeClient(success_responses())
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=trace_path,
                record_responses_path=responses_path,
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.verdict, Verdict.probable)
            self.assertEqual(result.diagnosis.failure_domain, FailureDomain.data)
            self.assertGreaterEqual(len(result.hypotheses), 3)
            self.assertTrue(any(item.is_no_incident for item in result.hypotheses))
            self.assertEqual(result.stopped_reason, "hypotheses_separated")
            self.assertEqual(result.tool_calls, 2)
            self.assertEqual(client.calls, 6)
            self.assertEqual(result.tokens_used, 180)
            steps = [event.step for event in result.trace_events]
            for expected in (
                "TRIAGE",
                "HYPOTHESISE",
                "PLAN_TESTS",
                "GATHER",
                "EVALUATE",
                "DIAGNOSE",
            ):
                self.assertIn(expected, steps)
            self.assertTrue(any(event.tool_call and event.tool_call.get("tool") == "logs" for event in result.trace_events))
            self.assertTrue(any(event.tool_call and event.tool_call.get("tool") == "lineage" for event in result.trace_events))
            self.assertIn(LOGS_EVIDENCE_ID, result.evidence_ids)
            self.assertIn(LINEAGE_EVIDENCE_ID, result.evidence_ids)
            gather_logs = next(
                event
                for event in result.trace_events
                if event.step == "GATHER"
                and event.tool_call
                and event.tool_call.get("tool") == "logs"
                and event.status == "ok"
            )
            self.assertEqual(gather_logs.evidence["id"], LOGS_EVIDENCE_ID)
            self.assertIn("records", gather_logs.evidence["masked_content"])
            self.assertEqual(result.tokens_by_step.get("TRIAGE"), 30)
            self.assertEqual(
                result.diagnosis.metadata.tokens_by_step.get("TRIAGE"), 30
            )
            self.assertEqual(result.tokens_by_step.get("DIAGNOSE"), 30)
            timeline = result.diagnosis.timeline
            self.assertTrue(timeline)
            self.assertEqual(timeline, sorted(timeline, key=lambda item: item.timestamp))
            self.assertTrue(all(entry.evidence_ids for entry in timeline))
            self.assertTrue(trace_path.is_file())
            lines = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(lines), len(result.trace_events))
            for line in lines:
                for key in (
                    "step",
                    "decision_summary",
                    "tool_call",
                    "evidence_id",
                    "evidence_ids",
                    "tokens",
                    "latency_ms",
                    "model",
                    "settings",
                    "seed",
                ):
                    self.assertIn(key, line)
                self.assertNotIn("api_key", json.dumps(line))
            self.assertTrue(responses_path.is_file())
            recorded = [json.loads(line) for line in responses_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertGreaterEqual(len(recorded), 5)

            replay_trace = tmp_path / "replay_trace.jsonl"
            replay = run_agent(
                incident_context(),
                settings=make_settings(tmp),
                connector_registry=fake_connectors(),
                trace_path=replay_trace,
                replay_from=responses_path,
            )
            self.assertTrue(replay.replay)
            self.assertEqual(replay.diagnosis.verdict, result.diagnosis.verdict)
            self.assertEqual(replay.diagnosis.root_cause.summary, result.diagnosis.root_cause.summary)
            self.assertEqual(replay.stopped_reason, result.stopped_reason)
            self.assertEqual(replay.evidence_ids, result.evidence_ids)
            self.assertTrue(replay_trace.is_file())

    def test_invalid_model_output_retries_once_then_fails_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            client = FakeClient(["not json", "still not json"])
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=tmp_path / "trace.jsonl",
            )
            incident = incident_context()
            incident["metadata"] = {"severity": "critical"}
            result = agent.run(incident)
            self.assertEqual(result.diagnosis.verdict, Verdict.inconclusive)
            self.assertEqual(result.diagnosis.failure_domain, FailureDomain.unknown)
            self.assertEqual(result.diagnosis.severity, Severity.critical)
            self.assertTrue(result.diagnosis.missing_evidence)
            self.assertEqual(client.calls, 3)
            self.assertEqual(result.stopped_reason, "model_validation_failed")
            trace_text = (tmp_path / "trace.jsonl").read_text(encoding="utf-8")
            self.assertIn("TRIAGE", trace_text)
            self.assertIn("DIAGNOSE", trace_text)
            self.assertIn("fallback", trace_text)

    def test_retry_after_first_invalid_response_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            client = FakeClient(["not json"] + success_responses())
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=tmp_path / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.verdict, Verdict.probable)
            self.assertEqual(client.calls, 7)
            triage_event = next(event for event in result.trace_events if event.step == "TRIAGE")
            self.assertEqual(triage_event.attributes.get("attempts"), 2)

    def test_tool_call_limit_is_enforced(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            insufficient = {
                "verdict": "inconclusive",
                "failure_domain": "unknown",
                "severity": "info",
                "root_cause": {
                    "summary": "Insufficient evidence.",
                    "component": "unknown",
                    "mechanism": "tool call limit reached",
                    "trigger": "unknown",
                    "onset_at": None,
                    "evidence_ids": [],
                },
                "causal_chain": [],
                "timeline": [],
                "affected_assets": [],
                "confidence": {
                    "level": "low",
                    "score": 0.1,
                    "reasons": ["Tool call limit prevented further discrimination."],
                },
                "rejected_hypotheses": [],
                "missing_evidence": [
                    {
                        "description": "No tool evidence collected before limit.",
                        "importance": "high",
                        "would_change_verdict": True,
                        "attempted_sources": [],
                        "related_hypothesis_ids": ["hyp-1", "hyp-2", "hyp-no"],
                    }
                ],
                "decision_summary": "Insufficient evidence due to tool limit.",
            }
            client = FakeClient([triage_response(), hypotheses_response(), insufficient])
            agent = IncidentAgent(
                settings=make_settings(tmp, max_tool_calls=0),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=tmp_path / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.tool_calls, 0)
            self.assertEqual(result.stopped_reason, "tool_call_limit")
            self.assertEqual(result.diagnosis.verdict, Verdict.inconclusive)
            self.assertLessEqual(result.tool_calls, 25)

    def test_token_budget_is_enforced(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            client = FakeClient([triage_response()])
            agent = IncidentAgent(
                settings=make_settings(tmp, token_budget=1, diagnosis_reserve_tokens=0),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=tmp_path / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.verdict, Verdict.inconclusive)
            self.assertEqual(result.stopped_reason, "token_budget_exceeded")
            self.assertEqual(client.calls, 1)

    def test_bootstrap_evidence_collected_before_model_planning(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            client = FakeClient(success_responses())
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=bootstrap_connectors(),
                trace_path=tmp_path / "trace.jsonl",
            )
            result = agent.run(incident_context())
            steps = [event.step for event in result.trace_events]
            first_model_index = steps.index("TRIAGE")
            bootstrap_tools = [
                event.tool_call.get("tool")
                for event in result.trace_events[:first_model_index]
                if event.attributes.get("bootstrap")
            ]
            for expected in (
                "run_history",
                "sql_select",
                "logs",
                "git_history",
                "git_diff",
                "config",
            ):
                self.assertIn(expected, bootstrap_tools)
            self.assertEqual(
                result.diagnosis.metadata.source_data_range,
                {"start": "2026-01-01", "end": "2026-01-10", "rows": 100},
            )
            self.assertIn("RULE_TRACE", agent.bootstrap_summary)
            self.assertIn("quality.min_rows=10", agent.bootstrap_summary)

    def test_round_limit_stops_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            active_eval = evaluate_response()
            for evaluation in active_eval["evaluations"]:
                evaluation["status"] = "active"
            active_eval["stop"] = False
            client = FakeClient(
                [
                    triage_response(),
                    hypotheses_response(),
                    plan_response(),
                    active_eval,
                    diagnose_response(),
                    skeptic_response(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp, max_rounds=1),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=tmp_path / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.stopped_reason, "round_limit")
            self.assertEqual(result.diagnosis.metadata.rounds, 1)
            self.assertEqual(len([e for e in result.trace_events if e.step == "EVALUATE"]), 1)

    def test_token_budget_default_and_reserve_for_final_diagnosis(self):
        default = AgentSettings()
        self.assertEqual(default.token_budget, 120000)
        self.assertEqual(default.max_wall_clock_seconds, 900)
        self.assertEqual(default.diagnosis_reserve_tokens, 40000)
        self.assertGreaterEqual(
            default.diagnosis_reserve_tokens, default.diagnosis_max_tokens
        )
        self.assertEqual(default.diagnosis_max_tokens, 16384)
        self.assertEqual(default.evaluate_max_tokens, 8192)
        self.assertEqual(default.max_retries, 2)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            client = FakeClient(
                [
                    triage_response(),
                    hypotheses_response(),
                    inconclusive_response(),
                    skeptic_response(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(
                    tmp, token_budget=50000, diagnosis_reserve_tokens=49950
                ),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=tmp_path / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.stopped_reason, "token_budget_reserved")
            self.assertEqual(result.diagnosis.verdict, Verdict.inconclusive)
            self.assertEqual(result.tool_calls, 0)
            self.assertEqual(client.calls, 4)
            self.assertEqual(result.tokens_used, 120)
            steps = [(event.step, event.status) for event in result.trace_events]
            self.assertIn(("PLAN_TESTS", "skipped"), steps)
            self.assertIn(("DIAGNOSE", "ok"), steps)

    def test_agent_loads_dotenv_itself_without_printing_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, ".env").write_text(
                "\n".join(
                    [
                        "LLM_MODEL=test-model-from-dotenv",
                        "LLM_BASE_URL=https://dotenv.example.test/v1",
                        "LLM_API_KEY=dotenv-secret-key",
                    ]
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=False):
                for key in ("LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY"):
                    os.environ.pop(key, None)
                settings = AgentSettings.from_env(workspace_root=tmp)
                self.assertEqual(settings.model, "test-model-from-dotenv")
                self.assertEqual(settings.base_url, "https://dotenv.example.test/v1")
                self.assertTrue(settings.api_key)
                self.assertNotIn("dotenv-secret-key", json.dumps(settings.public_dict()))
                self.assertNotIn("dotenv-secret-key", repr(settings))

    def test_trace_records_actual_answering_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            client = FakeClient(success_responses(), model="actual-answering-model")
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=tmp_path / "trace.jsonl",
            )
            result = agent.run(incident_context())
            triage = next(event for event in result.trace_events if event.step == "TRIAGE")
            self.assertEqual(triage.model, "actual-answering-model")
            self.assertEqual(result.diagnosis.metadata.model, "actual-answering-model")
            self.assertEqual(result.diagnosis.metadata.generator, "actual-answering-model")

    def test_evaluate_cannot_stop_early_with_active_rivals(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            early = evaluate_response()
            early["evaluations"][1]["status"] = "active"
            early["stop"] = True
            second_plan = plan_response()
            second_plan["tool_call"]["tool"] = "logs"
            second_plan["tool_call"]["arguments"] = {"limit": 2}
            second_eval = evaluate_response()
            client = FakeClient(
                [
                    triage_response(),
                    hypotheses_response(),
                    plan_response(),
                    early,
                    second_plan,
                    second_eval,
                    diagnose_response(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=tmp_path / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.verdict, Verdict.probable)
            self.assertEqual(result.tool_calls, 3)
            evaluate_events = [event for event in result.trace_events if event.step == "EVALUATE"]
            self.assertEqual(len(evaluate_events), 2)
            self.assertFalse(evaluate_events[0].attributes["stop_condition_met"])
            self.assertTrue(evaluate_events[1].attributes["stop_condition_met"])

    def test_role_confirmation_from_config_evidence(self):
        def permission_evidence(name, data, arguments, evidence_id):
            return {
                "id": evidence_id,
                "source": name,
                "arguments": arguments or {},
                "timestamp": "2026-01-01T00:00:00Z",
                "content": {"trust": "untrusted", "untrusted": True, "data": data},
                "masked_content": data,
                "sha256": "5" * 64,
            }

        def connectors():
            logs_data = {
                "records": [
                    {
                        "ts": "2026-01-01T00:00:05Z",
                        "service": "orders",
                        "level": "ERROR",
                        "event": "ingestion_failed",
                        "message": "permission denied for table shipments",
                        "context": {"error_type": "InsufficientPrivilege"},
                    }
                ]
            }
            config_data = {
                "path": "config/pipeline.yaml",
                "format": "yaml",
                "data": {
                    "database": {"dsn_env": "DATABASE_URL", "role": "agent_ro"},
                    "quality": {"min_rows": 10},
                },
            }
            return {
                "logs": FlexibleFakeConnector(
                    "logs",
                    lambda args: permission_evidence(
                        "logs", logs_data, args, LOGS_EVIDENCE_ID
                    ),
                ),
                "lineage": FlexibleFakeConnector(
                    "lineage", lambda args: fake_lineage_evidence()
                ),
                "config": FlexibleFakeConnector(
                    "config",
                    lambda args: permission_evidence(
                        "config", config_data, args, "ev:config:role"
                    ),
                ),
            }

        response = diagnose_response()
        response["root_cause"].update(
            {
                "summary": "Permission denied while the ingestion job writes table data.",
                "component": "orders",
                "mechanism": "database role lacks table privileges",
                "evidence_ids": [LOGS_EVIDENCE_ID, "ev:config:role"],
                "evidence_quote": "permission denied for table shipments",
            }
        )
        response["causal_chain"][0].update(
            {
                "claim": "permission denied for table shipments",
                "evidence_ids": [LOGS_EVIDENCE_ID],
                "evidence_quote": "permission denied for table shipments",
            }
        )
        for entry in response["timeline"]:
            entry["evidence_quote"] = "permission denied for table shipments"
            entry["description"] = "permission denied for table shipments"
        response["affected_assets"][0].update(
            {
                "impact": "shipment load failed with permission denied",
                "evidence_quote": "permission denied for table shipments",
            }
        )
        for rejected in response["rejected_hypotheses"]:
            rejected["evidence_quote"] = "permission denied for table shipments"
            rejected["reason_rejected"] = "permission denied for table shipments"
        response["confidence"] = {
            "level": "high",
            "score": 0.99,
            "reasons": ["model claims high confidence"],
        }
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage_response(),
                    hypotheses_response(),
                    plan_response(),
                    evaluate_response(),
                    response,
                    skeptic_response(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(agent.database_role_confirmation["role"], "agent_ro")
            self.assertEqual(
                agent.database_role_confirmation["config_evidence_id"],
                "ev:config:role",
            )
            self.assertIn("DATABASE_ROLE_CONFIG", agent.bootstrap_summary)
            self.assertIn("agent_ro", result.diagnosis.root_cause.summary)
            self.assertIn(
                "ev:config:role", result.diagnosis.root_cause.evidence_ids
            )
            self.assertNotEqual(result.diagnosis.confidence.level.value, "high")
            self.assertLessEqual(result.diagnosis.confidence.score, 0.79)
            steps = [event.step for event in result.trace_events]
            self.assertIn("VERIFY", steps)
            self.assertIn("SKEPTIC", steps)
            skeptic_calls = [
                call
                for call in client.message_log
                if "adversarial skeptic" in call[1]["content"].lower()
            ]
            self.assertEqual(len(skeptic_calls), 1)
            self.assertEqual(len(skeptic_calls[0]), 2)
            self.assertIn("verification_report", skeptic_calls[0][1]["content"])
            self.assertIn("proposed_diagnosis", skeptic_calls[0][1]["content"])

    def test_verifier_sends_unsupported_root_back_once(self):
        bad = diagnose_response()
        bad["root_cause"]["evidence_quote"] = "fabricated quote not in logs"
        good = diagnose_response()
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage_response(),
                    hypotheses_response(),
                    plan_response(),
                    evaluate_response(),
                    bad,
                    good,
                    skeptic_response(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.verdict, Verdict.probable)
            self.assertEqual(client.calls, 7)
            verify_event = next(
                event for event in result.trace_events if event.step == "VERIFY"
            )
            self.assertTrue(verify_event.attributes["retry_used"])
            self.assertEqual(
                result.diagnosis.root_cause.evidence_quote, "job failed"
            )

    def test_verifier_removes_unsupported_non_root_claims(self):
        response = diagnose_response()
        response["causal_chain"].append(
            {
                "step": 2,
                "claim": "The reporting cache was stale.",
                "component": "cache",
                "mechanism": "stale cache",
                "at": "2026-01-01T00:00:06Z",
                "evidence_ids": [LOGS_EVIDENCE_ID],
                "evidence_quote": "cache stale quote not in logs",
            }
        )
        response["timeline"].append(
            {
                "timestamp": "2026-01-01T00:00:06Z",
                "phase": "propagation",
                "description": "cache stale propagated",
                "evidence_ids": [LOGS_EVIDENCE_ID],
                "evidence_quote": "cache stale quote not in logs",
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage_response(),
                    hypotheses_response(),
                    plan_response(),
                    evaluate_response(),
                    response,
                    skeptic_response(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.verdict, Verdict.probable)
            self.assertEqual(len(result.diagnosis.causal_chain), 1)
            self.assertEqual(len(result.diagnosis.timeline), 2)
            verify_event = next(
                event for event in result.trace_events if event.step == "VERIFY"
            )
            self.assertIn("causal_step[1]", verify_event.attributes["pruned"])
            self.assertIn("timeline_entry[2]", verify_event.attributes["pruned"])

    def test_skeptic_contradictions_force_inconclusive_and_how_to_get(self):
        skeptic = skeptic_response()
        skeptic["verdict"] = "challenged"
        skeptic["contradictions"] = [
            {
                "target": "root_cause",
                "objection": "logs conflict with the reported cause",
                "evidence_ids": [LOGS_EVIDENCE_ID],
            },
            {
                "target": "affected_assets[0]",
                "objection": "lineage points to a different asset",
                "evidence_ids": [LINEAGE_EVIDENCE_ID],
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage_response(),
                    hypotheses_response(),
                    plan_response(),
                    evaluate_response(),
                    diagnose_response(),
                    skeptic,
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.verdict, Verdict.inconclusive)
            self.assertEqual(result.diagnosis.confidence.level.value, "low")
            self.assertLessEqual(result.diagnosis.confidence.score, 0.30)
            self.assertTrue(result.diagnosis.missing_evidence)
            self.assertTrue(
                all(item.how_to_get for item in result.diagnosis.missing_evidence)
            )
            self.assertTrue(
                any(
                    "contradiction" in item.description.lower()
                    for item in result.diagnosis.missing_evidence
                )
            )
            skeptic_event = next(
                event for event in result.trace_events if event.step == "SKEPTIC"
            )
            self.assertTrue(skeptic_event.attributes["fresh_context"])
            self.assertEqual(skeptic_event.attributes["contradictions"], 2)

    def test_inconclusive_missing_evidence_includes_how_to_get(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage_response(),
                    hypotheses_response(),
                    plan_response(),
                    evaluate_response(),
                    inconclusive_response(),
                    skeptic_response(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.verdict, Verdict.inconclusive)
            self.assertTrue(result.diagnosis.missing_evidence)
            self.assertTrue(
                all(item.how_to_get for item in result.diagnosis.missing_evidence)
            )
            self.assertTrue(
                all(item.attempted_sources for item in result.diagnosis.missing_evidence)
            )

    def test_setting_history_collected_when_failed_checks_empty_and_reaches_prompts(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(success_responses())
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=setting_history_connectors(failed_record=None),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            agent._git_repo_check = lambda: {
                "repo": "fake-repo",
                "expected_repo": "fake-repo",
                "verified": True,
                "reason": "ok",
            }
            agent.run(incident_context())
            found = [
                item
                for item in agent.setting_history
                if item.get("status") == "found"
                and item.get("setting") == "quality.min_summary_rows"
            ]
            self.assertTrue(found)
            self.assertEqual(str(found[0].get("previous_value")), "100")
            self.assertEqual(str(found[0].get("current_value")), "50000")
            self.assertTrue(
                any(
                    str(eid).startswith("ev:git_history:setting")
                    or str(eid).startswith("ev:git_diff:")
                    for eid in found[0].get("evidence_ids") or []
                )
            )
            self.assertIn("SETTING_HISTORY", agent.bootstrap_summary)
            self.assertIn("min_summary_rows", agent.bootstrap_summary)
            user_texts = [entry[-1]["content"] for entry in client.message_log]
            self.assertGreaterEqual(len(user_texts), 6)
            for text in user_texts:
                self.assertIn("setting_history", text)
                self.assertIn("min_summary_rows", text)
                self.assertIn("previous_value", text)
            self.assertIn("adversarial skeptic", user_texts[-1].lower())
            self.assertIn("min_summary_rows", user_texts[-2])
            self.assertIn("previous_value", user_texts[-2])

    def test_rule_trace_measured_value_reaches_diagnose_and_skeptic(self):
        failed_record = {
            "metric_name": "summary_populated",
            "metric_value": 252.0,
            "threshold": 50000.0,
            "passed": False,
        }
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(success_responses())
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=setting_history_connectors(
                    failed_record=failed_record
                ),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            agent._git_repo_check = lambda: {
                "repo": "fake-repo",
                "expected_repo": "fake-repo",
                "verified": True,
                "reason": "ok",
            }
            agent.run(incident_context())
            self.assertIn("metric_value=252.0", agent.bootstrap_summary)
            self.assertIn("threshold=50000.0", agent.bootstrap_summary)
            user_texts = [entry[-1]["content"] for entry in client.message_log]
            self.assertGreaterEqual(len(user_texts), 6)
            for text in user_texts:
                self.assertIn("252.0", text)
                self.assertIn("50000.0", text)
                self.assertIn("previous_value", text)
            self.assertIn("252.0", user_texts[-2])
            self.assertIn("252.0", user_texts[-1])

    def test_skeptic_side_claim_contradiction_removes_claim_not_verdict(self):
        skeptic = skeptic_response()
        skeptic["verdict"] = "challenged"
        skeptic["contradictions"] = [
            {
                "target": "timeline[0]",
                "objection": "timeline claim unsupported by the cited logs",
                "evidence_ids": [LOGS_EVIDENCE_ID],
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage_response(),
                    hypotheses_response(),
                    plan_response(),
                    evaluate_response(),
                    diagnose_response(),
                    skeptic,
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.verdict, Verdict.probable)
            self.assertEqual(len(result.diagnosis.timeline), 1)
            confidence_event = next(
                event for event in result.trace_events if event.step == "CONFIDENCE"
            )
            self.assertFalse(confidence_event.attributes["inconclusive"])
            self.assertEqual(confidence_event.attributes["open_contradictions"], 0)

    def test_skeptic_uncited_and_unchecked_objection_is_ignored(self):
        skeptic = skeptic_response()
        skeptic["verdict"] = "challenged"
        skeptic["contradictions"] = [
            {
                "target": "root_cause",
                "objection": "I dislike the root cause wording",
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage_response(),
                    hypotheses_response(),
                    plan_response(),
                    evaluate_response(),
                    diagnose_response(),
                    skeptic,
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.verdict, Verdict.probable)
            confidence_event = next(
                event for event in result.trace_events if event.step == "CONFIDENCE"
            )
            self.assertEqual(
                confidence_event.attributes["skeptic_ignored_objections"], 1
            )
            self.assertEqual(confidence_event.attributes["open_contradictions"], 0)
            self.assertFalse(confidence_event.attributes["inconclusive"])

    def test_skeptic_missing_check_runs_once(self):
        class CountingSqlConnector(FlexibleFakeConnector):
            def __init__(self, name, evidence_factory):
                super().__init__(name, evidence_factory)
                self.calls = []

            def run(self, arguments=None, **kwargs):
                self.calls.append(dict(arguments or {}))
                return super().run(arguments, **kwargs)

        def sql_factory(args):
            data = {
                "available": True,
                "columns": ["ok"],
                "records": [{"ok": 1}],
                "row_count": 1,
                "truncated": False,
            }
            return {
                "id": "ev:sql_select:skeptic",
                "source": "sql_select",
                "arguments": args or {},
                "timestamp": "2026-01-01T00:00:07Z",
                "content": {"trust": "untrusted", "untrusted": True, "data": data},
                "masked_content": data,
                "sha256": "9" * 64,
            }

        conns = fake_connectors()
        counting_sql = CountingSqlConnector("sql_select", sql_factory)
        conns["sql_select"] = counting_sql
        skeptic = skeptic_response()
        skeptic["verdict"] = "challenged"
        skeptic["contradictions"] = [
            {
                "target": "root_cause",
                "objection": "Need a direct metric check",
                "missing_check": "SELECT 1 AS ok",
                "check_tool": "sql_select",
                "check_arguments": {"sql": "SELECT 1 AS ok"},
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage_response(),
                    hypotheses_response(),
                    plan_response(),
                    evaluate_response(),
                    diagnose_response(),
                    skeptic,
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=conns,
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(
                [call for call in counting_sql.calls if call.get("sql") == "SELECT 1 AS ok"],
                [{"sql": "SELECT 1 AS ok"}],
            )
            self.assertEqual(result.diagnosis.verdict, Verdict.probable)
            confidence_event = next(
                event for event in result.trace_events if event.step == "CONFIDENCE"
            )
            self.assertFalse(confidence_event.attributes["inconclusive"])
            self.assertEqual(confidence_event.attributes["open_contradictions"], 0)
            self.assertEqual(
                confidence_event.attributes["skeptic_checks"][0]["status"],
                "resolved",
            )


class OpenAICompatibleClientTests(unittest.TestCase):
    def test_chat_completions_request_uses_env_style_settings(self):
        captured = {}

        class FakeResponse:
            status_code = 200

            def json(self):
                return {
                    "model": MODEL,
                    "choices": [{"message": {"content": json.dumps(triage_response())}}],
                    "usage": {
                        "prompt_tokens": 10,
                        "completion_tokens": 20,
                        "total_tokens": 30,
                    },
                }

        def fake_post(url, headers=None, json=None, timeout=None):
            captured["url"] = url
            captured["headers"] = headers
            captured["payload"] = json
            captured["timeout"] = timeout
            return FakeResponse()

        settings = AgentSettings(
            model=MODEL,
            base_url="https://llm.example.test/v1",
            api_key="super-secret-api-key",
            seed=7,
            temperature=0.1,
            max_tokens=321,
        )
        client = OpenAICompatibleClient(settings, post=fake_post)
        response = client.chat([{"role": "user", "content": "hello"}])
        self.assertEqual(
            captured["url"], "https://llm.example.test/v1/chat/completions"
        )
        self.assertEqual(
            captured["headers"]["Authorization"], "Bearer super-secret-api-key"
        )
        self.assertEqual(captured["payload"]["model"], MODEL)
        self.assertEqual(captured["payload"]["seed"], 7)
        self.assertEqual(captured["payload"]["temperature"], 0.1)
        self.assertEqual(captured["payload"]["max_tokens"], 321)
        self.assertEqual(captured["payload"]["reasoning_effort"], "low")
        self.assertFalse(captured["payload"]["stream"])
        self.assertEqual(captured["payload"]["response_format"], {"type": "json_object"})
        self.assertEqual(response.usage.total_tokens, 30)
        self.assertEqual(response.model, MODEL)
        public = json.dumps(settings.public_dict())
        self.assertNotIn("super-secret-api-key", public)
        self.assertNotIn("super-secret-api-key", repr(settings))

    def test_model_default_is_deepseek_v41_flash_1214(self):
        self.assertEqual(AgentSettings().model, "deepseek-v4.1-flash-1214")


class AgentSchemaAndUtilityTests(unittest.TestCase):
    def test_pydantic_rejects_invalid_model_outputs(self):
        with self.assertRaises(ValidationError):
            HypothesiseOutput.model_validate(
                {
                    "hypotheses": [
                        {
                            "id": "a",
                            "statement": "x",
                            "failure_domain": "data",
                            "component": "c",
                            "mechanism": "m",
                            "predictions": ["p"],
                            "disproof": ["d"],
                        }
                    ]
                }
            )
        with self.assertRaises(ValidationError):
            TriageOutput.model_validate({"incident_summary": "x"})
        with self.assertRaises(ValidationError):
            PlanTestsOutput.model_validate({"decision_summary": "x"})
        with self.assertRaises(ValidationError):
            EvaluateOutput.model_validate({"evaluations": "not a list"})
        with self.assertRaises(ValidationError):
            DiagnoseOutput.model_validate(
                {
                    "verdict": "confirmed",
                    "failure_domain": "data",
                    "severity": "high",
                    "root_cause": {"summary": "x", "component": "c", "mechanism": "m"},
                    "confidence": {"level": "high", "score": 2.0, "reasons": []},
                }
            )

    def test_walk_lineage_upstream_from_symptom(self):
        result = walk_lineage(
            fake_lineage_evidence()["masked_content"],
            ["marts.orders_summary"],
        )
        self.assertEqual(result["seeds"], ["marts.orders_summary"])
        self.assertEqual(
            result["upstream_order"],
            [
                "marts.orders_summary",
                "staging.stg_orders",
                "raw.orders",
                "source-api:/orders",
            ],
        )
        self.assertIn(
            {"from": "staging.stg_orders", "to": "raw.orders"}, result["edges"]
        )

    def test_build_timeline_sorted_and_cited(self):
        entries = build_timeline([fake_lineage_evidence(), fake_logs_evidence()])
        self.assertTrue(entries)
        self.assertEqual(entries, sorted(entries, key=lambda item: item["timestamp"]))
        self.assertTrue(any(LOGS_EVIDENCE_ID in entry["evidence_ids"] for entry in entries))
        self.assertTrue(all(entry["evidence_ids"] for entry in entries))

    def test_prompts_are_versioned_and_generic(self):
        library = PromptLibrary("v1")
        names = library.available()
        for expected in (
            "system",
            "triage",
            "hypothesise",
            "plan_tests",
            "evaluate",
            "diagnose",
        ):
            self.assertIn(expected, names)
        text = "\n".join(library.raw(name) for name in names).lower()
        for forbidden in ("orbit_freight", "nova_post", "crest_courier", "holiday", "inc-2026"):
            self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()

