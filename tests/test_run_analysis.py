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
from agent.platform_profile import load_platform_profile
from agent.run_analysis import analyze_failed_run
from agent.schemas import Severity, TokenUsage
from agent.state_machine import IncidentAgent


class InvalidClient:
    def chat(self, messages, **kwargs):
        return LLMResponse(
            content="not json",
            usage=TokenUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            latency_ms=1.0,
            model="fake-model",
            raw={},
        )


def evidence(source, evidence_id, records):
    return {
        "id": evidence_id,
        "source": source,
        "arguments": {},
        "timestamp": "2026-01-01T00:05:00Z",
        "masked_content": {"available": True, "records": records},
        "content": {"trust": "untrusted", "data": {"available": True, "records": records}},
    }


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


class ScriptedClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.message_log = []

    def chat(self, messages, **kwargs):
        self.calls += 1
        self.message_log.append(messages)
        item = self.responses.pop(0)
        content = item if isinstance(item, str) else json.dumps(item)
        return LLMResponse(
            content=content,
            usage=TokenUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
            latency_ms=1.0,
            model="fake-model",
            raw={},
        )


def succeeded_runs(latest_retry_count=None, latest_duration=180000):
    records = [
        {
            "run_id": "run-latest",
            "pipeline_name": "orders_load",
            "status": "succeeded",
            "started_at": "2026-01-03T01:00:00Z",
            "finished_at": "2026-01-03T01:05:00Z",
            "duration_ms": latest_duration,
        },
        {
            "run_id": "run-good-1",
            "pipeline_name": "orders_load",
            "status": "succeeded",
            "started_at": "2026-01-02T01:00:00Z",
            "finished_at": "2026-01-02T01:03:00Z",
            "duration_ms": 180000,
        },
        {
            "run_id": "run-good-2",
            "pipeline_name": "orders_load",
            "status": "succeeded",
            "started_at": "2026-01-01T01:00:00Z",
            "finished_at": "2026-01-01T01:04:00Z",
            "duration_ms": 200000,
        },
    ]
    if latest_retry_count is not None:
        records[0]["retry_count"] = latest_retry_count
    return records


def degraded_connectors(records, retry_logs=0):
    logs = [
        {
            "run_id": "run-latest",
            "timestamp": f"2026-01-03T01:01:0{index}Z",
            "level": "WARN",
            "event": "retry_scheduled",
            "message": f"retry attempt {index + 1} scheduled",
        }
        for index in range(retry_logs)
    ]

    def run_history(args):
        return evidence("run_history", "ev:run_history:runs", records)

    def log_handler(args):
        return evidence("logs", "ev:logs:latest", logs)

    return {
        "run_history": DynamicConnector("run_history", run_history),
        "logs": DynamicConnector("logs", log_handler),
    }


def degraded_responses():
    return [
        {
            "incident_summary": "Orders load completed with anomalies.",
            "primary_symptom": "orders load degraded",
            "affected_components": ["orders_load"],
            "initial_hypothesis_areas": ["performance", "no incident"],
            "recommended_connectors": ["run_history", "logs"],
            "playbook_ids": ["data_pipeline"],
        },
        {
            "hypotheses": [
                {
                    "id": "hyp-1",
                    "statement": "The successful run degraded due to retries or duration.",
                    "failure_domain": "data_pipeline",
                    "component": "orders_load",
                    "mechanism": "run degradation",
                    "trigger": "unknown",
                    "predictions": ["run history shows anomalies"],
                    "disproof": ["normal duration and no retries"],
                    "is_no_incident": False,
                    "prior": 0.4,
                },
                {
                    "id": "hyp-2",
                    "statement": "No incident occurred.",
                    "failure_domain": "unknown",
                    "component": "orders_load",
                    "mechanism": "normal variation",
                    "trigger": "none",
                    "predictions": ["normal run"],
                    "disproof": ["anomalies observed"],
                    "is_no_incident": True,
                    "prior": 0.3,
                },
                {
                    "id": "hyp-3",
                    "statement": "An upstream dependency caused the delay.",
                    "failure_domain": "dependency",
                    "component": "orders_load",
                    "mechanism": "dependency slowness",
                    "trigger": "unknown",
                    "predictions": ["dependency errors"],
                    "disproof": ["no dependency evidence"],
                    "is_no_incident": False,
                    "prior": 0.3,
                },
            ]
        },
        {
            "decision_summary": "Check run logs.",
            "tool_call": {
                "tool": "logs",
                "arguments": {"limit": 5},
                "rationale": "Confirm anomalies.",
                "discriminates": {"hyp-1": "anomalies", "hyp-2": "none"},
                "separation_score": 0.5,
                "targets": ["hyp-1", "hyp-2"],
            },
        },
        {
            "decision_summary": "Still evaluating.",
            "evaluations": [
                {
                    "hypothesis_id": "hyp-1",
                    "status": "active",
                    "score": 0.5,
                    "supporting_evidence_ids": [],
                    "contradicting_evidence_ids": [],
                    "missing_evidence": [],
                    "rationale": "Pending diagnosis.",
                },
                {
                    "hypothesis_id": "hyp-2",
                    "status": "active",
                    "score": 0.3,
                    "supporting_evidence_ids": [],
                    "contradicting_evidence_ids": [],
                    "missing_evidence": [],
                    "rationale": "Pending diagnosis.",
                },
                {
                    "hypothesis_id": "hyp-3",
                    "status": "active",
                    "score": 0.2,
                    "supporting_evidence_ids": [],
                    "contradicting_evidence_ids": [],
                    "missing_evidence": [],
                    "rationale": "Pending diagnosis.",
                },
            ],
            "stop": False,
            "selected_hypothesis_id": None,
        },
        {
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
            "confidence": {"level": "low", "score": 0.1, "reasons": ["unknown"]},
            "rejected_hypotheses": [],
            "missing_evidence": [
                {
                    "description": "Cause unknown.",
                    "importance": "high",
                    "would_change_verdict": False,
                    "attempted_sources": ["logs"],
                    "related_hypothesis_ids": [],
                    "how_to_get": "Inspect logs.",
                }
            ],
            "decision_summary": "Inconclusive.",
        },
        {
            "assessment": "No contradictions.",
            "verdict": "uncontradicted",
            "contradictions": [],
            "unsupported_claims": [],
            "missing_evidence": [],
            "residual_uncertainty": [],
        },
    ]


