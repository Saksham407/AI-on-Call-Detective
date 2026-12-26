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
from agent.metric_signals import (
    build_assessment,
    build_volume_counts_sql,
    extract_metric_targets,
    is_metric_signal,
)
from agent.platform_profile import load_platform_profile
from agent.schemas import TokenUsage, Verdict
from agent.state_machine import IncidentAgent


class FakeClient:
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
        "timestamp": "2026-12-18T00:00:06Z",
        "content": {"trust": "untrusted", "data": data},
        "masked_content": data,
        "sha256": "1" * 64,
    }


def value_signal():
    return {
        "id": "sig:monitor:value-1",
        "schema_version": "1.0",
        "incident_id": "mon-value-anomaly",
        "connector": "monitor",
        "kind": "metric",
        "name": "delivery.on_time_rate",
        "service": "logistics-pipeline",
        "asset": "marts.daily_delivery_summary",
        "timestamp": "2026-12-18T00:00:00Z",
        "value": 0.1,
        "labels": {
            "carrier": "ORBIT_FREIGHT",
            "service_level": "express",
            "summary_date": "2026-12-18",
            "metric": "on_time_rate",
        },
        "attributes": {
            "message": "delivery.on_time_rate for ORBIT_FREIGHT/express on 2026-12-18 was 0.1 versus baseline 0.9.",
            "severity": "warning",
        },
    }


def value_rows():
    rows = []
    for day, value in (
        ("2026-12-18", 1),
        ("2026-12-11", 9),
        ("2026-12-04", 9),
        ("2026-11-27", 9),
        ("2026-11-20", 9),
    ):
        for layer in ("source", "staging", "mart"):
            rows.append(
                {
                    "source_layer": layer,
                    "summary_date": day,
                    "carrier": "ORBIT_FREIGHT",
                    "service_level": "express",
                    "shipment_count": value,
                }
            )
    return rows


