import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.impact import assess_impact, compute_severity, load_severity_policy
from agent.schemas import DiagnoseOutput, IncidentContext, Severity


class SeverityTests(unittest.TestCase):
    def test_severity_is_computed_from_business_impact_sla_and_spread(self):
        critical = compute_severity("critical outage", True, 3)
        self.assertEqual(critical["severity"], Severity.critical)
        high = compute_severity("major degraded service", True, 0)
        self.assertEqual(high["severity"], Severity.high)
        medium = compute_severity("some subset affected", False, 1)
        self.assertEqual(medium["severity"], Severity.medium)
        low = compute_severity("minor cosmetic issue", False, 0)
        self.assertEqual(low["severity"], Severity.low)
        info = compute_severity("no impact", False, 0)
        self.assertEqual(info["severity"], Severity.info)
        for result in (critical, high, medium, low, info):
            self.assertTrue(result["reasons"])

    def test_fallback_severity_used_when_no_impact_inputs(self):
        result = compute_severity("", False, 0, fallback=Severity.high)
        self.assertEqual(result["severity"], Severity.high)
        self.assertTrue(any("retained reported severity" in item for item in result["reasons"]))
        self.assertEqual(result["severity_tier"], "SEV2")

    def test_severity_tiers_come_from_versioned_config_with_reasons(self):
        policy = load_severity_policy()
        self.assertEqual(policy["version"], "1.0")
        self.assertEqual(
            list(policy["tiers"].keys()), ["SEV1", "SEV2", "SEV3", "SEV4"]
        )
        sev1 = compute_severity(
            "critical outage",
            True,
            3,
            affected_assets=["marts.orders", "marts.delivery", "api.orders"],
            data_loss_risk="confirmed",
            ongoing=True,
        )
        self.assertEqual(sev1["severity_tier"], "SEV1")
        self.assertIn("policy version 1.0", " ".join(sev1["reasons"]).lower())
        reasons = " ".join(sev1["reasons"]).lower()
        self.assertIn("business impact", reasons)
        self.assertIn("affected assets", reasons)
        self.assertIn("data loss risk", reasons)
        self.assertIn("ongoing", reasons)
        sev2 = compute_severity(
            "major degraded service",
            False,
            1,
            affected_assets=["marts.orders"],
            data_loss_risk="none",
            ongoing=False,
        )
        self.assertEqual(sev2["severity_tier"], "SEV2")
        sev3 = compute_severity(
            "some subset affected",
            False,
            1,
            affected_assets=["marts.orders"],
            data_loss_risk="none",
            ongoing=False,
        )
        self.assertEqual(sev3["severity_tier"], "SEV3")
        sev4 = compute_severity(
            "minor cosmetic issue",
            False,
            0,
            affected_assets=[],
            data_loss_risk="none",
            ongoing=False,
        )
        self.assertEqual(sev4["severity_tier"], "SEV4")


def make_output(impact=None):
    return DiagnoseOutput.model_validate(
        {
            "verdict": "probable",
            "failure_domain": "data",
            "severity": "medium",
            "root_cause": {
                "summary": "orders load failed",
                "component": "orders",
                "mechanism": "job failed",
                "trigger": "unknown",
                "onset_at": "2026-01-01T00:05:00Z",
                "evidence_ids": ["ev:logs:1"],
                "evidence_quote": "failed",
            },
            "causal_chain": [
                {
                    "step": 1,
                    "claim": "orders load failed",
                    "component": "orders",
                    "mechanism": "job failed",
                    "at": "2026-01-01T00:05:00Z",
                    "evidence_ids": ["ev:logs:1"],
                    "evidence_quote": "failed",
                }
            ],
            "timeline": [
                {
                    "timestamp": "2026-01-01T00:05:00Z",
                    "phase": "onset",
                    "description": "orders load failed",
                    "service": "orders",
                    "evidence_ids": ["ev:logs:1"],
                    "evidence_quote": "failed",
                }
            ],
            "affected_assets": [
                {
                    "asset": "marts.orders_summary",
                    "service": "orders",
                    "impact": "critical reporting outage with SLA breach",
                    "first_seen": "2026-01-01T00:05:00Z",
                    "evidence_ids": ["ev:logs:1"],
                    "evidence_quote": "failed",
                }
            ],
            "confidence": {"level": "medium", "score": 0.6, "reasons": ["logs"]},
            "rejected_hypotheses": [],
            "missing_evidence": [],
            "impact": impact,
        }
    )


