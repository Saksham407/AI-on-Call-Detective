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
    build_volume_counts_sql,
    explanation_matches,
    extract_metric_targets,
    is_metric_signal,
)
from agent.schemas import TokenUsage, Verdict
from agent.state_machine import IncidentAgent

MODEL = "fake-model"
VOLUME_ID = "ev:sql:volume-layers"
QUALITY_ID = "ev:sql:quality-checks"
FAILED_ID = "ev:sql:failed-checks"
RANGE_ID = "ev:sql:source-range"
OTHER_SQL_ID = "ev:sql:model-query"
RUN_ID = "ev:run_history:runs"
LOGS_ID = "ev:logs:empty"
CONFIG_PIPELINE_ID = "ev:config:pipeline"
CONFIG_LIST_ID = "ev:config:listing"
CONFIG_CALENDAR_ID = "ev:config:calendar"
GIT_HISTORY_ID = "ev:git_history:recent"
GIT_DIFF_ID = "ev:git_diff:head"
SCHEMA_ID = "ev:schema:catalog"
LINEAGE_ID = "ev:lineage:default"


def fake_evidence(evidence_id, source, data, arguments=None, timestamp="2026-12-18T00:00:06Z"):
    wrapped = {"trust": "untrusted", "untrusted": True, "data": data}
    return {
        "id": evidence_id,
        "source": source,
        "arguments": arguments or {},
        "timestamp": timestamp,
        "content": wrapped,
        "masked_content": data,
        "sha256": "1" * 64,
    }


def volume_signal():
    return {
        "id": "sig:monitor:volume-1",
        "schema_version": "1.0",
        "incident_id": "mon-2026-12-18-orbit_freight-express-shipment_volume",
        "connector": "monitor",
        "kind": "metric",
        "name": "delivery.shipment_volume",
        "service": "logistics-pipeline",
        "asset": "marts.daily_delivery_summary",
        "timestamp": "2026-12-18T00:00:00Z",
        "ingested_at": "2026-12-23T06:59:39Z",
        "value": 1.0,
        "unit": "count",
        "labels": {
            "carrier": "ORBIT_FREIGHT",
            "service_level": "express",
            "metric": "shipment_volume",
            "summary_date": "2026-12-18",
            "weekday": "Friday",
        },
        "attributes": {
            "severity": "warning",
            "message": "delivery.shipment_volume for ORBIT_FREIGHT/express on 2026-12-18 was 1.0 versus baseline 9.0.",
        },
    }


def volume_rows(source=1, staging=1, mart=1):
    rows = []
    for day, counts in (
        ("2026-12-18", {"source": source, "staging": staging, "mart": mart}),
        ("2026-12-11", {"source": 9, "staging": 9, "mart": 9}),
        ("2026-12-04", {"source": 10, "staging": 10, "mart": 10}),
        ("2026-11-27", {"source": 9, "staging": 9, "mart": 9}),
        ("2026-11-20", {"source": 8, "staging": 8, "mart": 8}),
    ):
        for layer in ("source", "staging", "mart"):
            rows.append(
                {
                    "source_layer": layer,
                    "summary_date": day,
                    "carrier": "ORBIT_FREIGHT",
                    "service_level": "express",
                    "shipment_count": counts[layer],
                }
            )
    return rows


class DynamicConnector:
    def __init__(self, name, handler):
        self.name = name
        self.description = f"dynamic {name}"
        self.handler = handler
        self.calls = []

    def validate_arguments(self, arguments):
        if arguments is None:
            return {}
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be a mapping")
        return dict(arguments)

    def run(self, arguments=None, **kwargs):
        arguments = dict(arguments or {})
        self.calls.append(arguments)
        return self.handler(arguments)


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.message_log = []

    def chat(self, messages, **kwargs):
        self.calls += 1
        self.message_log.append(messages)
        if not self.responses:
            raise RuntimeError("fake responses exhausted")
        item = self.responses.pop(0)
        if callable(item):
            item = item(messages)
        content = item if isinstance(item, str) else json.dumps(item)
        return LLMResponse(
            content=content,
            usage=TokenUsage(prompt_tokens=20, completion_tokens=20, total_tokens=40),
            latency_ms=2.0,
            model=MODEL,
            raw={},
        )


