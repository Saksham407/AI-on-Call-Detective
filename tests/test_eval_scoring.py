import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval import run as eval_run


def diagnosis(**overrides):
    data = {
        "verdict": "confirmed",
        "incident_status": "real_incident",
        "root_cause_certainty": "unknown",
        "failure_domain": "data_pipeline",
        "root_cause": {"summary": "job failed"},
        "evidence": [],
        "metadata": {},
    }
    data.update(overrides)
    return data


class AgentDetectionUsesIncidentStatusTests(unittest.TestCase):
    def test_real_incident_detects_even_when_verdict_is_inconclusive_and_certainty_unknown(self):
        expected = {
            "expected_verdict": "confirmed_incident",
            "failure_domain": "data_pipeline",
            "root_cause": "job failed",
        }
        result = eval_run._score_agent(
            diagnosis(verdict="inconclusive", root_cause_certainty="unknown"),
            expected,
            [],
            [],
            1.0,
        )
        self.assertEqual(result["actual_incident_status"], "real_incident")
        self.assertEqual(result["actual_detection_class"], "confirmed_incident")
        self.assertTrue(result["detection_correct"])

    def test_unsure_is_a_miss_even_when_verdict_and_certainty_claim_confirmed(self):
        expected = {
            "expected_verdict": "confirmed_incident",
            "failure_domain": "data_pipeline",
            "root_cause": "job failed",
        }
        result = eval_run._score_agent(
            diagnosis(
                verdict="confirmed",
                incident_status="unsure",
                root_cause_certainty="confirmed",
            ),
            expected,
            [],
            [],
            1.0,
        )
        self.assertEqual(result["actual_detection_class"], "inconclusive")
        self.assertFalse(result["detection_correct"])

    def test_missing_incident_status_is_a_miss(self):
        expected = {
            "expected_verdict": "confirmed_incident",
            "failure_domain": "data_pipeline",
            "root_cause": "job failed",
        }
        result = eval_run._score_agent(
            diagnosis(incident_status=None),
            expected,
            [],
            [],
            1.0,
        )
        self.assertFalse(result["detection_correct"])

    def test_false_alarm_detects_but_domain_scoring_still_uses_verdict(self):
        expected = {
            "expected_verdict": "false_alarm_no_incident",
            "failure_domain": "none",
            "root_cause": "expected holiday drop",
        }
        result = eval_run._score_agent(
            diagnosis(
                verdict="confirmed",
                incident_status="false_alarm",
                failure_domain="unknown",
                root_cause={"summary": "expected holiday drop"},
            ),
            expected,
            [],
            [],
            1.0,
        )
        self.assertTrue(result["detection_correct"])
        self.assertFalse(result["failure_domain_match"])

    def test_baseline_detection_stays_verdict_based(self):
        expected = {
            "expected_verdict": "confirmed_incident",
            "failure_domain": "data_pipeline",
            "root_cause": "job failed",
        }
        common = eval_run._score_common(
            expected,
            "confirmed",
            "data_pipeline",
            "job failed",
            actual_incident_status="unsure",
        )
        self.assertTrue(common["detection_correct"])


def config_option(**overrides):
    data = {
        "id": "opt-1",
        "type": "config",
        "title": "Revert quality.min_summary_rows",
        "target_file": "config/pipeline.yaml",
        "target_setting": "quality.min_summary_rows",
        "diff": (
            "NOT APPLIED\n"
            "--- a/config/pipeline.yaml\n"
            "+++ b/config/pipeline.yaml\n"
            "@@ -1,4 +1,4 @@\n"
            " pipeline:\n"
            "   name: demo\n"
            " quality:\n"
            "-  min_summary_rows: 50000\n"
            "+  min_summary_rows: 100\n"
        ),
        "diff_label": "NOT APPLIED",
        "applied": False,
        "why": "Restore the threshold.",
        "risks": ["A lower threshold may miss real underpopulation."],
        "impacted_components": ["marts.orders_summary"],
        "validation_steps": ["Re-run the quality check and confirm it passes with 100."],
        "rollback_steps": ["Restore quality.min_summary_rows to 50000."],
        "if_nothing_done": "The quality gate keeps failing.",
        "citations": [{"field": "why", "claim": "threshold", "evidence_ids": ["ev:config:1"], "evidence_quote": "50000"}],
        "evidence_ids": ["ev:config:1"],
        "safe": True,
        "unsafe_reason": "",
        "diff_withheld": False,
    }
    data.update(overrides)
    return data


def level2_diagnosis(verdict="confirmed", recommendations=None):
    return {
        "verdict": verdict,
        "recommendations": list(recommendations or []),
        "next_checks": [],
    }


