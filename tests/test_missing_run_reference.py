import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
for entry in (ROOT, TESTS):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from agent.schemas import IncidentStatus, RemediationType, Verdict
from agent.state_machine import IncidentAgent
from test_resilience import (
    FakeClient,
    DynamicConnector,
    evaluate_separated,
    evidence,
    hypotheses,
    make_settings,
    plan,
    skeptic,
    triage,
)

MISSING_RUN_ID = "missing-run-404"
RUN_EVIDENCE_ID = "ev:run_history:failed"
LOG_EVIDENCE_ID = "ev:logs:error"


def incident_context():
    return {
        "incident_id": "INC-MISSING-RUN-1",
        "services": ["orders"],
        "assets": ["ops.pipeline_runs"],
        "symptom": "orders freshness alert references a run that cannot be found",
        "window": {
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-01-01T00:10:00Z",
        },
        "metadata": {
            "run_id": MISSING_RUN_ID,
            "signal": {
                "id": "sig-missing-run",
                "name": "orders.freshness_minutes",
                "timestamp": "2026-01-01T00:00:05Z",
                "labels": {"run_id": MISSING_RUN_ID},
                "attributes": {
                    "severity": "critical",
                    "message": f"freshness alert for run {MISSING_RUN_ID}",
                },
            },
        },
    }


def connectors():
    def run_history(args):
        return evidence(
            "run_history",
            RUN_EVIDENCE_ID,
            {
                "available": True,
                "records": [
                    {
                        "run_id": "some-other-run",
                        "pipeline_name": "orders_load",
                        "status": "succeeded",
                        "started_at": "2025-12-31T23:50:00Z",
                        "finished_at": "2025-12-31T23:51:00Z",
                    }
                ],
            },
            args,
        )

    def logs(args):
        return evidence(
            "logs",
            LOG_EVIDENCE_ID,
            {"available": True, "records": []},
            args,
        )

    def sql_select(args):
        return evidence(
            "sql_select",
            "ev:sql:failed-checks",
            {"available": True, "records": []},
            args,
        )

    return {
        "run_history": DynamicConnector("run_history", run_history),
        "logs": DynamicConnector("logs", logs),
        "sql_select": DynamicConnector("sql_select", sql_select),
    }


def diagnose_no_incident():
    return {
        "verdict": "no_incident",
        "failure_domain": "unknown",
        "severity": "info",
        "root_cause": {
            "summary": "No incident happened; no failure was found.",
            "component": "unknown",
            "mechanism": "no failure found",
            "trigger": "none",
            "onset_at": "2026-01-01T00:00:05Z",
            "evidence_ids": [RUN_EVIDENCE_ID],
            "evidence_quote": "succeeded",
        },
        "causal_chain": [],
        "timeline": [],
        "affected_assets": [],
        "confidence": {"level": "medium", "score": 0.65, "reasons": ["no failure found"]},
        "rejected_hypotheses": [],
        "missing_evidence": [],
        "decision_summary": "No incident.",
    }


class MissingSignalRunReferenceTests(unittest.TestCase):
    def test_missing_signal_run_is_inconclusive_with_missing_records_and_escalate_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    evaluate_separated(),
                    diagnose_no_incident(),
                    skeptic(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            diagnosis = result.diagnosis
            self.assertEqual(diagnosis.verdict, Verdict.inconclusive)
            self.assertEqual(diagnosis.incident_status, IncidentStatus.unsure)
            self.assertEqual(diagnosis.root_cause_certainty.value, "unknown")
            self.assertEqual(diagnosis.failure_domain.value, "unknown")
            self.assertEqual(diagnosis.confidence.level.value, "low")
            self.assertLessEqual(diagnosis.confidence.score, 0.30)
            self.assertNotIn("no incident", diagnosis.root_cause.summary.lower())

            missing_text = " ".join(
                f"{item.description} {item.how_to_get}"
                for item in diagnosis.missing_evidence
            ).lower()
            self.assertIn(MISSING_RUN_ID.lower(), missing_text)
            self.assertIn("run history", missing_text)
            self.assertIn("checks", missing_text)
            self.assertIn("logs", missing_text)
            self.assertTrue(all(item.how_to_get for item in diagnosis.missing_evidence))
            self.assertTrue(
                any("select" in item.how_to_get.lower() for item in diagnosis.missing_evidence)
            )
            references = diagnosis.metadata.missing_run_references
            self.assertEqual(len(references), 1)
            self.assertEqual(references[0]["run_id"], MISSING_RUN_ID)
            self.assertEqual(
                set(references[0]["missing_record_types"]),
                {"run_history", "checks", "logs"},
            )

            self.assertEqual(len(diagnosis.recommendations), 1)
            option = diagnosis.recommendations[0]
            self.assertEqual(option.type, RemediationType.escalate)
            self.assertTrue(option.diff.startswith("NOT APPLIED"))
            self.assertFalse(option.applied)
            self.assertTrue(diagnosis.next_checks)
            self.assertTrue(all(check.how_to_get for check in diagnosis.next_checks))
            self.assertTrue(
                any(
                    "missing-run-404" in check.how_to_get.lower()
                    or "missing-run-404" in check.description.lower()
                    for check in diagnosis.next_checks
                )
            )

    def test_run_found_in_run_history_is_not_gated(self):
        with tempfile.TemporaryDirectory() as tmp:
            def run_history(args):
                return evidence(
                    "run_history",
                    RUN_EVIDENCE_ID,
                    {
                        "available": True,
                        "records": [
                            {
                                "run_id": MISSING_RUN_ID,
                                "pipeline_name": "orders_load",
                                "status": "failed",
                                "started_at": "2026-01-01T00:00:01Z",
                                "finished_at": "2026-01-01T00:00:05Z",
                                "error_message": "orders freshness failed",
                            }
                        ],
                    },
                    args,
                )

            registry = connectors()
            registry["run_history"] = DynamicConnector("run_history", run_history)
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan(),
                    evaluate_separated(),
                    diagnose_no_incident(),
                    skeptic(),
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=registry,
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context())
            self.assertEqual(result.diagnosis.metadata.missing_run_references, [])


if __name__ == "__main__":
    unittest.main()