def build_connectors(
    layer_rows,
    calendar_explains=True,
    latest_ingestion_status="succeeded",
    quality_passed=True,
    calendar_date="2026-12-18",
):
    signal = volume_signal()

    def sql_handler(arguments):
        sql = str(arguments.get("sql") or "")
        lowered = sql.lower()
        if "where passed = false" in lowered:
            failed = []
            if quality_passed is False:
                failed = [
                    {
                        "id": 1,
                        "run_id": "ing-old",
                        "metric_name": "volume_reconciliation",
                        "passed": False,
                        "recorded_at": "2026-12-18T00:10:00Z",
                    }
                ]
            return fake_evidence(FAILED_ID, "sql_select", {"available": True, "records": failed}, arguments)
        if "requested_dates" in lowered or "source_layer" in lowered:
            return fake_evidence(VOLUME_ID, "sql_select", {"available": True, "records": layer_rows}, arguments)
        if "ops.data_quality_metrics q" in lowered:
            records = [
                {
                    "run_id": "ing-latest",
                    "metric_name": "row_count_positive",
                    "metric_value": 1,
                    "threshold": 0,
                    "passed": quality_passed,
                    "recorded_at": "2026-12-18T00:05:00Z",
                }
            ]
            return fake_evidence(QUALITY_ID, "sql_select", {"available": True, "records": records}, arguments)
        if "source_start_date" in lowered:
            return fake_evidence(
                RANGE_ID,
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
                arguments,
            )
        return fake_evidence(OTHER_SQL_ID, "sql_select", {"available": True, "records": []}, arguments)

    def config_handler(arguments):
        name = str(arguments.get("name") or "")
        if name == ".":
            files = ["pipeline.yaml"]
            if calendar_explains:
                files.append("calendar.yaml")
            return fake_evidence(CONFIG_LIST_ID, "config", {"available": True, "directory": True, "files": files}, arguments)
        if name == "calendar.yaml":
            if calendar_explains:
                data = {
                    "path": "config/calendar.yaml",
                    "format": "yaml",
                    "data": {
                        "holidays": [
                            {
                                "date": calendar_date,
                                "name": "Regional carrier holiday",
                                "notes": "Lower shipment volume is expected for this date.",
                            }
                        ]
                    },
                }
            else:
                data = {"available": False, "path": "calendar.yaml", "files": []}
            return fake_evidence(CONFIG_CALENDAR_ID, "config", data, arguments)
        data = {
            "path": "config/pipeline.yaml",
            "format": "yaml",
            "data": {
                "synthetic": {
                    "holiday_volume_factors": (
                        {calendar_date: 0.1} if calendar_explains else {}
                    )
                }
            },
        }
        return fake_evidence(CONFIG_PIPELINE_ID, "config", data, arguments)

    def run_history_handler(arguments):
        records = [
            {
                "run_id": "mon-latest",
                "pipeline_name": "monitor",
                "status": "succeeded",
                "started_at": "2026-12-23T06:59:39Z",
                "finished_at": "2026-12-23T06:59:40Z",
                "error_message": None,
            },
            {
                "run_id": "ing-latest",
                "pipeline_name": "ingestion",
                "status": latest_ingestion_status,
                "started_at": "2026-12-23T06:59:37Z",
                "finished_at": "2026-12-23T06:59:39Z",
                "error_message": None if latest_ingestion_status == "succeeded" else "job failed",
            },
        ]
        return fake_evidence(RUN_ID, "run_history", {"available": True, "records": records}, arguments)

    def git_diff_handler(arguments):
        if calendar_explains:
            diff = (
                "+  holiday_volume_factors:\n+    \"" + calendar_date + "\": 0.10\n"
            )
        else:
            diff = "+  retry_backoff_seconds: 5\n"
        return fake_evidence(
            GIT_DIFF_ID,
            "git_diff",
            {"available": True, "commit": "HEAD", "diff": diff, "paths": ["config/pipeline.yaml"]},
            arguments,
        )

    def git_history_handler(arguments):
        subject = (
            f"Add holiday schedule for {calendar_date}"
            if calendar_explains
            else "Update retry settings"
        )
        return fake_evidence(
            GIT_HISTORY_ID,
            "git_history",
            {
                "available": True,
                "records": [
                    {
                        "hash": "abc123",
                        "date": "2026-12-18T00:00:00Z",
                        "subject": subject,
                    }
                ],
            },
            arguments,
        )

    return {
        "metrics": DynamicConnector(
            "metrics",
            lambda args: fake_evidence(
                "ev:metrics:signals",
                "metrics",
                {"available": True, "records": [{"metric_name": signal["name"], "signal": signal, "value": 1}]},
                args,
            ),
        ),
        "sql_select": DynamicConnector("sql_select", sql_handler),
        "config": DynamicConnector("config", config_handler),
        "run_history": DynamicConnector("run_history", run_history_handler),
        "logs": DynamicConnector(
            "logs",
            lambda args: fake_evidence(LOGS_ID, "logs", {"available": True, "records": []}, args),
        ),
        "git_diff": DynamicConnector("git_diff", git_diff_handler),
        "git_history": DynamicConnector("git_history", git_history_handler),
        "schema": DynamicConnector(
            "schema",
            lambda args: fake_evidence(SCHEMA_ID, "schema", {"available": True, "records": []}, args),
        ),
        "lineage": DynamicConnector(
            "lineage",
            lambda args: fake_evidence(LINEAGE_ID, "lineage", {"datasets": [], "sources": []}, args),
        ),
    }


