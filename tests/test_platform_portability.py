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
from agent.metric_signals import build_volume_counts_sql, explanation_matches
from agent.platform_profile import load_platform_profile
from agent.schemas import TokenUsage
from agent.state_machine import IncidentAgent
from service.signals import build_incident_from_signals

FIRST_PLATFORM_TOKENS = (
    "logistics",
    "orbit_freight",
    "nova_post",
    "crest_courier",
    "shipment",
    "carrier",
    "service_level",
    "daily_delivery",
    "stg_shipments",
    "raw.shipments",
    "staging.stg_shipments",
    "marts.daily_delivery_summary",
    "ops.pipeline_runs",
    "ops.data_quality_metrics",
    "ops.monitor_signals",
    "ops.pipeline_logs",
    "ops.service_health",
    "raw.scan_events",
    "staging.stg_scan_events",
    "scan_events",
    "on_time_rate",
    "avg_delivery_hours",
    "exception_rate",
    "shipment_volume",
    "shipment_count",
    "total_shipments",
    "shipped_at",
    "summary_date",
    "rows_loaded_shipments",
    "rows_loaded_scans",
    "pipeline.job_failure",
    "pipeline.data_quality_failures",
    "pipeline.api_retry_events",
    "pipeline.ingestion_duration_ms",
    "pipeline.data_freshness_stale",
    "pipeline.stalled_run",
    "delivery.exception_rate",
    "delivery.on_time_rate",
    "delivery.avg_delivery_hours",
    "delivery.shipment_volume",
    "holiday",
    "logistics-pipeline",
    "logistics-incident-platform",
    "pipeline.yaml",
)

SECOND_BUNDLE = ROOT / "bundles" / "grid-incident"
FIRST_PROFILE = ROOT / "config" / "platform_profile.yaml"


class AlwaysInvalidClient:
    def __init__(self):
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        return LLMResponse(
            content="not json",
            usage=TokenUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            latency_ms=1.0,
            model="fake-model",
            raw={},
        )