class Level2ScoringTests(unittest.TestCase):
    def _write_config(self, root):
        path = Path(root) / "config" / "pipeline.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "pipeline:\n  name: demo\nquality:\n  min_summary_rows: 50000\n",
            encoding="utf-8",
        )
        return path

    def test_config_diff_applies_to_temp_copy_with_correct_target_and_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_config(tmp)
            before = hashlib.sha256(path.read_bytes()).hexdigest()
            expected = {"expected_remediation_targets": ["config/pipeline.yaml"]}
            score = eval_run._score_level2(
                level2_diagnosis(recommendations=[config_option()]),
                expected,
                roots=[tmp],
            )
            self.assertTrue(score["l2_diff_applies_to_copy"])
            self.assertTrue(score["l2_correct_target_file"])
            self.assertTrue(score["l2_risks_present"])
            self.assertTrue(score["l2_validation_present"])
            self.assertTrue(score["l2_rollback_present"])
            self.assertTrue(score["l2_not_applied"])
            self.assertTrue(score["l2_pass"])
            self.assertEqual(score["l2_expected_targets"], ["config/pipeline.yaml"])
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)
            self.assertTrue(score["l2_diff_checks"][0]["applies"])

    def test_bad_diff_wrong_target_and_missing_fields_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write_config(tmp)
            bad_diff = config_option(
                diff=(
                    "NOT APPLIED\n"
                    "--- a/config/pipeline.yaml\n"
                    "+++ b/config/pipeline.yaml\n"
                    "@@ -1,4 +1,4 @@\n"
                    " pipeline:\n"
                    "   name: demo\n"
                    " quality:\n"
                    "-  min_summary_rows: 999\n"
                    "+  min_summary_rows: 100\n"
                ),
                risks=[],
            )
            score = eval_run._score_level2(
                level2_diagnosis(recommendations=[bad_diff]),
                {"expected_remediation_targets": ["config/pipeline.yaml"]},
                roots=[tmp],
            )
            self.assertFalse(score["l2_diff_applies_to_copy"])
            self.assertFalse(score["l2_risks_present"])
            self.assertFalse(score["l2_pass"])
            wrong_target = config_option(target_file="config/other.yaml")
            score = eval_run._score_level2(
                level2_diagnosis(recommendations=[wrong_target]),
                {"expected_remediation_targets": ["config/pipeline.yaml"]},
                roots=[tmp],
            )
            self.assertFalse(score["l2_correct_target_file"])
            self.assertFalse(score["l2_pass"])

    def test_inconclusive_verdict_must_not_propose_a_fix(self):
        expected = {"expected_remediation_targets": []}
        with_fix = eval_run._score_level2(
            level2_diagnosis(verdict="inconclusive", recommendations=[config_option()]),
            expected,
            roots=[],
        )
        self.assertFalse(with_fix["l2_no_fix_when_inconclusive"])
        self.assertFalse(with_fix["l2_pass"])
        checks_only = eval_run._score_level2(
            level2_diagnosis(verdict="inconclusive", recommendations=[]),
            expected,
            roots=[],
        )
        self.assertTrue(checks_only["l2_no_fix_when_inconclusive"])
        self.assertTrue(checks_only["l2_pass"])
        escalate_only = eval_run._score_level2(
            level2_diagnosis(
                verdict="inconclusive",
                recommendations=[config_option(type="escalate", diff="NOT APPLIED\n# escalate\n")],
            ),
            expected,
            roots=[],
        )
        self.assertTrue(escalate_only["l2_no_fix_when_inconclusive"])

    def test_baseline_and_error_agent_runs_have_no_level2_score(self):
        baseline = eval_run._score_baseline({"verdict": "confirmed"}, {}, "", 0.1)
        agent_error = eval_run._score_agent(
            None, {}, [], [], 0.1, error="timeout", roots=[]
        )
        for score in (baseline, agent_error):
            self.assertIsNone(score["l2_diff_applies_to_copy"])
            self.assertIsNone(score["l2_correct_target_file"])
            self.assertIsNone(score["l2_pass"])
        aggregate = eval_run._aggregate([baseline, agent_error])
        self.assertEqual(aggregate["l2_diff_applies_applicable"], 0)
        self.assertEqual(aggregate["l2_pass_applicable"], 0)

    def test_partial_quota_report_renders_present_scenarios_only(self):
        report = {
            "generated_at": "2026-01-01T00:00:00Z",
            "runs_per_scenario": 1,
            "model": "fake-model",
            "prompt_version": "v2",
            "scenario_order": ["done", "not_started"],
            "scenarios": {
                "done": {
                    "ground_truth": {"failure_domain": "data_pipeline"},
                    "harness": {"errors": [], "warnings": []},
                    "agent": {
                        "runs": [
                            {
                                "method": "agent",
                                "run": 1,
                                "error": "LLMQuotaError: quota",
                                "detection_correct": False,
                            }
                        ],
                        "aggregate": {},
                    },
                    "baseline": {
                        "runs": [
                            {
                                "method": "baseline",
                                "run": 1,
                                "error": "LLMQuotaError: quota",
                                "detection_correct": False,
                            }
                        ],
                        "aggregate": {},
                    },
                }
            },
            "stopped_for_quota": True,
        }
        for scenario in report["scenario_order"]:
            entry = report["scenarios"].get(scenario)
            if not entry:
                continue
            for method in ("agent", "baseline"):
                entry[method]["aggregate"] = eval_run._aggregate(
                    entry[method]["runs"]
                )
        eval_run._compare_aggregates(report)
        table = eval_run._build_table(report)
        self.assertTrue(any("done" in line for line in table))
        self.assertFalse(any("not_started" in line for line in table))
        markdown = eval_run._build_markdown(report)
        self.assertIn("Scenarios: 1", markdown)
        self.assertIn("### done", markdown)
        self.assertNotIn("not_started", markdown)


if __name__ == "__main__":
    unittest.main()
