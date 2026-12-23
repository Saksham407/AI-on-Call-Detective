import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.confidence import ConfidenceFeatures, compute_confidence
from agent.config_roles import extract_role_candidates
from agent.schemas import DiagnoseOutput, IncidentContext, Verdict
from agent.verifier import (
    prune_unsupported_claims,
    verify_diagnosis_output,
)


LOGS_ID = "ev:logs:t1"
SQL_ID = "ev:sql_select:t1"
CONFIG_ID = "ev:config:t1"


def make_evidence(evidence_id, source, content):
    return {
        "id": evidence_id,
        "source": source,
        "arguments": {},
        "timestamp": "2026-01-01T00:00:00Z",
        "content": {"trust": "untrusted", "untrusted": True, "data": content},
        "masked_content": content,
        "sha256": "a" * 64,
    }


def make_output(root_quote="job failed", causal_quote="job failed", root_summary="orders job failed", evidence_ids=None):
    claim_evidence_ids = evidence_ids or [LOGS_ID]
    return DiagnoseOutput.model_validate(
        {
            "verdict": "probable",
            "failure_domain": "data",
            "severity": "medium",
            "root_cause": {
                "summary": root_summary,
                "component": "orders",
                "mechanism": "job failed",
                "trigger": "unknown",
                "onset_at": "2026-01-01T00:00:05Z",
                "evidence_ids": claim_evidence_ids,
                "evidence_quote": root_quote,
            },
            "causal_chain": [
                {
                    "step": 1,
                    "claim": "orders job failed",
                    "component": "orders",
                    "mechanism": "job failed",
                    "at": "2026-01-01T00:00:05Z",
                    "evidence_ids": claim_evidence_ids,
                    "evidence_quote": causal_quote,
                }
            ],
            "timeline": [
                {
                    "timestamp": "2026-01-01T00:00:05Z",
                    "phase": "detection",
                    "description": "orders job failed",
                    "evidence_ids": claim_evidence_ids,
                    "evidence_quote": causal_quote,
                }
            ],
            "affected_assets": [
                {
                    "asset": "marts.orders_summary",
                    "service": "orders",
                    "impact": "job failed",
                    "evidence_ids": claim_evidence_ids,
                    "evidence_quote": causal_quote,
                }
            ],
            "confidence": {"level": "high", "score": 0.99, "reasons": ["model claim"]},
            "rejected_hypotheses": [],
            "missing_evidence": [],
            "decision_summary": "Proposed diagnosis.",
        }
    )


def make_incident(signal_timestamp="2026-01-01T00:10:00Z"):
    return IncidentContext.model_validate(
        {
            "incident_id": "INC-VERIFY-001",
            "services": ["orders"],
            "assets": ["marts.orders_summary"],
            "symptom": "orders totals dropped",
            "window": {
                "start": "2026-01-01T00:00:00Z",
                "end": "2026-01-01T00:10:00Z",
            },
            "metadata": {"signal_timestamp": signal_timestamp},
        }
    )


