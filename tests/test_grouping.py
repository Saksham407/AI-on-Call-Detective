import importlib.util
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
from connectors import ConnectorContext, MetricsConnector


def load_monitor_core():
    path = ROOT / "platform" / "ingestion" / "app" / "monitor_core.py"
    spec = importlib.util.spec_from_file_location("platform_monitor_core", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def real_operational_signals():
    monitor_core = load_monitor_core()
    config = {
        "monitor": {
            "operational": {
                "job_failure": {
                    "enabled": True,
                    "signal_name": "pipeline.job_failure",
                    "severity": "critical",
                },
                "data_quality": {
                    "enabled": True,
                    "min_failed_metrics": 1,
                    "signal_name": "pipeline.data_quality_failures",
                    "severity": "critical",
                },
            }
        }
    }
    context = {
        "latest_ingestion_run": {
            "run_id": "ing-real-1",
            "status": "failed",
            "started_at": "2026-12-23T05:25:00Z",
            "finished_at": "2026-12-23T05:26:19Z",
        },
        "failed_quality_metrics": [
            {"metric_name": "summary_populated", "metric_value": 1.0, "threshold": 10.0}
        ],
    }
    return monitor_core.compute_operational_signals(
        config, context, emitted_at="2026-12-23T05:26:20Z"
    )["signals"]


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

    def test_wrapped_metric_rows_group_by_nested_signal_timestamp(self):
        rows = [
            {
                "signal_id": f"sig-monitor-{index}",
                "run_id": "mon-20261226T155004Z",
                "emitted_at": "2026-12-26T15:50:04Z",
                "metric_name": "delivery.shipment_volume",
                "signal": {
                    "id": f"sig-monitor-{index}",
                    "timestamp": "2026-12-18T00:00:00Z",
                    "service": "logistics-pipeline",
                    "asset": "marts.daily_delivery_summary",
                    "name": "delivery.shipment_volume",
                    "severity": "warning",
                    "labels": {
                        "summary_date": "2026-12-18",
                        "carrier": carrier,
                        "service_level": "express",
                    },
                },
            }
            for index, carrier in enumerate(("ORBIT_FREIGHT", "NOVA_POST"))
        ]
        groups = group_signals(rows)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["signal_count"], 2)
        self.assertEqual(groups[0]["first_seen"], "2026-12-18T00:00:00Z")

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
    def test_agent_groups_real_signals_file_with_metadata_signal(self):
        signals = real_operational_signals()
        self.assertEqual(
            {item["name"] for item in signals},
            {"pipeline.job_failure", "pipeline.data_quality_failures"},
        )
        job_signal = next(
            item for item in signals if item["name"] == "pipeline.job_failure"
        )
        run_id = job_signal["labels"]["run_id"]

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
                    usage=TokenUsage(),
                    latency_ms=1.0,
                    model="fake-model",
                    raw={},
                )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifacts = root / "platform" / "artifacts"
            artifacts.mkdir(parents=True)
            (artifacts / "signals.jsonl").write_text(
                "\n".join(json.dumps(item, sort_keys=True) for item in signals) + "\n",
                encoding="utf-8",
            )
            context = ConnectorContext(
                workspace_root=root,
                platform_root=root / "platform",
                runtime_repo=root / "runtime" / "platform-repo",
                artifacts_dir=artifacts,
                dsn=None,
                db=None,
            )
            settings = AgentSettings(
                model="fake-model",
                workspace_root=root,
                platform_root=root / "platform",
                runtime_repo=root / "runtime" / "platform-repo",
                artifacts_dir=artifacts,
                token_budget=200000,
                diagnosis_reserve_tokens=1000,
                max_tokens=512,
            )
            agent = IncidentAgent(
                settings=settings,
                llm=FakeClient(),
                connector_registry={"metrics": MetricsConnector(context=context)},
                connector_context=context,
                trace_path=root / "trace.jsonl",
            )
            result = agent.run(
                {
                    "incident_id": f"mon-{run_id}-job_failure",
                    "services": ["logistics-pipeline"],
                    "assets": ["ops.pipeline_runs"],
                    "symptom": "ingestion job failed",
                    "window": {
                        "start": "2026-12-23T05:16:00Z",
                        "end": "2026-12-23T05:36:00Z",
                    },
                    "metadata": {
                        "run_id": run_id,
                        "signal": job_signal,
                    },
                }
            )
            event = next(
                item for item in result.trace_events if item.step == "GROUP_SIGNALS"
            )
            groups = event.attributes["groups"]
            self.assertEqual(len(groups), 1)
            self.assertEqual(groups[0]["signal_count"], 2)
            self.assertEqual(set(groups[0]["names"]), {
                "pipeline.job_failure",
                "pipeline.data_quality_failures",
            })
            self.assertEqual(groups[0]["run_ids"], [run_id])
            self.assertEqual(groups[0]["severity"], "critical")

    def test_unfamiliar_signal_fields_and_missing_source_still_produce_report(self):
        signals = real_operational_signals()
        unfamiliar = json.loads(json.dumps(signals[0]))
        unfamiliar["vendor_extension"] = {
            "queue_shard": "shard-z",
            "nested": {"unexpected": [1, 2, 3]},
        }
        unfamiliar["attributes"]["unfamiliar_metric_field"] = {"x": True}
        unfamiliar["labels"]["custom_label"] = "from-third-party-monitor"

        class FakeClient:
            def __init__(self):
                self.calls = 0

            def chat(self, messages, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    content = json.dumps(
                        {
                            "incident_summary": "unfamiliar signal observed",
                            "primary_symptom": "unknown signal",
                            "affected_components": ["logistics-pipeline"],
                            "initial_hypothesis_areas": ["unknown"],
                            "recommended_connectors": ["metrics"],
                            "playbook_ids": ["generic_fallback"],
                        }
                    )
                else:
                    content = "not json"
                return LLMResponse(
                    content=content,
                    usage=TokenUsage(),
                    latency_ms=1.0,
                    model="fake-model",
                    raw={},
                )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifacts = root / "platform" / "artifacts"
            artifacts.mkdir(parents=True)
            context = ConnectorContext(
                workspace_root=root,
                platform_root=root / "platform",
                runtime_repo=root / "runtime" / "platform-repo",
                artifacts_dir=artifacts,
                dsn=None,
                db=None,
            )
            settings = AgentSettings(
                model="fake-model",
                workspace_root=root,
                platform_root=root / "platform",
                runtime_repo=root / "runtime" / "platform-repo",
                artifacts_dir=artifacts,
                token_budget=200000,
                diagnosis_reserve_tokens=1000,
                max_tokens=512,
            )
            agent = IncidentAgent(
                settings=settings,
                llm=FakeClient(),
                connector_registry={"metrics": MetricsConnector(context=context)},
                connector_context=context,
                trace_path=root / "trace.jsonl",
            )
            result = agent.run(
                {
                    "incident_id": "mon-unfamiliar-fields",
                    "services": ["logistics-pipeline"],
                    "assets": ["ops.pipeline_runs"],
                    "symptom": "unfamiliar signal with missing data sources",
                    "window": {
                        "start": "2026-12-23T05:16:00Z",
                        "end": "2026-12-23T05:36:00Z",
                    },
                    "metadata": {
                        "run_id": unfamiliar["labels"]["run_id"],
                        "signal": unfamiliar,
                        "unrecognized_top_level_field": {"a": 1},
                    },
                }
            )
            self.assertIsNotNone(result.diagnosis)
            self.assertEqual(result.diagnosis.verdict.value, "confirmed")
            self.assertEqual(
                result.diagnosis.metadata.incident_status.value, "real_incident"
            )
            self.assertEqual(
                result.diagnosis.metadata.root_cause_certainty.value, "unknown"
            )
            self.assertEqual(result.diagnosis.confidence.level.value, "low")
            self.assertTrue(
                any(
                    event.step == "DIAGNOSE" and event.status == "fallback"
                    for event in result.trace_events
                )
            )

    def test_agent_groups_database_signal_rows_with_nested_signal_document(self):
        signals = real_operational_signals()
        rows = []
        for item in signals:
            rows.append(
                {
                    "signal_id": item["id"],
                    "run_id": "mon-20261223T052620Z-abc",
                    "emitted_at": item["ingested_at"],
                    "metric_name": item["name"],
                    "service": item["service"],
                    "summary_date": None,
                    "carrier": None,
                    "service_level": None,
                    "value": item["value"],
                    "baseline_median": 0.0,
                    "z_score": 1.0,
                    "threshold": 0.0,
                    "severity": item["attributes"]["severity"],
                    "signal": item,
                }
            )
        groups = group_signals(rows)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["signal_count"], 2)
        self.assertEqual(groups[0]["run_ids"], ["ing-real-1"])
        self.assertEqual(groups[0]["severity"], "critical")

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