def triage_response():
    return {
        "incident_summary": "Delivery volume warning on 2026-12-18.",
        "primary_symptom": "delivery.shipment_volume below baseline",
        "affected_components": ["logistics-pipeline", "marts.daily_delivery_summary"],
        "initial_hypothesis_areas": ["data", "no real incident"],
        "recommended_connectors": ["sql_select", "config"],
    }


def hypotheses_response():
    return {
        "hypotheses": [
            {
                "id": "hyp-drop",
                "statement": "Source ingestion dropped rows for the flagged date.",
                "failure_domain": "data_quality",
                "component": "logistics-pipeline",
                "mechanism": "missing source shipments",
                "trigger": "unknown",
                "predictions": ["source count below mart count"],
                "disproof": ["source, staging, and mart counts reconcile"],
                "is_no_incident": False,
                "prior": 0.4,
            },
            {
                "id": "hyp-transform",
                "statement": "The mart transform undercounted rows.",
                "failure_domain": "sql_transformation",
                "component": "marts.daily_delivery_summary",
                "mechanism": "bad aggregation",
                "trigger": "unknown",
                "predictions": ["source count exceeds mart count"],
                "disproof": ["source, staging, and mart counts reconcile"],
                "is_no_incident": False,
                "prior": 0.3,
            },
            {
                "id": "hyp-false",
                "statement": "The volume drop is expected and all layers reconcile.",
                "failure_domain": "unknown",
                "component": "marts.daily_delivery_summary",
                "mechanism": "expected lower volume on flagged date",
                "trigger": "expected volume change",
                "predictions": ["counts reconcile across layers and checks are healthy"],
                "disproof": ["counts do not reconcile or no expected-change evidence exists"],
                "is_no_incident": True,
                "prior": 0.3,
            },
        ]
    }