class VerifierTests(unittest.TestCase):
    def setUp(self):
        self.store = {
            LOGS_ID: make_evidence(
                LOGS_ID,
                "logs",
                {"records": [{"service": "orders", "message": "job failed", "rows": 42}]},
            ),
            SQL_ID: make_evidence(
                SQL_ID,
                "sql_select",
                {"records": [{"metric_name": "summary_rows", "metric_value": 0}]},
            ),
        }

    def test_verifies_existing_ids_quotes_and_values(self):
        output = make_output()
        report = verify_diagnosis_output(output, self.store, make_incident())
        self.assertEqual(report.unknown_evidence_ids, [])
        self.assertEqual(report.unverified_claims, 0)
        self.assertGreaterEqual(report.verified_claims, 4)
        self.assertTrue(report.timing_ok)

    def test_rejects_unknown_evidence_ids(self):
        output = make_output(evidence_ids=["ev:missing:1"])
        report = verify_diagnosis_output(output, self.store, make_incident())
        self.assertIn("ev:missing:1", report.unknown_evidence_ids)
        self.assertTrue(report.root_unsupported)
        self.assertTrue(report.needs_retry)

    def test_rejects_quote_or_value_not_in_cited_evidence(self):
        output = make_output(root_quote="fabricated disk full quote")
        report = verify_diagnosis_output(output, self.store, make_incident())
        self.assertTrue(report.root_unsupported)
        self.assertTrue(report.needs_retry)
        bad_value = make_output(
            root_quote="",
            root_summary="summary_rows was 999 errors",
            causal_quote="summary_rows 999",
            evidence_ids=[SQL_ID],
        )
        numeric_report = verify_diagnosis_output(bad_value, self.store, make_incident())
        self.assertTrue(numeric_report.root_unsupported)
        good_value = make_output(
            root_quote="42",
            causal_quote="42",
            root_summary="orders rows were 42",
            evidence_ids=[LOGS_ID],
        )
        good_report = verify_diagnosis_output(good_value, self.store, make_incident())
        self.assertFalse(good_report.root_unsupported)

    def test_timing_requires_cause_before_symptom(self):
        output = make_output()
        late = verify_diagnosis_output(
            output, self.store, make_incident("2026-01-01T00:00:03Z")
        )
        self.assertFalse(late.timing_ok)
        self.assertIn("after symptom", late.timing_message)
        self.assertGreaterEqual(late.open_contradictions, 1)
        early = verify_diagnosis_output(
            output, self.store, make_incident("2026-01-01T00:00:10Z")
        )
        self.assertTrue(early.timing_ok)
        incident = make_incident()
        incident.metadata = {}
        output.timeline[0].timestamp = output.timeline[0].timestamp.replace(
            second=3
        )
        timeline_fail = verify_diagnosis_output(output, self.store, incident)
        self.assertFalse(timeline_fail.timing_ok)
        self.assertIn("after symptom", timeline_fail.timing_message)

    def test_timing_compares_commit_offsets_in_utc(self):
        output = make_output()
        offset = "2026-01-01T05:30:00+05:30"
        output = output.model_copy(
            update={
                "root_cause": output.root_cause.model_copy(
                    update={"onset_at": offset}
                ),
                "causal_chain": [
                    output.causal_chain[0].model_copy(update={"at": offset})
                ],
            }
        )
        incident = make_incident("2026-01-01T00:00:10Z")
        report = verify_diagnosis_output(output, self.store, incident)
        self.assertTrue(report.timing_ok)
        self.assertIn("precedes", report.timing_message)
        self.assertNotIn("after symptom", report.timing_message)

        late_offset = "2026-01-01T05:30:11+05:30"
        late = output.model_copy(
            update={
                "root_cause": output.root_cause.model_copy(
                    update={"onset_at": late_offset}
                ),
                "causal_chain": [
                    output.causal_chain[0].model_copy(update={"at": late_offset})
                ],
            }
        )
        late_report = verify_diagnosis_output(late, self.store, incident)
        self.assertFalse(late_report.timing_ok)
        self.assertIn("after symptom", late_report.timing_message)

    def test_accepts_quotes_from_evidence_arguments_and_metadata(self):
        run_id = "ing-20261223T035409Z-bcd5ae4e"
        self.store["ev:run:args"] = {
            **make_evidence("ev:run:args", "run_history", {"records": []}),
            "arguments": {"run_id": run_id},
            "metadata": {"run_key": run_id},
        }
        output = make_output(
            root_quote=run_id,
            causal_quote=run_id,
            root_summary=f"run {run_id} failed",
            evidence_ids=["ev:run:args"],
        )
        report = verify_diagnosis_output(output, self.store, make_incident())
        self.assertEqual(report.unknown_evidence_ids, [])
        self.assertFalse(report.root_unsupported)
        self.assertEqual(report.unverified_claims, 0)

    def test_prunes_unsupported_non_root_claims(self):
        output = make_output(causal_quote="never appears in logs")
        report = verify_diagnosis_output(output, self.store, make_incident())
        pruned = prune_unsupported_claims(output, report)
        self.assertEqual(pruned.causal_chain, [])
        self.assertEqual(pruned.timeline, [])
        self.assertEqual(pruned.affected_assets, [])
        self.assertIn("causal_step[0]", report.pruned)
        self.assertEqual(report.unverified_claims, 0)


