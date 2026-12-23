import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.accuracy import parse_setting_from_diff, verify_root_cause_numbers
from agent.schemas import RootCause


FAILED_EVIDENCE = {
    "id": "ev:failed",
    "masked_content": {
        "records": [
            {
                "metric_name": "summary_populated",
                "metric_value": 252,
                "threshold": 50000,
                "passed": False,
            }
        ]
    },
}
CONFIG_EVIDENCE = {
    "id": "ev:config",
    "masked_content": {
        "path": "config/pipeline.yaml",
        "format": "yaml",
        "data": {"quality": {"min_summary_rows": 50000, "min_summary_dates": 21}},
    },
}
RANGE_EVIDENCE = {
    "id": "ev:range",
    "masked_content": {
        "records": [
            {
                "source_start_date": "2026-11-23",
                "source_end_date": "2026-12-20",
                "source_rows": 2191,
            }
        ]
    },
}
DIFF_EVIDENCE = {
    "id": "ev:diff",
    "masked_content": {
        "commit": "abc123",
        "diff": "--- a/config/pipeline.yaml\n+++ b/config/pipeline.yaml\n@@\n-  min_summary_rows: 100\n+  min_summary_rows: 50000\n",
        "paths": ["config/pipeline.yaml"],
    },
}


class AccuracyTests(unittest.TestCase):
    def setUp(self):
        self.evidence = {
            "ev:failed": FAILED_EVIDENCE,
            "ev:config": CONFIG_EVIDENCE,
            "ev:range": RANGE_EVIDENCE,
            "ev:diff": DIFF_EVIDENCE,
        }
        self.failed_checks = [
            {
                "metric_name": "summary_populated",
                "metric_value": 252,
                "threshold": 50000,
            }
        ]
        self.settings = [
            {
                "setting_path": "quality.min_summary_rows",
                "value": 50000,
                "config_path": "config/pipeline.yaml",
            }
        ]

    def test_parse_setting_from_diff_finds_introduction_and_previous_value(self):
        parsed = parse_setting_from_diff(
            DIFF_EVIDENCE["masked_content"]["diff"],
            "quality.min_summary_rows",
            50000,
        )
        self.assertTrue(parsed["introduced"])
        self.assertEqual(parsed["previous_value"], "100")
        self.assertEqual(parsed["current_value"], "50000")

    def test_parse_setting_from_diff_returns_false_when_not_introduced(self):
        parsed = parse_setting_from_diff(
            "--- a/config/pipeline.yaml\n+++ b/config/pipeline.yaml\n@@\n-  other: 1\n+  other: 2\n",
            "quality.min_summary_rows",
            50000,
        )
        self.assertFalse(parsed["introduced"])

    def test_verify_root_cause_numbers_accepts_matching_cited_values(self):
        root_cause = RootCause(
            summary=(
                "summary_populated recorded 252 against threshold 50000 for a 2191-row "
                "source range 2026-11-23..2026-12-20; min_summary_rows=50000 previously 100."
            ),
            component="config/pipeline.yaml",
            mechanism="min_summary_rows=50000 exceeds source volume",
            trigger="threshold 50000",
            evidence_ids=["ev:failed", "ev:config", "ev:range", "ev:diff"],
        )
        self.assertTrue(
            verify_root_cause_numbers(
                root_cause,
                self.evidence,
                root_cause.evidence_ids,
                failed_checks=self.failed_checks,
                settings=self.settings,
            )
        )

    def test_verify_root_cause_numbers_rejects_uncited_or_wrong_number(self):
        root_cause = RootCause(
            summary="summary_populated recorded 252 against threshold 5000.",
            component="config/pipeline.yaml",
            mechanism="min_summary_rows=5000",
            trigger="unknown",
            evidence_ids=["ev:failed", "ev:config"],
        )
        with self.assertRaises(ValueError):
            verify_root_cause_numbers(
                root_cause,
                self.evidence,
                root_cause.evidence_ids,
                failed_checks=self.failed_checks,
                settings=self.settings,
            )

    def test_verify_root_cause_numbers_rejects_wrong_quantity(self):
        root_cause = RootCause(
            summary="summary_populated recorded 252 against threshold 252.",
            component="config/pipeline.yaml",
            mechanism="threshold mismatch",
            trigger="unknown",
            evidence_ids=["ev:failed", "ev:config"],
        )
        with self.assertRaises(ValueError):
            verify_root_cause_numbers(
                root_cause,
                self.evidence,
                root_cause.evidence_ids,
                failed_checks=self.failed_checks,
                settings=self.settings,
            )

    def test_verify_root_cause_numbers_rejects_number_not_in_cited_evidence(self):
        root_cause = RootCause(
            summary="summary_populated recorded 252 against threshold 50000 with 999 rows.",
            component="config/pipeline.yaml",
            mechanism="threshold mismatch",
            trigger="unknown",
            evidence_ids=["ev:failed", "ev:config"],
        )
        with self.assertRaises(ValueError):
            verify_root_cause_numbers(
                root_cause,
                self.evidence,
                root_cause.evidence_ids,
                failed_checks=self.failed_checks,
                settings=self.settings,
            )


if __name__ == "__main__":
    unittest.main()
