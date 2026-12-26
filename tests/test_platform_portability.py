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


class PlatformProfilePortabilityTests(unittest.TestCase):
    def test_agent_and_service_contain_no_first_platform_names(self):
        offenders = []
        for directory in ("agent", "service"):
            for path in sorted((ROOT / directory).rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                if path.suffix.lower() not in {".py", ".md", ".yaml", ".yml", ".json", ".txt"}:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore").lower()
                for token in FIRST_PLATFORM_TOKENS:
                    if token in text:
                        offenders.append(
                            f"{path.relative_to(ROOT).as_posix()}: {token}"
                        )
        self.assertEqual(offenders, [])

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
                llm=AlwaysInvalidClient(),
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
