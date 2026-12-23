import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.bundles import load_bundle_incident
from agent.config import AgentSettings
from agent.grouping import group_signals, primary_group
from agent.llm import LLMResponse
from agent.schemas import TokenUsage
from agent.state_machine import IncidentAgent


class SignalGroupingTests(unittest.TestCase):
    def test_related_signals_group_into_one_incident(self):
        signals = [
            {
                "id": "sig-a",
                "timestamp": "2026-01-01T00:05:00Z",
                "service": "orders",
                "asset": "marts.orders_summary",
                "severity": "warning",
                "name": "delivery.on_time_rate",
            },
            {
                "id": "sig-b",
                "timestamp": "2026-01-01T00:07:00Z",
                "service": "orders",
                "asset": "ops.pipeline_runs",
                "severity": "critical",
                "name": "pipeline.job_failure",
            },
            {
                "id": "sig-c",
                "timestamp": "2026-01-01T03:00:00Z",
                "service": "billing",
                "asset": "marts.billing_summary",
                "severity": "warning",
                "name": "delivery.on_time_rate",
            },
        ]
        groups = group_signals(signals, max_gap_seconds=900)
        self.assertEqual(len(groups), 2)
        primary = primary_group(groups)
        self.assertEqual(primary["services"], ["orders"])
        self.assertEqual(primary["signal_ids"], ["sig-a", "sig-b"])
        self.assertEqual(primary["severity"], "critical")
        self.assertEqual(primary["first_seen"], "2026-01-01T00:05:00Z")
        other = next(group for group in groups if group is not primary)
        self.assertEqual(other["signal_ids"], ["sig-c"])
        again = group_signals(signals, max_gap_seconds=900)
        self.assertEqual(groups, again)

    def test_grouping_tolerates_missing_timestamps_and_entities(self):
        signals = [
            {"id": "sig-1", "message": "one"},
            {"id": "sig-2", "message": "two"},
        ]
        groups = group_signals(signals)
        self.assertEqual(sum(group["signal_count"] for group in groups), 2)
        self.assertEqual(group_signals([]), [])

    def test_job_failure_and_data_quality_signals_of_one_run_group_together(self):
        signals = [
            {
                "id": "sig-job",
                "emitted_at": "2026-12-23T05:26:19Z",
                "service": "logistics-pipeline",
                "asset": "ops.pipeline_runs",
                "name": "pipeline.job_failure",
                "severity": "critical",
                "labels": {"run_id": "ing-run-1", "metric": "job_failure"},
            },
            {
                "id": "sig-dq",
                "emitted_at": "2026-12-23T05:26:19Z",
                "service": "logistics-pipeline",
                "asset": "ops.data_quality_metrics",
                "name": "pipeline.data_quality_failures",
                "severity": "critical",
                "labels": {"run_id": "ing-run-1", "metric": "data_quality_failures"},
            },
        ]
        groups = group_signals(signals)
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group["signal_count"], 2)
        self.assertEqual(group["run_ids"], ["ing-run-1"])
        self.assertEqual(
            set(group["names"]),
            {"pipeline.job_failure", "pipeline.data_quality_failures"},
        )

    def test_bundle_incident_groups_related_signals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "alerts.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "id": "alert-1",
                                "timestamp": "2026-01-01T00:05:00Z",
                                "service": "orders",
                                "severity": "critical",
                                "message": "orders freshness alert",
                            }
                        ),
                        json.dumps(
                            {
                                "id": "alert-2",
                                "timestamp": "2026-01-01T00:06:00Z",
                                "service": "orders",
                                "severity": "warning",
                                "message": "orders job error",
                            }
                        ),
                        json.dumps(
                            {
                                "id": "alert-3",
                                "timestamp": "2026-01-01T04:00:00Z",
                                "service": "billing",
                                "severity": "warning",
                                "message": "billing metric alert",
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            incident = load_bundle_incident(root)
            groups = incident["metadata"]["signal_groups"]
            self.assertEqual(len(groups), 2)
            primary = incident["metadata"]["primary_signal_group"]
            self.assertEqual(primary["services"], ["orders"])
            self.assertEqual(primary["signal_ids"], ["alert-1", "alert-2"])
            self.assertEqual(incident["services"], ["orders"])


class AgentSignalGroupingTests(unittest.TestCase):
    def test_agent_emits_grouping_trace_and_metadata(self):
        class FakeClient:
            def __init__(self):
                self.calls = 0

            def chat(self, messages, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    content = json.dumps(
                        {
                            "incident_summary": "orders failure",
                            "primary_symptom": "orders freshness alert",
                            "affected_components": ["orders"],
                            "initial_hypothesis_areas": ["data"],
                            "recommended_connectors": ["alerts", "metrics"],
                            "playbook_ids": ["data_pipeline"],
                        }
                    )
                else:
                    content = "not json"
                return LLMResponse(
                    content=content,
                    usage=TokenUsage(prompt_tokens=5, completion_tokens=5, total_tokens=10),
                    latency_ms=1.0,
                    model="fake-model",
                    raw={},
                )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "alerts.jsonl").write_text(
                json.dumps(
                    {
                        "id": "alert-1",
                        "timestamp": "2026-01-01T00:05:00Z",
                        "service": "orders",
                        "severity": "critical",
                        "message": "orders freshness alert",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            settings = AgentSettings(
                model="fake-model",
                workspace_root=root,
                platform_root=root,
                runtime_repo=root / "runtime",
                artifacts_dir=root / "artifacts",
                token_budget=200000,
                diagnosis_reserve_tokens=1000,
                max_tokens=512,
            )
            agent = IncidentAgent(
                settings=settings,
                llm=FakeClient(),
                trace_path=root / "trace.jsonl",
                bundle_dir=root,
            )
            result = agent.run(load_bundle_incident(root))
            events = [
                event for event in result.trace_events if event.step == "GROUP_SIGNALS"
            ]
            self.assertEqual(len(events), 1)
            self.assertGreaterEqual(events[0].attributes["group_count"], 1)
            self.assertTrue(result.diagnosis.metadata.signal_groups)

    def test_agent_groups_job_failure_and_data_quality_signals_of_one_run(self):
        class FakeClient:
            def __init__(self):
                self.calls = 0

            def chat(self, messages, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    content = json.dumps(
                        {
                            "incident_summary": "pipeline failure",
                            "primary_symptom": "job failed",
                            "affected_components": ["logistics-pipeline"],
                            "initial_hypothesis_areas": ["data"],
                            "recommended_connectors": ["metrics"],
                            "playbook_ids": ["data_pipeline"],
                        }
                    )
                else:
                    content = "not json"
                return LLMResponse(
                    content=content,
                    usage=TokenUsage(prompt_tokens=5, completion_tokens=5, total_tokens=10),
                    latency_ms=1.0,
                    model="fake-model",
                    raw={},
                )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            signal = {
                "id": "sig-job",
                "timestamp": "2026-12-23T05:26:19Z",
                "service": "logistics-pipeline",
                "asset": "ops.pipeline_runs",
                "name": "pipeline.job_failure",
                "severity": "critical",
                "labels": {"run_id": "ing-run-1", "metric": "job_failure"},
            }
            (root / "incident.json").write_text(
                json.dumps(
                    {
                        "incident_id": "INC-GROUP-RUN",
                        "services": ["logistics-pipeline"],
                        "assets": ["ops.pipeline_runs", "ops.data_quality_metrics"],
                        "symptom": "ingestion job failed",
                        "window": {
                            "start": "2026-12-23T05:16:00Z",
                            "end": "2026-12-23T05:36:00Z",
                        },
                        "metadata": {"signal": signal, "run_id": "ing-run-1"},
                    }
                ),
                encoding="utf-8",
            )
            (root / "metrics.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps(signal),
                        json.dumps(
                            {
                                "id": "sig-dq",
                                "timestamp": "2026-12-23T05:26:19Z",
                                "service": "logistics-pipeline",
                                "asset": "ops.data_quality_metrics",
                                "name": "pipeline.data_quality_failures",
                                "severity": "critical",
                                "labels": {
                                    "run_id": "ing-run-1",
                                    "metric": "data_quality_failures",
                                },
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            settings = AgentSettings(
                model="fake-model",
                workspace_root=root,
                platform_root=root,
                runtime_repo=root / "runtime",
                artifacts_dir=root / "artifacts",
                token_budget=200000,
                diagnosis_reserve_tokens=1000,
                max_tokens=512,
            )
            agent = IncidentAgent(
                settings=settings,
                llm=FakeClient(),
                trace_path=root / "trace.jsonl",
                bundle_dir=root,
            )
            result = agent.run(load_bundle_incident(root))
            event = next(
                item for item in result.trace_events if item.step == "GROUP_SIGNALS"
            )
            groups = event.attributes["groups"]
            self.assertEqual(len(groups), 1)
            self.assertEqual(groups[0]["signal_count"], 2)
            self.assertEqual(
                set(groups[0]["names"]),
                {"pipeline.job_failure", "pipeline.data_quality_failures"},
            )
            self.assertEqual(groups[0]["run_ids"], ["ing-run-1"])
            self.assertEqual(
                result.diagnosis.metadata.signal_groups[0]["signal_count"], 2
            )


if __name__ == "__main__":
    unittest.main()
