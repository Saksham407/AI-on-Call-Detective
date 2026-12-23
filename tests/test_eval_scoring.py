import sys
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


if __name__ == "__main__":
    unittest.main()