class ConfidenceRulesTests(unittest.TestCase):
    def test_high_medium_low_and_inconclusive_rules(self):
        high = compute_confidence(
            ConfidenceFeatures(
                source_types=["logs", "sql_select", "config"],
                timing_fit=True,
                direct_confirming_query=True,
                rivals_refuted=2,
                total_rivals=2,
                open_contradictions=0,
                verified_claims=4,
                unverified_claims=0,
                source_evidence_ids=[LOGS_ID, SQL_ID, CONFIG_ID],
                direct_evidence_ids=[SQL_ID],
            )
        )
        self.assertEqual(high["level"], "high")
        self.assertGreaterEqual(high["score"], 0.80)
        self.assertFalse(high["inconclusive"])

        medium = compute_confidence(
            ConfidenceFeatures(
                source_types=["logs", "config"],
                timing_fit=True,
                direct_confirming_query=True,
                rivals_refuted=1,
                total_rivals=2,
                open_contradictions=0,
                verified_claims=2,
                unverified_claims=1,
            )
        )
        self.assertEqual(medium["level"], "medium")
        self.assertTrue(0.55 <= medium["score"] <= 0.79)
        self.assertFalse(medium["inconclusive"])

        low = compute_confidence(
            ConfidenceFeatures(
                source_types=["logs"],
                timing_fit=True,
                direct_confirming_query=True,
                rivals_refuted=2,
                total_rivals=2,
                open_contradictions=0,
                verified_claims=1,
                unverified_claims=0,
            )
        )
        self.assertEqual(low["level"], "low")
        self.assertTrue(0.20 <= low["score"] <= 0.54)
        self.assertFalse(low["inconclusive"])

        timing_fail = compute_confidence(
            ConfidenceFeatures(
                source_types=["logs", "sql_select"],
                timing_fit=False,
                direct_confirming_query=True,
                rivals_refuted=1,
                total_rivals=1,
                open_contradictions=0,
                verified_claims=2,
                unverified_claims=0,
                timing_note="cause after symptom",
            )
        )
        self.assertTrue(timing_fail["inconclusive"])
        self.assertEqual(timing_fail["level"], "low")
        self.assertLessEqual(timing_fail["score"], 0.30)
        self.assertTrue(timing_fail["missing_reasons"])
        self.assertTrue(
            all(item.get("how_to_get") for item in timing_fail["missing_reasons"])
        )

        contradictions = compute_confidence(
            ConfidenceFeatures(
                source_types=["logs", "sql_select", "config"],
                timing_fit=True,
                direct_confirming_query=True,
                rivals_refuted=2,
                total_rivals=2,
                open_contradictions=1,
                verified_claims=3,
                unverified_claims=0,
                contradiction_notes=["root contradiction"],
            )
        )
        self.assertTrue(contradictions["inconclusive"])
        self.assertTrue(contradictions["missing_reasons"])
        self.assertTrue(
            all(item.get("how_to_get") for item in contradictions["missing_reasons"])
        )


class RoleConfigTests(unittest.TestCase):
    def test_extracts_pipeline_role_over_unrelated_compose_roles(self):
        docs = [
            {
                "evidence_id": CONFIG_ID,
                "source_path": "config/pipeline.yaml",
                "data": {"database": {"dsn_env": "DATABASE_URL"}},
            },
            {
                "evidence_id": "ev:compose",
                "source_path": "docker-compose.yml",
                "data": {
                    "services": {
                        "pipeline": {
                            "environment": {
                                "DATABASE_URL": "postgresql://ingestion_app:pw@postgres:5432/logistics"
                            }
                        },
                        "test": {
                            "environment": {
                                "DATABASE_URL": "postgresql://test_user:pw@postgres:5432/logistics"
                            }
                        },
                        "agent": {
                            "environment": {
                                "AGENT_READONLY_DATABASE_URL": "postgresql://agent_ro:pw@postgres:5432/logistics"
                            }
                        },
                    }
                },
            },
        ]
        candidates = extract_role_candidates(docs, job_name="ingestion")
        self.assertEqual(candidates[0]["role"], "ingestion_app")
        self.assertEqual(candidates[0]["config_path"], "config/pipeline.yaml")
        self.assertIn("ev:compose", candidates[0]["related_evidence_ids"])

    def test_explicit_configured_role_wins(self):
        docs = [
            {
                "evidence_id": CONFIG_ID,
                "source_path": "config/pipeline.yaml",
                "data": {"database": {"role": "configured_job_role"}},
            },
            {
                "evidence_id": "ev:compose",
                "source_path": "docker-compose.yml",
                "data": {
                    "services": {
                        "pipeline": {
                            "environment": {
                                "DATABASE_URL": "postgresql://other_role:pw@postgres:5432/logistics"
                            }
                        }
                    }
                },
            },
        ]
        candidates = extract_role_candidates(docs, job_name="ingestion")
        self.assertEqual(candidates[0]["role"], "configured_job_role")


if __name__ == "__main__":
    unittest.main()