class ScriptedGridClient:
    def __init__(self):
        self.calls = 0
        self.message_log = []

    def chat(self, messages, **kwargs):
        self.calls += 1
        self.message_log.append(messages)
        responses = [
            {
                "incident_summary": "Meter ingest failed after an upstream schema change.",
                "primary_symptom": "hourly grid totals stopped updating",
                "affected_components": ["meter-ingest", "gold.grid_hourly"],
                "initial_hypothesis_areas": ["schema", "configuration", "no incident"],
                "recommended_connectors": ["schema", "logs", "lineage"],
                "playbook_ids": ["schema_data_contract"],
            },
            {
                "hypotheses": [
                    {
                        "id": "hyp-schema",
                        "statement": "Upstream meter feed changed its schema and removed the expected field.",
                        "failure_domain": "schema_contract",
                        "component": "landing.meter_reads",
                        "mechanism": "missing expected column breaks ingest load",
                        "trigger": "upstream schema change",
                        "predictions": ["schema shows no expected field and run failed on missing column"],
                        "disproof": ["schema still contains expected field and load succeeded"],
                        "is_no_incident": False,
                        "prior": 0.6,
                    },
                    {
                        "id": "hyp-config",
                        "statement": "A configuration change introduced the wrong source field name.",
                        "failure_domain": "configuration",
                        "component": "meter-ingest",
                        "mechanism": "config reads a field absent from source",
                        "trigger": "recent config commit",
                        "predictions": ["recent diff changed source field"],
                        "disproof": ["diff matches available source schema"],
                        "is_no_incident": False,
                        "prior": 0.25,
                    },
                    {
                        "id": "hyp-no",
                        "statement": "No real incident occurred.",
                        "failure_domain": "unknown",
                        "component": "unknown",
                        "mechanism": "normal variation",
                        "trigger": "none",
                        "predictions": ["runs succeed and outputs update"],
                        "disproof": ["failed run and missing output observed"],
                        "is_no_incident": True,
                        "prior": 0.15,
                    },
                ]
            },
            {
                "decision_summary": "Confirm the failed run error chain.",
                "tool_call": {
                    "tool": "logs",
                    "arguments": {"level": "ERROR", "limit": 50},
                    "rationale": "Read the failed run error.",
                    "discriminates": {
                        "hyp-schema": "missing source column error",
                        "hyp-config": "config field error",
                        "hyp-no": "no errors",
                    },
                    "separation_score": 0.8,
                    "targets": ["hyp-schema", "hyp-config", "hyp-no"],
                },
            },
            {
                "decision_summary": "Schema contract failure is supported; rivals refuted.",
                "evaluations": [
                    {
                        "hypothesis_id": "hyp-schema",
                        "status": "supported",
                        "score": 0.9,
                        "supporting_evidence_ids": [
                            "ev:run_history:5ac8ac04a9244329",
                            "ev:schema:ae7fc385dba8dc9d",
                            "ev:lineage:f07359954ebabf6c",
                        ],
                        "contradicting_evidence_ids": [],
                        "missing_evidence": [],
                        "rationale": "Failed run and schema evidence show missing expected column.",
                    },
                    {
                        "hypothesis_id": "hyp-config",
                        "status": "refuted",
                        "score": 0.1,
                        "supporting_evidence_ids": [],
                        "contradicting_evidence_ids": [
                            "ev:schema:ae7fc385dba8dc9d",
                            "ev:git_diff:19de19c55679b845",
                        ],
                        "missing_evidence": [],
                        "rationale": "Source schema lacks the field named by config; upstream schema drift.",
                    },
                    {
                        "hypothesis_id": "hyp-no",
                        "status": "refuted",
                        "score": 0.05,
                        "supporting_evidence_ids": [],
                        "contradicting_evidence_ids": ["ev:run_history:5ac8ac04a9244329"],
                        "missing_evidence": [],
                        "rationale": "Run failed with missing column.",
                    },
                ],
                "stop": True,
                "selected_hypothesis_id": "hyp-schema",
            },
            {
                "verdict": "confirmed",
                "failure_domain": "schema_contract",
                "severity": "high",
                "root_cause": {
                    "summary": "Upstream meter feed schema no longer contains expected column kwh_reading, so meter-ingest failed on load.",
                    "component": "meter-ingest",
                    "mechanism": "expected source column kwh_reading is missing after upstream schema change",
                    "trigger": "upstream meter feed schema change",
                    "onset_at": "2026-03-04T01:09:00Z",
                    "evidence_ids": [
                        "ev:run_history:5ac8ac04a9244329",
                        "ev:logs:5ce074e91920a547",
                        "ev:schema:ae7fc385dba8dc9d",
                        "ev:lineage:f07359954ebabf6c",
                    ],
                    "evidence_quote": "column kwh_reading does not exist in landing.meter_reads",
                },
                "causal_chain": [
                    {
                        "step": 1,
                        "claim": "Meter ingest failed because source column kwh_reading does not exist in landing.meter_reads.",
                        "component": "meter-ingest",
                        "mechanism": "missing source column",
                        "at": "2026-03-04T01:09:00Z",
                        "evidence_ids": [
                            "ev:run_history:5ac8ac04a9244329",
                            "ev:logs:5ce074e91920a547",
                        ],
                        "evidence_quote": "column kwh_reading does not exist in landing.meter_reads",
                    }
                ],
                "timeline": [
                    {
                        "timestamp": "2026-03-04T01:09:00Z",
                        "phase": "onset",
                        "description": "meter-ingest run failed on missing source column",
                        "service": "meter-ingest",
                        "asset": "gold.grid_hourly",
                        "evidence_ids": ["ev:run_history:5ac8ac04a9244329"],
                        "evidence_quote": "column kwh_reading does not exist in landing.meter_reads",
                    }
                ],
                "affected_assets": [
                    {
                        "asset": "gold.grid_hourly",
                        "service": "meter-ingest",
                        "impact": "hourly grid totals stopped updating",
                        "first_seen": "2026-03-04T01:09:00Z",
                        "evidence_ids": ["ev:run_history:5ac8ac04a9244329"],
                        "evidence_quote": "column kwh_reading does not exist in landing.meter_reads",
                    }
                ],
                "confidence": {
                    "level": "high",
                    "score": 0.9,
                    "reasons": ["Run history and logs show the missing column error; schema confirms it."],
                },
                "rejected_hypotheses": [
                    {
                        "hypothesis_id": "hyp-config",
                        "statement": "Configuration introduced wrong source field.",
                        "failure_domain": "configuration",
                        "component": "meter-ingest",
                        "reason_rejected": "Source schema lacks expected field; upstream drift.",
                        "contradicting_evidence_ids": [
                            "ev:schema:ae7fc385dba8dc9d",
                            "ev:git_diff:19de19c55679b845",
                        ],
                        "score_at_rejection": 0.1,
                        "evidence_quote": "energy_kwh",
                    },
                    {
                        "hypothesis_id": "hyp-no",
                        "statement": "No real incident occurred.",
                        "failure_domain": "unknown",
                        "component": "unknown",
                        "reason_rejected": "Run failed with missing column error.",
                        "contradicting_evidence_ids": ["ev:run_history:5ac8ac04a9244329"],
                        "score_at_rejection": 0.05,
                        "evidence_quote": "column kwh_reading does not exist in landing.meter_reads",
                    },
                ],
                "missing_evidence": [],
                "decision_summary": "Confirmed schema contract failure in meter-ingest.",
            },
            {
                "assessment": "No contradiction found.",
                "verdict": "uncontradicted",
                "contradictions": [],
                "unsupported_claims": [],
                "missing_evidence": [],
                "residual_uncertainty": [],
            },
        ]
        payload = responses[min(self.calls - 1, len(responses) - 1)]
        return LLMResponse(
            content=json.dumps(payload),
            usage=TokenUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
            latency_ms=1.0,
            model="fake-model",
            raw={},
        )