def plan_response():
    return {
        "decision_summary": "Check logs before concluding.",
        "tool_call": {
            "tool": "logs",
            "arguments": {"level": "ERROR", "limit": 10},
            "rationale": "Confirm there are no error logs.",
            "discriminates": {
                "hyp-drop": "errors present",
                "hyp-false": "no errors",
            },
            "separation_score": 0.8,
            "targets": ["hyp-drop", "hyp-transform", "hyp-false"],
        },
    }


def evaluate_response():
    return {
        "decision_summary": "Reconciled counts and expected-change evidence support false alarm.",
        "evaluations": [
            {
                "hypothesis_id": "hyp-drop",
                "status": "refuted",
                "score": 0.1,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": [VOLUME_ID],
                "missing_evidence": [],
                "rationale": "Layer counts reconcile.",
            },
            {
                "hypothesis_id": "hyp-transform",
                "status": "refuted",
                "score": 0.1,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": [VOLUME_ID],
                "missing_evidence": [],
                "rationale": "Layer counts reconcile.",
            },
            {
                "hypothesis_id": "hyp-false",
                "status": "supported",
                "score": 0.9,
                "supporting_evidence_ids": [VOLUME_ID, RUN_ID],
                "contradicting_evidence_ids": [],
                "missing_evidence": [],
                "rationale": "Counts reconcile and healthy runs are observed.",
            },
        ],
        "stop": True,
        "selected_hypothesis_id": "hyp-false",
    }


def diagnose_false_alarm_response(calendar_available=True):
    explanation_evidence_id = CONFIG_CALENDAR_ID if calendar_available else CONFIG_PIPELINE_ID
    return {
        "verdict": "false_alarm",
        "failure_domain": "unknown",
        "severity": "high",
        "root_cause": {
            "summary": "Shipment counts reconcile across source, staging, and mart at 1 for 2026-12-18, and the holiday calendar explains the expected lower volume.",
            "component": "marts.daily_delivery_summary",
            "mechanism": "expected lower shipment volume on holiday",
            "trigger": "holiday schedule",
            "onset_at": "2026-12-18T00:00:00Z",
            "evidence_ids": [VOLUME_ID, explanation_evidence_id, RUN_ID, QUALITY_ID],
            "evidence_quote": "2026-12-18",
        },
        "causal_chain": [
            {
                "step": 1,
                "claim": "Lower shipment volume on 2026-12-18 is expected by the holiday calendar.",
                "component": "marts.daily_delivery_summary",
                "mechanism": "expected lower volume",
                "at": "2026-12-18T00:00:00Z",
                "evidence_ids": [explanation_evidence_id],
                "evidence_quote": "2026-12-18",
            }
        ],
        "timeline": [
            {
                "timestamp": "2026-12-18T00:00:00Z",
                "phase": "detection",
                "description": "Volume signal fired for 2026-12-18.",
                "service": "logistics-pipeline",
                "asset": "marts.daily_delivery_summary",
                "evidence_ids": [VOLUME_ID],
                "evidence_quote": "2026-12-18",
            }
        ],
        "affected_assets": [],
        "confidence": {
            "level": "high",
            "score": 0.9,
            "reasons": [f"Counts reconcile in {VOLUME_ID} and calendar evidence explains the date."],
        },
        "rejected_hypotheses": [
            {
                "hypothesis_id": "hyp-drop",
                "statement": "Source ingestion dropped rows.",
                "failure_domain": "data_quality",
                "component": "logistics-pipeline",
                "reason_rejected": "Layer counts reconcile.",
                "contradicting_evidence_ids": [VOLUME_ID],
                "score_at_rejection": 0.1,
                "evidence_quote": "2026-12-18",
            },
            {
                "hypothesis_id": "hyp-transform",
                "statement": "The mart transform undercounted rows.",
                "failure_domain": "sql_transformation",
                "component": "marts.daily_delivery_summary",
                "reason_rejected": "Layer counts reconcile.",
                "contradicting_evidence_ids": [VOLUME_ID],
                "score_at_rejection": 0.1,
                "evidence_quote": "2026-12-18",
            },
        ],
        "missing_evidence": [],
        "impact": {
            "first_affected_component": "marts.daily_delivery_summary",
            "business_impact": "high",
            "affected_asset_count": 1,
            "data_loss_risk": "none",
            "ongoing": True,
        },
        "decision_summary": "Expected holiday volume drop; false alarm.",
    }