class ImpactAssessmentTests(unittest.TestCase):
    def test_reports_first_affected_upstream_downstream_and_severity(self):
        lineage = {
            "nodes": [
                {
                    "name": "raw.orders",
                    "upstream": ["source-api:/orders"],
                },
                {
                    "name": "staging.stg_orders",
                    "upstream": ["raw.orders"],
                },
                {
                    "name": "marts.orders_summary",
                    "upstream": ["staging.stg_orders"],
                },
            ],
            "edges": [
                {"from": "marts.orders_summary", "to": "staging.stg_orders"},
                {"from": "staging.stg_orders", "to": "raw.orders"},
                {"from": "raw.orders", "to": "source-api:/orders"},
            ],
        }
        output = make_output(
            impact={
                "first_affected_component": "orders",
                "business_impact": "critical reporting outage",
                "sla_breach": True,
                "downstream_spread": 3,
            }
        )
        incident = IncidentContext.model_validate(
            {
                "incident_id": "INC-IMPACT-1",
                "services": ["orders"],
                "assets": ["marts.orders_summary"],
                "symptom": "orders summary missing",
            }
        )
        impact = assess_impact(output, incident=incident, lineage_walk=lineage)
        self.assertEqual(impact.first_affected_component, "orders")
        self.assertEqual(impact.business_impact_level, "critical")
        self.assertTrue(impact.sla_breach)
        self.assertEqual(impact.downstream_spread, 3)
        self.assertEqual(impact.severity, Severity.critical)
        self.assertEqual(impact.severity_tier, "SEV1")
        self.assertEqual(impact.severity_policy_version, "1.0")
        self.assertIn("marts.orders_summary", impact.downstream_impact)
        self.assertTrue(impact.severity_reasons)

    def test_first_affected_component_uses_earliest_timed_component(self):
        output = make_output(
            impact={
                "business_impact": "high impact",
                "sla_breach": False,
                "downstream_spread": 1,
            }
        )
        output.causal_chain.insert(
            0,
            output.causal_chain[0].model_copy(
                update={
                    "step": 1,
                    "component": "upstream_orders_source",
                    "at": output.causal_chain[0].at.replace(hour=0, minute=4),
                }
            ),
        )
        output.causal_chain[1] = output.causal_chain[1].model_copy(update={"step": 2})
        impact = assess_impact(output)
        self.assertEqual(impact.first_affected_component, "upstream_orders_source")

    def test_lineage_upstream_and_downstream_impact(self):
        lineage = {
            "nodes": [
                {"name": "raw.orders", "upstream": ["source-api:/orders"]},
                {"name": "marts.orders_summary", "upstream": ["raw.orders"]},
            ],
            "edges": [
                {"from": "marts.orders_summary", "to": "raw.orders"},
                {"from": "raw.orders", "to": "source-api:/orders"},
            ],
        }
        output = make_output(
            impact={
                "first_affected_component": "raw.orders",
                "business_impact": "high impact",
                "sla_breach": True,
                "downstream_spread": 0,
            }
        )
        impact = assess_impact(output, lineage_walk=lineage)
        self.assertEqual(impact.first_affected_component, "raw.orders")
        self.assertIn("source-api:/orders", impact.upstream_impact)
        self.assertIn("marts.orders_summary", impact.downstream_impact)
        self.assertGreaterEqual(impact.downstream_spread, 1)


if __name__ == "__main__":
    unittest.main()
