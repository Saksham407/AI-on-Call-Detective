import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
for entry in (ROOT, TESTS):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from agent.approval import build_approval_package, compute_package_hash, render_approval_report
from agent.platform_profile import PlatformProfile
from agent.recommend import build_recommendations
from agent.schemas import FailureDomain, Verdict
from agent.state_machine import IncidentAgent
from test_approval import make_diagnosis_dict
from test_recommend import (
    RecommendTests,
    evidence,
    make_diagnosis,
    file_sha,
)
from test_resilience import (
    FakeClient,
    connectors,
    diagnose_confirmed,
    evaluate_separated,
    hypotheses,
    incident_context,
    make_settings,
    plan,
    skeptic,
    triage,
)
from service.signals import parse_signal_payload

SIGNAL = {
    "id": "sig:fixes:abc123",
    "name": "orders.freshness_minutes",
    "service": "orders-pipeline",
    "asset": "marts.orders_summary",
    "timestamp": "2026-12-23T11:06:16Z",
    "value": 95.0,
    "labels": {"run_id": "run-123"},
    "attributes": {"severity": "warning", "message": "orders summary is stale"},
}


class ConfidenceVerdictConsistencyTests(unittest.TestCase):
    def test_requested_inconclusive_does_not_lower_after_failed_run_repair(self):
        output = diagnose_confirmed()
        output["affected_assets"][0]["evidence_quote"] = "quote that is not in the evidence"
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
                connector_registry=connectors(with_error=True),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            diagnosis = result.diagnosis
            self.assertEqual(diagnosis.verdict, Verdict.confirmed)
            self.assertGreater(diagnosis.confidence.score, 0.30)
            self.assertNotIn(
                "Inconclusive rule triggered",
                " ".join(diagnosis.confidence.reasons),
            )
            self.assertNotIn("requested_inconclusive", " ".join(diagnosis.confidence.reasons))
            self.assertTrue(diagnosis.affected_assets)
            self.assertEqual(diagnosis.affected_assets[0].asset, "ops.pipeline_runs")
            confidence_event = next(
                event for event in result.trace_events if event.step == "CONFIDENCE"
            )
            self.assertNotIn(
                "requested_inconclusive",
                confidence_event.attributes.get("force_reasons", []),
            )

    def test_verdict_and_confidence_never_contradict_inconclusive_flag(self):
        output = diagnose_confirmed()
        output["affected_assets"][0]["evidence_quote"] = "quote that is not in the evidence"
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
                connector_registry=connectors(with_error=True),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            diagnosis = result.diagnosis
            if diagnosis.verdict != Verdict.inconclusive:
                self.assertNotIn(
                    "Inconclusive rule triggered",
                    " ".join(diagnosis.confidence.reasons),
                )


class ValidationPostChangeTests(unittest.TestCase):
    def test_validation_steps_test_the_new_value_never_the_old_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _config_path, items, lineage_payload = RecommendTests()._config_fixture(root)
            diagnosis, store = make_diagnosis(evidence_items=items)
            profile = PlatformProfile(
                {
                    "pipeline": {"job_name": "orders-job", "service": "orders-pipeline"},
                    "remediation": {
                        "changed_item_lineage_nodes": {
                            "config/pipeline.yaml": ["raw.orders"]
                        }
                    },
                }
            )
            options, _checks, _info = build_recommendations(
                diagnosis,
                evidence_store=store,
                profile=profile,
                lineage_walk=None,
                setting_history=[
                    {
                        "status": "found",
                        "config_path": "config/pipeline.yaml",
                        "setting": "quality.min_summary_rows",
                        "current_value": "50000",
                        "previous_value": "100",
                        "introduced_by": "abc123",
                        "evidence_ids": ["ev:git_diff:1", "ev:config:1"],
                    }
                ],
                roots=[root],
            )
            config_option = options[0]
            joined = " | ".join(config_option.validation_steps)
            self.assertIn("new threshold 100", joined)
            self.assertIn("becomes 100", joined)
            self.assertNotIn("50000", joined)
            self.assertNotIn("threshold 50000", joined)