def connectors():
    signal = value_signal()
    rows = value_rows()

    def sql_handler(args):
        sql = str(args.get("sql") or "").lower()
        if "requested_dates" in sql or "source_layer" in sql:
            return fake_evidence(
                "ev:sql:volume-layers",
                "sql_select",
                {"available": True, "records": rows},
                args,
            )
        if "where passed = false" in sql:
            return fake_evidence(
                "ev:sql:failed",
                "sql_select",
                {"available": True, "records": []},
                args,
            )
        if "ops.data_quality_metrics q" in sql:
            return fake_evidence(
                "ev:sql:quality",
                "sql_select",
                {
                    "available": True,
                    "records": [
                        {
                            "run_id": "ing-latest",
                            "metric_name": "row_count_positive",
                            "metric_value": 1,
                            "threshold": 0,
                            "passed": True,
                        }
                    ],
                },
                args,
            )
        if "source_start_date" in sql:
            return fake_evidence(
                "ev:sql:range",
                "sql_select",
                {
                    "available": True,
                    "records": [
                        {
                            "source_start_date": "2026-11-20",
                            "source_end_date": "2026-12-20",
                            "source_rows": 100,
                        }
                    ],
                },
                args,
            )
        return fake_evidence("ev:sql:other", "sql_select", {"available": True, "records": []}, args)

    def config_handler(args):
        name = str(args.get("name") or "")
        if name == ".":
            return fake_evidence(
                "ev:config:listing",
                "config",
                {"available": True, "files": ["pipeline.yaml", "calendar.yaml"]},
                args,
            )
        if name == "calendar.yaml":
            return fake_evidence(
                "ev:config:calendar",
                "config",
                {
                    "path": "config/calendar.yaml",
                    "data": {
                        "holidays": [
                            {
                                "date": "2026-12-18",
                                "name": "Regional carrier holiday",
                                "notes": "Reduced service schedule is expected for this date.",
                            }
                        ]
                    },
                },
                args,
            )
        return fake_evidence(
            "ev:config:pipeline",
            "config",
            {"path": "config/pipeline.yaml", "data": {"quality": {"min_rows": 10}}},
            args,
        )

    def run_history(args):
        return fake_evidence(
            "ev:run_history:runs",
            "run_history",
            {
                "available": True,
                "records": [
                    {
                        "run_id": "mon-latest",
                        "pipeline_name": "monitor",
                        "status": "succeeded",
                        "started_at": "2026-12-18T00:00:01Z",
                        "finished_at": "2026-12-18T00:00:02Z",
                        "error_message": None,
                    },
                    {
                        "run_id": "ing-latest",
                        "pipeline_name": "ingestion",
                        "status": "succeeded",
                        "started_at": "2026-12-18T00:00:02Z",
                        "finished_at": "2026-12-18T00:00:04Z",
                        "error_message": None,
                    },
                ],
            },
            args,
        )

    return {
        "run_history": DynamicConnector("run_history", run_history),
        "sql_select": DynamicConnector("sql_select", sql_handler),
        "logs": DynamicConnector(
            "logs",
            lambda args: fake_evidence("ev:logs:empty", "logs", {"available": True, "records": []}, args),
        ),
        "git_history": DynamicConnector(
            "git_history",
            lambda args: fake_evidence("ev:git_history:recent", "git_history", {"available": True, "records": []}, args),
        ),
        "git_diff": DynamicConnector(
            "git_diff",
            lambda args: fake_evidence("ev:git_diff:head", "git_diff", {"available": True, "diff": "unchanged"}, args),
        ),
        "config": DynamicConnector("config", config_handler),
        "metrics": DynamicConnector(
            "metrics",
            lambda args: fake_evidence(
                "ev:metrics:signals", "metrics", {"available": True, "records": [signal]}, args
            ),
        ),
        "schema": DynamicConnector(
            "schema",
            lambda args: fake_evidence("ev:schema:catalog", "schema", {"available": True, "records": []}, args),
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
    }


def triage():
    return {
        "incident_summary": "Value anomaly for delivery.on_time_rate.",
        "primary_symptom": "delivery.on_time_rate dropped on 2026-12-18",
        "affected_components": ["marts.daily_delivery_summary"],
        "initial_hypothesis_areas": ["expected change", "pipeline"],
        "recommended_connectors": ["sql_select", "config"],
        "playbook_ids": [],
    }


def hypotheses():
    return {
        "hypotheses": [
            {
                "id": "hyp-expected",
                "statement": "The value anomaly reflects an expected lower-volume calendar day with reconciled layers.",
                "failure_domain": "unknown",
                "component": "marts.daily_delivery_summary",
                "mechanism": "expected change",
                "trigger": "calendar",
                "predictions": ["counts reconcile across layers and calendar explains date"],
                "disproof": ["counts do not reconcile or no calendar evidence"],
                "is_no_incident": True,
                "prior": 0.5,
            },
            {
                "id": "hyp-pipeline",
                "statement": "A pipeline transformation defect produced the value anomaly.",
                "failure_domain": "sql_transformation",
                "component": "marts.daily_delivery_summary",
                "mechanism": "wrong aggregation",
                "trigger": "code change",
                "predictions": ["layer counts differ"],
                "disproof": ["layer counts reconcile"],
                "is_no_incident": False,
                "prior": 0.5,
            },
        ]
    }


def plan():
    return {
        "decision_summary": "Inspect layer reconciliation.",
        "tool_call": {
            "tool": "sql_select",
            "arguments": {"sql": "SELECT 1", "limit": 1},
            "rationale": "confirm",
            "discriminates": {"hyp-expected": "reconciles", "hyp-pipeline": "mismatch"},
            "separation_score": 0.8,
            "targets": ["hyp-expected", "hyp-pipeline"],
        },
    }


def evaluate():
    return {
        "decision_summary": "Layer counts reconcile and calendar explains the date.",
        "evaluations": [
            {
                "hypothesis_id": "hyp-expected",
                "status": "supported",
                "score": 0.9,
                "supporting_evidence_ids": ["ev:sql:volume-layers", "ev:config:calendar"],
                "contradicting_evidence_ids": [],
                "missing_evidence": [],
                "rationale": "Reconciled counts and calendar explanation.",
            },
            {
                "hypothesis_id": "hyp-pipeline",
                "status": "refuted",
                "score": 0.1,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": ["ev:sql:volume-layers"],
                "missing_evidence": [],
                "rationale": "Counts reconcile across layers.",
            },
        ],
        "stop": True,
        "selected_hypothesis_id": "hyp-expected",
    }


def diagnose():
    return {
        "verdict": "false_alarm",
        "failure_domain": "unknown",
        "severity": "info",
        "root_cause": {
            "summary": "Value anomaly is expected because layer counts reconcile and the calendar marks 2026-12-18 as a reduced schedule day.",
            "component": "marts.daily_delivery_summary",
            "mechanism": "expected calendar change",
            "trigger": "calendar",
            "onset_at": "2026-12-18T00:00:00Z",
            "evidence_ids": ["ev:sql:volume-layers", "ev:config:calendar"],
            "evidence_quote": "2026-12-18",
        },
        "causal_chain": [],
        "timeline": [],
        "affected_assets": [
            {
                "asset": "marts.daily_delivery_summary",
                "service": "logistics-pipeline",
                "impact": "expected calendar variation",
                "first_seen": "2026-12-18T00:00:00Z",
                "evidence_ids": ["ev:sql:volume-layers"],
                "evidence_quote": "2026-12-18",
            }
        ],
        "confidence": {"level": "high", "score": 0.9, "reasons": ["reconciled"]},
        "rejected_hypotheses": [
            {
                "hypothesis_id": "hyp-pipeline",
                "statement": "Pipeline defect.",
                "failure_domain": "sql_transformation",
                "component": "marts.daily_delivery_summary",
                "reason_rejected": "Layer counts reconcile.",
                "contradicting_evidence_ids": ["ev:sql:volume-layers"],
                "score_at_rejection": 0.1,
                "evidence_quote": "2026-12-18",
            }
        ],
        "missing_evidence": [],
        "decision_summary": "False alarm explained by calendar.",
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


class ValueAnomalyReconciliationTests(unittest.TestCase):
    def test_volume_sql_filters_every_layer_by_same_date_and_dimensions(self):
        profile = load_platform_profile(explicit=ROOT / "config" / "platform_profile.yaml")
        targets = extract_metric_targets([value_signal()], profile)
        sql = build_volume_counts_sql(
            ["2026-12-18", "2026-12-11"], profile=profile, targets=targets
        )
        lowered = sql.lower()
        self.assertEqual(lowered.count("from requested_slices"), 3)
        self.assertIn("'orbit_freight'", lowered)
        self.assertIn("'express'", lowered)
        for layer_date in (
            "(s.shipped_at at time zone 'utc')::date",
            "m.summary_date",
        ):
            self.assertIn(layer_date, lowered)
        self.assertIn("'2026-12-11'::date", lowered)
        partial = [{**targets[0], "dimensions": {"carrier": "ORBIT_FREIGHT"}}]
        self.assertEqual(
            build_volume_counts_sql(["2026-12-18"], profile=profile, targets=partial),
            "",
        )

    def test_reconciliation_refuses_unlike_dimension_counts(self):
        profile = load_platform_profile(explicit=ROOT / "config" / "platform_profile.yaml")
        target = extract_metric_targets([value_signal()], profile)[0]
        rows = [
            {
                "source_layer": layer,
                "summary_date": "2026-12-18",
                "carrier": carrier,
                "service_level": "express",
                "shipment_count": 5,
            }
            for layer, carrier in (
                ("source", "ORBIT_FREIGHT"),
                ("staging", "ORBIT_FREIGHT"),
                ("mart", "NOVA_POST"),
            )
        ]
        store = {
            "ev:volume": fake_evidence(
                "ev:volume", "sql_select", {"available": True, "records": rows}
            )
        }
        assessment = build_assessment(
            [target],
            store,
            "ev:volume",
            "ev:run_history:runs",
            None,
            None,
            profile=profile,
        )
        self.assertFalse(assessment["reconciles_across_layers"])
        self.assertTrue(assessment["layer_mismatches"])
        self.assertIsNone(assessment["targets"][0]["mart"])
        partial_target = {**target, "dimensions": {"carrier": "ORBIT_FREIGHT"}}
        partial_assessment = build_assessment(
            [partial_target],
            store,
            "ev:volume",
            "ev:run_history:runs",
            None,
            None,
            profile=profile,
        )
        self.assertFalse(partial_assessment["reconciles_across_layers"])
        for layer in ("source", "staging", "mart"):
            self.assertIsNone(partial_assessment["targets"][0][layer])

    def test_profile_declares_value_and_volume_metric_signals(self):
        profile = load_platform_profile(explicit=ROOT / "config" / "platform_profile.yaml")
        names = set(profile.metric_signal_names())
        for expected in (
            "delivery.shipment_volume",
            "delivery.exception_rate",
            "delivery.on_time_rate",
            "delivery.avg_delivery_hours",
        ):
            self.assertIn(expected, names)
        signal = value_signal()
        self.assertTrue(is_metric_signal(signal, profile))
        targets = extract_metric_targets([signal], profile)
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0]["date"], "2026-12-18")

    def test_value_anomaly_reconciles_layers_and_uses_calendar(self):
        signal = value_signal()
        incident = {
            "incident_id": "mon-value-anomaly",
            "services": ["logistics-pipeline"],
            "assets": ["marts.daily_delivery_summary"],
            "symptom": signal["attributes"]["message"],
            "severity": "medium",
            "window": {
                "start": "2026-12-23T00:00:00Z",
                "end": "2026-12-23T01:00:00Z",
            },
            "metadata": {"signal": signal},
        }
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
            client = FakeClient(
                [triage(), hypotheses(), plan(), evaluate(), diagnose(), skeptic()]
            )
            agent = IncidentAgent(
                settings=settings,
                llm=client,
                connector_registry=connectors(),
                trace_path=root / "trace.jsonl",
            )
            result = agent.run(incident)
            assessment = result.diagnosis.metadata.false_alarm_assessment
            self.assertTrue(assessment["applicable"])
            self.assertTrue(assessment["reconciles_across_layers"])
            self.assertEqual(assessment["targets"][0]["date"], "2026-12-18")
            self.assertEqual(assessment["targets"][0]["dimensions"]["carrier"], "ORBIT_FREIGHT")
            self.assertIn("ev:config:calendar", assessment["explanation_evidence_ids"])
            self.assertEqual(result.diagnosis.verdict, Verdict.false_alarm)
            self.assertEqual(result.diagnosis.metadata.incident_status.value, "false_alarm")
            self.assertIn("VOLUME_STANDARD_EVIDENCE", agent.bootstrap_summary)
            volume_calls = [
                call
                for call in agent.connector_registry["sql_select"].calls
                if "requested_dates" in str(call.get("sql") or "").lower()
            ]
            self.assertEqual(len(volume_calls), 1)


if __name__ == "__main__":
    unittest.main()