def skeptic_response():
    return {
        "assessment": "No contradiction found.",
        "verdict": "uncontradicted",
        "contradictions": [],
        "unsupported_claims": [],
        "missing_evidence": [],
        "residual_uncertainty": [],
    }


def incident_context():
    signal = volume_signal()
    return {
        "incident_id": "mon-2026-12-18-orbit_freight-express-shipment_volume",
        "services": ["logistics-pipeline"],
        "assets": ["marts.daily_delivery_summary"],
        "symptom": signal["attributes"]["message"],
        "severity": "medium",
        "window": {"start": "2026-12-18T00:00:00Z", "end": "2026-12-19T00:00:00Z"},
        "metadata": {"signal": signal},
    }


def run_scenario(tmp, **connector_kwargs):
    connectors = build_connectors(**connector_kwargs)
    client = FakeClient(
        [
            triage_response(),
            hypotheses_response(),
            plan_response(),
            evaluate_response(),
            diagnose_false_alarm_response(connector_kwargs.get("calendar_explains", True)),
            skeptic_response(),
        ]
    )
    settings = AgentSettings(
        model=MODEL,
        workspace_root=Path(tmp),
        platform_root=Path(tmp) / "platform",
        runtime_repo=Path(tmp) / "runtime",
        artifacts_dir=Path(tmp) / "platform" / "artifacts",
        token_budget=200000,
        diagnosis_reserve_tokens=1000,
        max_tokens=512,
        max_rounds=1,
        max_tool_calls=25,
    )
    agent = IncidentAgent(
        settings=settings,
        llm=client,
        connector_registry=connectors,
        trace_path=Path(tmp) / "trace.jsonl",
    )
    return agent.run(incident_context())


class MetricStandardEvidenceTests(unittest.TestCase):
    def test_metric_signal_detection_and_like_quantity_sql(self):
        record = {"metric_name": "delivery.shipment_volume", "signal": volume_signal()}
        self.assertTrue(is_metric_signal(record))
        self.assertFalse(
            is_metric_signal({"name": "pipeline.job_failure", "labels": {"run_id": "r1"}})
        )
        targets = extract_metric_targets([record])
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0]["date"], "2026-12-18")
        self.assertEqual(targets[0]["dimensions"]["carrier"], "ORBIT_FREIGHT")
        sql = build_volume_counts_sql(["2026-12-18", "2026-12-11"]).lower()
        for fragment in ("raw.shipments", "staging.stg_shipments", "marts.daily_delivery_summary"):
            self.assertIn(fragment, sql)
        self.assertNotIn("scan_events", sql)
        self.assertIn("shipment_count", sql)
        match = explanation_matches(
            {
                "id": "ev:git_diff:head",
                "source": "git_diff",
                "content": {
                    "trust": "untrusted",
                    "data": {
                        "diff": '+ holiday_volume_factors:\n+    "2026-12-18": 0.10'
                    },
                },
            },
            targets,
        )
        self.assertIsNotNone(match)
        self.assertEqual(match["dates"], ["2026-12-18"])
        unexplained = explanation_matches(
            {
                "id": "ev:git_diff:other",
                "source": "git_diff",
                "content": {"trust": "untrusted", "data": {"diff": "+ retry_backoff_seconds: 5"}},
            },
            targets,
        )
        self.assertIsNone(unexplained)


