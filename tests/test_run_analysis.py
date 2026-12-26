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
from agent.schemas import TokenUsage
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


class FailedRunAnalysisTests(unittest.TestCase):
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