class DownstreamImpactTests(unittest.TestCase):
    def test_impacted_components_are_only_downstream_of_changed_item(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _config_path, items, lineage_payload = RecommendTests()._config_fixture(root)
            diagnosis, store = make_diagnosis(evidence_items=items)
            profile = PlatformProfile(
                {
                    "pipeline": {"job_name": "orders-job", "service": "orders-pipeline"},
                    "remediation": {
                        "changed_item_lineage_nodes": {
                            "config/pipeline.yaml": ["raw.orders"]
                        }
                    },
                }
            )
            options, _checks, _info = build_recommendations(
                diagnosis,
                evidence_store=store,
                profile=profile,
                lineage_walk=None,
                setting_history=[
                    {
                        "status": "found",
                        "config_path": "config/pipeline.yaml",
                        "setting": "quality.min_summary_rows",
                        "current_value": "50000",
                        "previous_value": "100",
                        "introduced_by": "abc123",
                        "evidence_ids": ["ev:git_diff:1", "ev:config:1"],
                    }
                ],
                roots=[root],
            )
            components = options[0].impacted_components
            self.assertEqual(
                components,
                ["staging.stg_orders", "marts.orders_summary"],
            )
            self.assertNotIn("raw.orders", components)
            self.assertNotIn("source-api:/orders", components)
            self.assertNotIn("config/pipeline.yaml", components)


class WaitAndEscalateTests(unittest.TestCase):
    def _profile(self):
        return PlatformProfile(
            {
                "pipeline": {"job_name": "orders-job", "service": "orders-pipeline"},
                "remediation": {
                    "changed_item_lineage_nodes": {
                        "config/pipeline.yaml": ["raw.orders"]
                    }
                },
            }
        )

    def test_wait_is_offered_only_with_self_clearing_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _config_path, items, lineage_payload = RecommendTests()._config_fixture(root)
            transient_logs = evidence(
                "ev:logs:transient",
                "logs",
                {
                    "records": [
                        {
                            "ts": "2026-01-01T00:00:04Z",
                            "level": "WARN",
                            "message": "temporary upstream outage; retrying automatically",
                        }
                    ]
                },
            )
            diagnosis, store = make_diagnosis(
                evidence_items=items + [transient_logs],
                root_evidence_ids=["ev:config:1", "ev:git_diff:1", "ev:logs:transient"],
            )
            options, _checks, _info = build_recommendations(
                diagnosis,
                evidence_store=store,
                profile=self._profile(),
                lineage_walk=None,
                setting_history=[
                    {
                        "status": "found",
                        "config_path": "config/pipeline.yaml",
                        "setting": "quality.min_summary_rows",
                        "current_value": "50000",
                        "previous_value": "100",
                        "introduced_by": "abc123",
                        "evidence_ids": ["ev:git_diff:1", "ev:config:1"],
                    }
                ],
                roots=[root],
            )
            types = [option.type.value for option in options]
            self.assertEqual(types, ["config", "wait"])
            wait_option = options[1]
            self.assertIn("ev:logs:transient", wait_option.evidence_ids)

    def test_no_safe_fix_offers_escalate_alone(self):
        transient_logs = evidence(
            "ev:logs:transient",
            "logs",
            {
                "records": [
                    {
                        "ts": "2026-01-01T00:00:04Z",
                        "level": "WARN",
                        "message": "temporary upstream outage; retrying automatically",
                    }
                ]
            },
        )
        diagnosis, store = make_diagnosis(
            domain=FailureDomain.api_rate_limit_dependency,
            verdict=Verdict.confirmed,
            root_component="resolver",
            evidence_items=[transient_logs],
            root_evidence_ids=["ev:logs:transient"],
        )
        options, _checks, _info = build_recommendations(
            diagnosis,
            evidence_store=store,
            profile=self._profile(),
            roots=[],
        )
        self.assertEqual(len(options), 1)
        self.assertEqual(options[0].type.value, "escalate")
        self.assertTrue(options[0].diff.startswith("NOT APPLIED"))
        self.assertNotIn("wait", [option.type.value for option in options])


class TimelineTests(unittest.TestCase):
    def test_timeline_includes_change_failure_and_detection(self):
        incident = parse_signal_payload(SIGNAL)
        diagnosis = make_diagnosis_dict(version=1)
        diagnosis["timeline"] = [
            {
                "timestamp": "2026-12-23T11:00:00Z",
                "phase": "onset",
                "description": "quality threshold changed in config",
                "evidence_ids": ["ev:git_diff:1"],
            }
        ]
        diagnosis["evidence"].append(
            {
                "id": "ev:sql_select:failed",
                "source": "sql_select",
                "arguments": {"sql": "SELECT * FROM ops.data_quality_metrics"},
                "timestamp": "2026-12-23T11:05:00Z",
                "sha256": "3" * 64,
                "injection_flags": [],
                "masked_content": {
                    "records": [
                        {
                            "metric_name": "summary_populated",
                            "metric_value": 252.0,
                            "threshold": 50000,
                            "passed": False,
                            "recorded_at": "2026-12-23T11:05:00Z",
                        }
                    ]
                },
            }
        )
        package = build_approval_package(
            job_id="job-timeline",
            incident=incident,
            diagnosis=diagnosis,
            evidence=diagnosis["evidence"],
            version=1,
        )
        phases = [entry["phase"] for entry in package["timeline"]]
        self.assertIn("change", phases)
        self.assertIn("failure", phases)
        self.assertIn("detection", phases)
        self.assertEqual(phases[:3], ["change", "failure", "detection"])
        failure = next(entry for entry in package["timeline"] if entry["phase"] == "failure")
        self.assertIn("summary_populated", failure["description"])
        self.assertIn("ev:sql_select:failed", failure["evidence_ids"])
        detection = next(entry for entry in package["timeline"] if entry["phase"] == "detection")
        self.assertEqual(detection["timestamp"], incident["metadata"]["signal_timestamp"])
        self.assertIn("orders.freshness_minutes", detection["description"])


class SummaryWordBoundaryTests(unittest.TestCase):
    def test_summary_truncation_stops_on_a_word_boundary(self):
        incident = parse_signal_payload(SIGNAL)
        diagnosis = make_diagnosis_dict(version=1)
        tokens = [f"word{index:03d}" for index in range(80)]
        reason = " ".join(tokens)
        diagnosis["confidence"]["reasons"] = [reason]
        package = build_approval_package(
            job_id="job-summary-words",
            incident=incident,
            diagnosis=diagnosis,
            evidence=diagnosis["evidence"],
            version=1,
        )
        report = render_approval_report(package)
        confidence_line = next(
            line for line in report.splitlines() if line.startswith("- **Confidence:**")
        )
        truncated = confidence_line.split(" - ", 1)[1]
        self.assertTrue(truncated.endswith("..."))
        words = truncated[:-3].split()
        self.assertTrue(words)
        self.assertTrue(all(word in tokens for word in words))
        self.assertEqual(package["summary"]["what_broke"], diagnosis["root_cause"]["summary"])


class RejectedCauseDedupTests(unittest.TestCase):
    def test_each_rejected_hypothesis_is_listed_once(self):
        incident = parse_signal_payload(SIGNAL)
        diagnosis = make_diagnosis_dict(version=1)
        rejected = diagnosis["rejected_hypotheses"][0]
        duplicate = copy.deepcopy(rejected)
        duplicate["statement"] = rejected["statement"] + " (duplicate wording)"
        other = {
            "hypothesis_id": "hyp-transform",
            "statement": "Transform logic dropped rows.",
            "failure_domain": "application_code",
            "component": "staging",
            "reason_rejected": "Counts reconcile.",
            "contradicting_evidence_ids": ["ev:config:1"],
        }
        diagnosis["rejected_hypotheses"] = [rejected, duplicate, other]
        package = build_approval_package(
            job_id="job-rejected-dedup",
            incident=incident,
            diagnosis=diagnosis,
            evidence=diagnosis["evidence"],
            hypotheses=[
                {
                    "id": "hyp-source",
                    "statement": rejected["statement"],
                    "status": "refuted",
                    "rationale": "Also rejected in evaluation.",
                }
            ],
            version=1,
        )
        ids = [item["hypothesis_id"] for item in package["rejected_causes"]]
        self.assertEqual(ids, ["hyp-source", "hyp-transform"])
        self.assertEqual(ids.count("hyp-source"), 1)


class TimelineDetectionOrderTests(unittest.TestCase):
    def test_one_detection_entry_is_placed_after_failure(self):
        incident = parse_signal_payload(SIGNAL)
        diagnosis = make_diagnosis_dict(version=1)
        diagnosis["timeline"] = [
            {
                "timestamp": "2026-12-23T11:00:00Z",
                "phase": "onset",
                "description": "quality threshold changed",
                "evidence_ids": ["ev:git_diff:1"],
            },
            {
                "timestamp": "2026-12-23T11:02:00Z",
                "phase": "detection",
                "description": "early detection entry",
                "evidence_ids": ["ev:config:1"],
            },
            {
                "timestamp": "2026-12-23T11:05:00Z",
                "phase": "failure",
                "description": "quality check failed",
                "evidence_ids": ["ev:config:1"],
            },
            {
                "timestamp": "2026-12-23T11:06:00Z",
                "phase": "detection",
                "description": "second detection entry",
                "evidence_ids": ["ev:config:1"],
            },
        ]
        package = build_approval_package(
            job_id="job-timeline-detection",
            incident=incident,
            diagnosis=diagnosis,
            evidence=diagnosis["evidence"],
            version=1,
        )
        timeline = package["timeline"]
        phases = [entry["phase"] for entry in timeline]
        self.assertEqual(phases, ["change", "failure", "detection"])
        detections = [entry for entry in timeline if entry["phase"] == "detection"]
        self.assertEqual(len(detections), 1)
        failure_index = phases.index("failure")
        detection_index = phases.index("detection")
        self.assertGreater(detection_index, failure_index)
        self.assertEqual(
            detections[0]["timestamp"], incident["metadata"]["signal_timestamp"]
        )


class QualitySettingImpactTests(unittest.TestCase):
    def test_quality_setting_reports_only_the_consuming_lineage_component(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _config_path, items, lineage_payload = RecommendTests()._config_fixture(root)
            lineage_payload["datasets"].extend(
                [
                    {
                        "name": "ops.data_quality_metrics",
                        "upstream": [
                            "raw.orders",
                            "staging.stg_orders",
                            "marts.orders_summary",
                        ],
                    },
                    {
                        "name": "ops.monitor_signals",
                        "upstream": ["marts.orders_summary"],
                    },
                ]
            )
            diagnosis, store = make_diagnosis(evidence_items=items)
            profile = PlatformProfile(
                {
                    "pipeline": {"job_name": "orders-job", "service": "orders-pipeline"},
                    "remediation": {
                        "changed_item_lineage_nodes": {
                            "config/pipeline.yaml": ["raw.orders"],
                            "config/pipeline.yaml:quality.*": [
                                "ops.data_quality_metrics"
                            ],
                        }
                    },
                }
            )
            options, _checks, _info = build_recommendations(
                diagnosis,
                evidence_store=store,
                profile=profile,
                lineage_walk=None,
                setting_history=[
                    {
                        "status": "found",
                        "config_path": "config/pipeline.yaml",
                        "setting": "quality.min_summary_rows",
                        "current_value": "50000",
                        "previous_value": "100",
                        "introduced_by": "abc123",
                        "evidence_ids": ["ev:git_diff:1", "ev:config:1"],
                    }
                ],
                roots=[root],
            )
            components = options[0].impacted_components
            self.assertEqual(components, ["ops.data_quality_metrics"])
            self.assertNotIn("raw.orders", components)
            self.assertNotIn("staging.stg_orders", components)
            self.assertNotIn("marts.orders_summary", components)
            self.assertNotIn("ops.monitor_signals", components)


class ShortReportTests(unittest.TestCase):
    def test_report_is_short_ids_only_and_raw_evidence_stays_in_package_json(self):
        incident = parse_signal_payload(SIGNAL)
        diagnosis = make_diagnosis_dict(version=1)
        sentinel = "RAW_EVIDENCE_SENTINEL_that_must_not_appear_in_markdown"
        diagnosis["evidence"][0]["masked_content"]["raw_blob"] = sentinel
        package = build_approval_package(
            job_id="job-report",
            incident=incident,
            diagnosis=diagnosis,
            evidence=diagnosis["evidence"],
            version=1,
        )
        report = render_approval_report(package)
        self.assertNotIn(sentinel, report)
        self.assertLess(len(report), 6000)
        self.assertIn("## One-screen summary", report)
        self.assertLess(report.index("## One-screen summary"), report.index("## Incident"))
        for section in (
            "## Incident",
            "## Timeline",
            "## Evidence",
            "## Rejected causes",
            "## Options",
            "## Risks",
            "## Trace link",
        ):
            self.assertIn(section, report)
        self.assertIn("package.json", report)
        self.assertIn("ev:config:1", report)
        self.assertIn("NOT APPLIED", report)
        self.assertNotIn("Citation", report)
        risk_text = "Lowering the threshold may hide real data-quality regressions."
        self.assertEqual(report.count(risk_text), 1)
        self.assertIn("applied=False", report)


if __name__ == "__main__":
    unittest.main()