class FalseAlarmGuardTests(unittest.TestCase):
    def test_explained_reconciled_drop_is_false_alarm_with_lowest_tier(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_scenario(tmp, layer_rows=volume_rows(1, 1, 1), calendar_explains=True)
            self.assertEqual(result.diagnosis.verdict, Verdict.false_alarm)
            self.assertEqual(result.diagnosis.severity_tier, "SEV4")
            self.assertEqual(result.diagnosis.severity.value, "info")
            self.assertEqual(result.diagnosis.impact.severity_tier, "SEV4")
            self.assertTrue(
                result.diagnosis.metadata.false_alarm_assessment["allowed"]
            )
            self.assertTrue(
                result.diagnosis.metadata.false_alarm_assessment[
                    "reconciles_across_layers"
                ]
            )
            self.assertEqual(
                result.diagnosis.metadata.false_alarm_assessment[
                    "explanation_evidence_ids"
                ],
                [CONFIG_CALENDAR_ID],
            )
            assessment = result.diagnosis.metadata.false_alarm_assessment
            self.assertTrue(assessment["runs_healthy"])
            self.assertTrue(assessment["checks_healthy"])
            self.assertEqual(assessment["quality_checks_evidence_id"], QUALITY_ID)
            self.assertGreaterEqual(
                len(assessment["targets"][0]["earlier_same_weekdays"]), 3
            )

    def test_unexplained_real_drop_is_not_called_false_alarm(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_scenario(tmp, layer_rows=volume_rows(1, 1, 1), calendar_explains=False)
            self.assertEqual(result.diagnosis.verdict, Verdict.inconclusive)
            self.assertNotEqual(result.diagnosis.verdict, Verdict.false_alarm)
            assessment = result.diagnosis.metadata.false_alarm_assessment
            self.assertFalse(assessment["allowed"])
            self.assertTrue(assessment["reconciles_across_layers"])
            self.assertEqual(assessment["explanation_evidence_ids"], [])
            self.assertTrue(
                any(
                    "explains expected volume change" in reason
                    for reason in assessment["reasons"]
                )
            )
            self.assertTrue(result.diagnosis.missing_evidence)

    def test_layer_mismatch_blocks_false_alarm(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_scenario(tmp, layer_rows=volume_rows(218, 218, 1), calendar_explains=True)
            self.assertEqual(result.diagnosis.verdict, Verdict.inconclusive)
            assessment = result.diagnosis.metadata.false_alarm_assessment
            self.assertFalse(assessment["allowed"])
            self.assertFalse(assessment["reconciles_across_layers"])
            self.assertTrue(assessment["layer_mismatches"])

    def test_unhealthy_run_or_check_blocks_false_alarm(self):
        with tempfile.TemporaryDirectory() as tmp:
            failed_run = run_scenario(
                tmp,
                layer_rows=volume_rows(1, 1, 1),
                calendar_explains=True,
                latest_ingestion_status="failed",
            )
            self.assertEqual(failed_run.diagnosis.verdict, Verdict.confirmed)
            self.assertNotEqual(failed_run.diagnosis.verdict, Verdict.false_alarm)
            self.assertEqual(
                failed_run.diagnosis.metadata.incident_status.value, "real_incident"
            )
            self.assertEqual(
                failed_run.diagnosis.metadata.root_cause_certainty.value, "unknown"
            )
            self.assertFalse(
                failed_run.diagnosis.metadata.false_alarm_assessment["runs_healthy"]
            )
        with tempfile.TemporaryDirectory() as tmp:
            failed_check = run_scenario(
                tmp,
                layer_rows=volume_rows(1, 1, 1),
                calendar_explains=True,
                quality_passed=False,
            )
            self.assertEqual(failed_check.diagnosis.verdict, Verdict.inconclusive)
            self.assertNotEqual(failed_check.diagnosis.verdict, Verdict.false_alarm)
            self.assertEqual(
                failed_check.diagnosis.metadata.incident_status.value, "unsure"
            )
            self.assertFalse(
                failed_check.diagnosis.metadata.false_alarm_assessment["checks_healthy"]
            )


if __name__ == "__main__":
    unittest.main()