class PlatformProfilePortabilityTests(unittest.TestCase):
    def test_agent_and_service_contain_no_first_platform_names(self):
        offenders = []
        for directory in ("agent", "service", "ui/console"):
            for path in sorted((ROOT / directory).rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                if path.suffix.lower() not in {".py", ".md", ".yaml", ".yml", ".json", ".txt", ".js", ".html", ".css"}:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore").lower()
                for token in FIRST_PLATFORM_TOKENS:
                    if token in text:
                        offenders.append(
                            f"{path.relative_to(ROOT).as_posix()}: {token}"
                        )
        self.assertEqual(offenders, [])

    def test_console_and_playbooks_have_no_first_platform_layer_or_config_names(self):
        console = (ROOT / "ui" / "console" / "console.js").read_text(encoding="utf-8").lower()
        for token in (
            "carrier-api",
            "pipeline.yaml",
            "marts",
            "warehouse",
            "'staging'",
            "'ops'",
            "'mart'",
            "'raw'",
        ):
            self.assertNotIn(token, console)
        for path in sorted((ROOT / "agent" / "playbooks").glob("*.yaml")):
            text = path.read_text(encoding="utf-8").lower()
            self.assertNotIn("pipeline.yaml", text, path.name)
        self.assertEqual(
            load_platform_profile(explicit=FIRST_PROFILE).config_primary,
            "pipeline.yaml",
        )
        self.assertEqual(
            load_platform_profile(bundle_dir=SECOND_BUNDLE).config_primary,
            "ingest.yaml",
        )

    def test_platform_profile_is_the_documented_single_source(self):
        self.assertTrue(FIRST_PROFILE.is_file())
        text = FIRST_PROFILE.read_text(encoding="utf-8")
        self.assertIn("Platform profile", text)
        self.assertIn("expected", text.lower())
        self.assertNotIn("holiday", text.lower())
        profile = load_platform_profile(explicit=FIRST_PROFILE)
        self.assertEqual(profile.name, "logistics-incident-platform")
        self.assertEqual(profile.pipeline_job_name, "ingestion")
        for key in (
            "source_data",
            "staging_data",
            "mart_data",
            "run_history",
            "quality_metrics",
            "monitor_signals",
            "logs",
            "service_health",
        ):
            self.assertTrue(profile.table(key), key)
        self.assertTrue(profile.dimensions)
        self.assertTrue(profile.signal_priorities)
        self.assertTrue(profile.expected_change_sources())
        self.assertTrue(profile.expected_change_files())
        self.assertTrue(profile.metric_layers())
        self.assertTrue(profile.get("columns.run_history"))
        self.assertTrue(profile.get("columns.monitor_signals"))
        self.assertIn("calendar", profile.expected_change_terms())

    def test_second_platform_profile_uses_own_tables_dimensions_priorities_and_events(self):
        profile = load_platform_profile(bundle_dir=SECOND_BUNDLE)
        self.assertEqual(profile.name, "grid-operations-platform")
        self.assertEqual(profile.pipeline_job_name, "meter-ingest")
        self.assertEqual(profile.table("source_data"), "landing.meter_reads")
        self.assertEqual(profile.dimensions, ["region", "tariff"])
        self.assertEqual(profile.signal_priorities["grid.meter_ingest_failure"], 0)

        sql = build_volume_counts_sql(["2026-03-04"], profile=profile).lower()
        self.assertIn("landing.meter_reads", sql)
        self.assertIn("silver.meter_intervals", sql)
        self.assertIn("gold.grid_hourly", sql)
        self.assertIn("reading_count", sql)
        self.assertNotIn("raw.shipments", sql)

        signals = [
            {"id": "sig-a", "name": "grid.feeder_voltage_sag", "timestamp": "2026-03-04T01:10:00Z"},
            {"id": "sig-b", "name": "grid.meter_ingest_failure", "timestamp": "2026-03-04T01:10:00Z"},
        ]
        incident = build_incident_from_signals(signals, profile=profile)
        self.assertEqual(incident["metadata"]["signal"]["name"], "grid.meter_ingest_failure")

        match = explanation_matches(
            {
                "id": "ev:config:maintenance",
                "source": "config",
                "arguments": {"name": "maintenance_calendar.yaml"},
                "content": {
                    "trust": "untrusted",
                    "data": {
                        "path": "config/maintenance_calendar.yaml",
                        "data": {
                            "planned_events": [
                                {
                                    "date": "2026-03-11",
                                    "name": "Feeder maintenance window",
                                    "schedule": "planned maintenance with expected reduced volume",
                                }
                            ]
                        },
                    },
                },
            },
            [{"date": "2026-03-11"}],
            profile=profile,
        )
        self.assertIsNotNone(match)
        self.assertIn("2026-03-11", match["dates"])

    def test_unknown_signal_on_second_bundle_discovers_schema_and_lineage(self):
        incident = json.loads((SECOND_BUNDLE / "incident.json").read_text(encoding="utf-8"))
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
            agent = IncidentAgent(
                settings=settings,
                llm=ScriptedGridClient(),
                trace_path=root / "trace.jsonl",
                bundle_dir=SECOND_BUNDLE,
            )
            result = agent.run(incident)

            self.assertEqual(agent.profile.name, "grid-operations-platform")
            self.assertEqual(agent.profile.source_path.resolve(), (SECOND_BUNDLE / "platform_profile.yaml").resolve())
            self.assertTrue(agent.generic_investigation)
            self.assertFalse(agent.volume_assessment.get("applicable"))
            self.assertEqual(agent.metric_targets, [])

            bootstrap_events = [
                event
                for event in result.trace_events
                if (event.attributes or {}).get("bootstrap")
            ]
            discovered = {
                (event.tool_call or {}).get("tool"): (event.attributes or {})
                for event in bootstrap_events
                if (event.tool_call or {}).get("status") == "ok"
            }
            self.assertIn("schema", discovered)
            self.assertIn("lineage", discovered)
            self.assertTrue(discovered["schema"].get("generic_investigation"))
            self.assertTrue(discovered["lineage"].get("generic_investigation"))
            self.assertTrue(discovered["lineage"].get("lineage"))
            self.assertIn("landing.meter_reads", discovered["lineage"]["lineage"]["upstream_order"])

            evidence_by_source = {}
            for item in result.diagnosis.evidence:
                evidence_by_source.setdefault(item.get("source"), []).append(item)
            self.assertIn("schema", evidence_by_source)
            self.assertIn("lineage", evidence_by_source)
            schema_text = json.dumps(evidence_by_source["schema"], default=str)
            lineage_text = json.dumps(evidence_by_source["lineage"], default=str)
            self.assertIn("landing", schema_text)
            self.assertIn("meter_reads", schema_text)
            self.assertIn("energy_kwh", schema_text)
            self.assertNotIn("kwh_reading", schema_text)
            self.assertIn("meter-feed-api:/v2/reads", lineage_text)
            self.assertIn("gold.grid_hourly", lineage_text)

            diagnosis = result.diagnosis
            self.assertEqual(diagnosis.verdict.value, "confirmed")
            self.assertIsNone(diagnosis.metadata.error)
            self.assertFalse(diagnosis.metadata.fallback)
            self.assertGreaterEqual(diagnosis.metadata.llm_successes, 1)
            self.assertEqual(diagnosis.failure_domain.value, "schema_contract")
            self.assertEqual(diagnosis.root_cause.component, "meter-ingest")
            self.assertIn("kwh_reading", diagnosis.root_cause.evidence_quote)
            self.assertEqual(
                [asset.asset for asset in diagnosis.affected_assets],
                ["gold.grid_hourly"],
            )
            diagnosis_text = json.dumps(
                diagnosis.model_dump(mode="json"), default=str
            ).lower()
            self.assertIn("landing.meter_reads", diagnosis_text)
            self.assertIn("meter-feed-api:/v2/reads", diagnosis_text)
            for token in FIRST_PLATFORM_TOKENS:
                self.assertNotIn(token, diagnosis_text)


if __name__ == "__main__":
    unittest.main()