class FailedRunAnalysisTests(unittest.TestCase):
    def test_succeeded_run_repeated_retries_is_detected_as_degraded(self):
        profile = load_platform_profile(
            explicit=ROOT / "config" / "platform_profile.yaml"
        )
        store = {
            "ev:run_history:runs": evidence(
                "run_history",
                "ev:run_history:runs",
                succeeded_runs(latest_retry_count=3),
            ),
            "ev:logs:latest": evidence(
                "logs",
                "ev:logs:latest",
                [
                    {
                        "run_id": "run-latest",
                        "timestamp": "2026-01-03T01:01:00Z",
                        "level": "WARN",
                        "event": "retry_scheduled",
                        "message": "retry attempt 1 scheduled",
                    },
                    {
                        "run_id": "run-latest",
                        "timestamp": "2026-01-03T01:02:00Z",
                        "level": "WARN",
                        "event": "retry_scheduled",
                        "message": "retry attempt 2 scheduled",
                    },
                ],
            ),
        }
        analysis = analyze_failed_run(store, profile=profile)
        self.assertEqual(analysis["incident_kind"], "degraded_run")
        self.assertEqual(analysis["degraded_run"]["run_id"], "run-latest")
        self.assertEqual(analysis["degraded_run"]["severity_hint"], "low")
        self.assertIn("repeated_retries", analysis["degraded_run"]["anomalies"])
        self.assertIn("RETRIES", analysis["summary"])

    def test_succeeded_run_abnormal_duration_is_detected_as_degraded(self):
        profile = load_platform_profile(
            explicit=ROOT / "config" / "platform_profile.yaml"
        )
        store = {
            "ev:run_history:runs": evidence(
                "run_history",
                "ev:run_history:runs",
                succeeded_runs(latest_duration=720000),
            )
        }
        analysis = analyze_failed_run(store, profile=profile)
        self.assertEqual(analysis["incident_kind"], "degraded_run")
        self.assertEqual(
            analysis["degraded_run"]["anomalies"], ["abnormal_duration"]
        )
        self.assertAlmostEqual(
            analysis["duration_comparison"]["ratio"], 720000 / 190000
        )

    def test_degraded_succeeded_run_is_real_low_severity_incident(self):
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
                max_tool_calls=10,
                max_rounds=1,
            )
            agent = IncidentAgent(
                settings=settings,
                llm=ScriptedClient(degraded_responses()),
                connector_registry=degraded_connectors(
                    succeeded_runs(latest_duration=720000), retry_logs=2
                ),
                trace_path=root / "trace.jsonl",
            )
            result = agent.run(
                {
                    "incident_id": "INC-DEGRADED-1",
                    "services": ["orders"],
                    "assets": ["ops.pipeline_runs"],
                    "symptom": "orders load completed slowly",
                    "window": {
                        "start": "2026-01-03T00:00:00Z",
                        "end": "2026-01-03T02:00:00Z",
                    },
                }
            )
            self.assertEqual(
                result.diagnosis.metadata.incident_status.value, "real_incident"
            )
            self.assertEqual(result.diagnosis.severity, Severity.low)
            self.assertEqual(result.diagnosis.severity_tier, "SEV4")
            self.assertIn(
                result.diagnosis.verdict.value, {"confirmed", "probable"}
            )
            degraded = result.diagnosis.metadata.run_analysis["degraded_run"]
            self.assertEqual(degraded["run_id"], "run-latest")
            self.assertIn("repeated_retries", degraded["anomalies"])
            self.assertIn("abnormal_duration", degraded["anomalies"])

    def test_gathers_full_error_chain_retries_and_compares_good_runs(self):
        store = {
            "ev:run_history:1": evidence(
                "run_history",
                "ev:run_history:1",
                [
                    {
                        "run_id": "run-failed",
                        "pipeline_name": "orders_load",
                        "status": "failed",
                        "started_at": "2026-01-02T01:00:00Z",
                        "finished_at": "2026-01-02T01:10:00Z",
                        "duration_ms": 600000,
                        "rows_loaded_shipments": 100,
                        "rows_loaded_scans": 50,
                        "summary_rows": 10,
                        "signals_emitted": 0,
                        "error_message": "load failed after retry",
                        "details": {"retry_count": 3},
                    },
                    {
                        "run_id": "run-good-1",
                        "pipeline_name": "orders_load",
                        "status": "succeeded",
                        "started_at": "2026-01-01T01:00:00Z",
                        "finished_at": "2026-01-01T01:03:00Z",
                        "duration_ms": 180000,
                        "rows_loaded_shipments": 1000,
                        "rows_loaded_scans": 500,
                        "summary_rows": 50,
                        "signals_emitted": 4,
                    },
                    {
                        "run_id": "run-good-2",
                        "pipeline_name": "orders_load",
                        "status": "succeeded",
                        "started_at": "2025-12-31T01:00:00Z",
                        "finished_at": "2025-12-31T01:04:00Z",
                        "duration_ms": 240000,
                        "rows_loaded_shipments": 1200,
                        "rows_loaded_scans": 600,
                        "summary_rows": 60,
                        "signals_emitted": 4,
                    },
                ],
            ),
            "ev:logs:1": evidence(
                "logs",
                "ev:logs:1",
                [
                    {
                        "run_id": "run-failed",
                        "ts": "2026-01-02T01:00:05Z",
                        "level": "INFO",
                        "event": "started",
                        "message": "load started",
                    },
                    {
                        "run_id": "run-failed",
                        "ts": "2026-01-02T01:03:00Z",
                        "level": "WARN",
                        "event": "retry_scheduled",
                        "message": "retry attempt 1 scheduled",
                    },
                    {
                        "run_id": "run-failed",
                        "ts": "2026-01-02T01:08:00Z",
                        "level": "ERROR",
                        "event": "job_failed",
                        "message": "load failed after retry",
                        "context": {"attempts": 3},
                    },
                ],
            ),
        }
        profile = load_platform_profile(
            explicit=ROOT / "config" / "platform_profile.yaml"
        )
        analysis = analyze_failed_run(store, profile=profile)
        self.assertEqual(analysis["failed_run"]["run_id"], "run-failed")
        self.assertEqual(len(analysis["error_chain"]), 3)
        self.assertEqual(
            [item["level"] for item in analysis["error_chain"]],
            ["INFO", "WARN", "ERROR"],
        )
        self.assertEqual(analysis["retries"]["log_count"], 1)
        self.assertEqual(analysis["retries"]["reported_count"], 3)
        self.assertEqual(analysis["duration_comparison"]["failed"], 600000.0)
        self.assertEqual(
            analysis["duration_comparison"]["earlier_good_median"], 210000.0
        )
        self.assertAlmostEqual(analysis["duration_comparison"]["ratio"], 600000 / 210000)
        self.assertEqual(
            analysis["volume_comparison"]["rows_loaded_shipments"]["failed"], 100.0
        )
        self.assertEqual(
            analysis["volume_comparison"]["rows_loaded_shipments"][
                "earlier_good_median"
            ],
            1100.0,
        )
        self.assertIn("ERROR_CHAIN", analysis["summary"])
        self.assertIn("RETRIES", analysis["summary"])
        self.assertIn("DURATION_COMPARISON", analysis["summary"])
        self.assertIn("VOLUME_COMPARISON[rows_loaded_shipments]", analysis["summary"])

    def test_bundle_run_analysis_reaches_diagnosis_and_bootstrap_summary(self):
        bundle = ROOT / "bundles" / "grid-incident"
        incident = json.loads((bundle / "incident.json").read_text(encoding="utf-8"))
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
                max_tool_calls=25,
            )
            agent = IncidentAgent(
                settings=settings,
                llm=InvalidClient(),
                trace_path=root / "trace.jsonl",
                bundle_dir=bundle,
            )
            result = agent.run(incident)
            analysis = result.diagnosis.metadata.run_analysis
            self.assertEqual(analysis["failed_run"]["run_id"], "grid-run-7042")
            self.assertEqual(analysis["duration_comparison"]["failed"], 240000.0)
            self.assertEqual(
                analysis["duration_comparison"]["earlier_good_median"], 120000.0
            )
            self.assertEqual(analysis["duration_comparison"]["earlier_good_count"], 1)
            self.assertEqual(len(analysis["error_chain"]), 2)
            self.assertIn("RUN_ANALYSIS", agent.bootstrap_summary)
            self.assertIn("DURATION_COMPARISON", agent.bootstrap_summary)


if __name__ == "__main__":
    unittest.main()
