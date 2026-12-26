import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.config import AgentSettings
from agent.lineage import walk_lineage
from agent.llm import LLMResponse
from agent.playbooks import PlaybookLibrary
from agent.schemas import TokenUsage
from agent.state_machine import IncidentAgent
from agent.upstream_inspection import (
    build_inspection_sql,
    immediate_upstream,
    schema_tables,
    should_inspect,
)


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        item = self.responses.pop(0)
        content = item if isinstance(item, str) else json.dumps(item)
        return LLMResponse(
            content=content,
            usage=TokenUsage(prompt_tokens=20, completion_tokens=20, total_tokens=40),
            latency_ms=2.0,
            model="fake-model",
            raw={},
        )


class DynamicConnector:
    def __init__(self, name, handler):
        self.name = name
        self.description = name
        self.handler = handler
        self.calls = []

    def validate_arguments(self, arguments):
        return dict(arguments or {})

    def run(self, arguments=None, **kwargs):
        arguments = dict(arguments or {})
        self.calls.append(arguments)
        return self.handler(arguments)


def fake_evidence(evidence_id, source, data, arguments=None):
    return {
        "id": evidence_id,
        "source": source,
        "arguments": arguments or {},
        "timestamp": "2026-12-18T00:00:06Z",
        "content": {"trust": "untrusted", "data": data},
        "masked_content": data,
        "sha256": "1" * 64,
    }


def lineage_data():
    return {
        "datasets": [
            {
                "name": "marts.daily_delivery_summary",
                "layer": "mart",
                "upstream": ["staging.stg_shipments"],
            },
            {
                "name": "staging.stg_shipments",
                "layer": "staging",
                "upstream": ["raw.shipments"],
            },
            {
                "name": "raw.shipments",
                "layer": "source",
                "primary_key": "shipment_id",
                "upstream": ["source-api:/rows"],
            },
        ],
        "sources": [{"name": "source-api:/rows", "type": "http"}],
    }


def schema_data():
    return {
        "records": [
            {
                "table_schema": "staging",
                "table_name": "stg_shipments",
                "columns": [
                    {"column_name": "shipment_id"},
                    {"column_name": "carrier"},
                    {"column_name": "service_level"},
                    {"column_name": "shipped_at"},
                ],
            },
            {
                "table_schema": "marts",
                "table_name": "daily_delivery_summary",
                "columns": [
                    {"column_name": "summary_date"},
                    {"column_name": "carrier"},
                    {"column_name": "service_level"},
                    {"column_name": "total_shipments"},
                ],
            },
        ]
    }


def connectors():
    def sql_handler(args):
        sql = str(args.get("sql") or "")
        lowered = sql.lower()
        if "from staging.stg_shipments" in lowered and "nulls_" in lowered:
            return fake_evidence(
                "ev:sql:upstream",
                "sql_select",
                {
                    "available": True,
                    "records": [
                        {
                            "row_count": 100,
                            "nulls_carrier": 5,
                            "nulls_service_level": 0,
                            "nulls_shipped_at": 0,
                            "duplicate_key_rows": 0,
                        }
                    ],
                },
                args,
            )
        if "where passed = false" in lowered:
            return fake_evidence(
                "ev:sql:failed",
                "sql_select",
                {
                    "available": True,
                    "records": [
                        {
                            "id": 1,
                            "run_id": "run-1",
                            "metric_name": "null_required_field_count",
                            "metric_value": 5,
                            "threshold": 0,
                            "passed": False,
                            "details": "null values in required fields",
                        }
                    ],
                },
                args,
            )
        if "source_start_date" in lowered:
            return fake_evidence(
                "ev:sql:range",
                "sql_select",
                {
                    "available": True,
                    "records": [
                        {
                            "source_start_date": "2026-12-01",
                            "source_end_date": "2026-12-20",
                            "source_rows": 100,
                        }
                    ],
                },
                args,
            )
        return fake_evidence(
            "ev:sql:planned", "sql_select", {"available": True, "records": []}, args
        )

    def config_handler(args):
        return fake_evidence(
            "ev:config:pipeline",
            "config",
            {"path": "config/pipeline.yaml", "data": {"quality": {"min_rows": 10}}},
            args,
        )

    return {
        "run_history": DynamicConnector(
            "run_history",
            lambda args: fake_evidence(
                "ev:run_history:runs",
                "run_history",
                {
                    "available": True,
                    "records": [
                        {
                            "run_id": "run-1",
                            "pipeline_name": "ingestion",
                            "status": "succeeded",
                            "started_at": "2026-12-18T00:00:01Z",
                            "finished_at": "2026-12-18T00:00:02Z",
                            "error_message": None,
                        }
                    ],
                },
                args,
            ),
        ),
        "sql_select": DynamicConnector("sql_select", sql_handler),
        "logs": DynamicConnector(
            "logs",
            lambda args: fake_evidence(
                "ev:logs:empty", "logs", {"available": True, "records": []}, args
            ),
        ),
        "git_history": DynamicConnector(
            "git_history",
            lambda args: fake_evidence(
                "ev:git_history:recent",
                "git_history",
                {"available": True, "records": []},
                args,
            ),
        ),
        "git_diff": DynamicConnector(
            "git_diff",
            lambda args: fake_evidence(
                "ev:git_diff:head",
                "git_diff",
                {"available": True, "diff": "unchanged"},
                args,
            ),
        ),
        "config": DynamicConnector("config", config_handler),
        "schema": DynamicConnector(
            "schema",
            lambda args: fake_evidence(
                "ev:schema:catalog", "schema", schema_data(), args
            ),
        ),
        "lineage": DynamicConnector(
            "lineage",
            lambda args: fake_evidence(
                "ev:lineage:default", "lineage", lineage_data(), args
            ),
        ),
    }


def triage():
    return {
        "incident_summary": "Required field quality check failed with null values.",
        "primary_symptom": "null values in required fields",
        "affected_components": ["marts.daily_delivery_summary"],
        "initial_hypothesis_areas": ["data quality", "source data"],
        "recommended_connectors": ["sql_select", "schema"],
        "playbook_ids": ["data_quality_source_data"],
    }


def hypotheses():
    return {
        "hypotheses": [
            {
                "id": "hyp-source-null",
                "statement": "Upstream input contains nulls in required fields.",
                "failure_domain": "data_quality",
                "component": "staging.stg_shipments",
                "mechanism": "null source values propagate downstream",
                "trigger": "upstream data change",
                "predictions": ["upstream null counts exceed threshold"],
                "disproof": ["upstream null counts are zero"],
                "is_no_incident": False,
                "prior": 0.6,
            },
            {
                "id": "hyp-transform",
                "statement": "Transformation introduced nulls.",
                "failure_domain": "sql_transformation",
                "component": "marts.daily_delivery_summary",
                "mechanism": "bad join or cast",
                "trigger": "code change",
                "predictions": ["upstream has no nulls but output does"],
                "disproof": ["upstream already has nulls"],
                "is_no_incident": False,
                "prior": 0.4,
            },
            {
                "id": "hyp-no",
                "statement": "No real incident occurred.",
                "failure_domain": "unknown",
                "component": "unknown",
                "mechanism": "normal variation",
                "trigger": "none",
                "predictions": ["checks pass"],
                "disproof": ["failed check observed"],
                "is_no_incident": True,
                "prior": 0.1,
            },
        ]
    }


def plan():
    return {
        "decision_summary": "Inspect the upstream input for nulls.",
        "tool_call": {
            "tool": "sql_select",
            "arguments": {"sql": "SELECT 1", "limit": 1},
            "rationale": "Confirm",
            "discriminates": {"hyp-source-null": "nulls upstream", "hyp-transform": "none"},
            "separation_score": 0.8,
            "targets": ["hyp-source-null", "hyp-transform"],
        },
    }


def evaluate():
    return {
        "decision_summary": "Upstream input has nulls; source-data regression supported.",
        "evaluations": [
            {
                "hypothesis_id": "hyp-source-null",
                "status": "supported",
                "score": 0.9,
                "supporting_evidence_ids": ["ev:sql:upstream", "ev:sql:failed"],
                "contradicting_evidence_ids": [],
                "missing_evidence": [],
                "rationale": "Upstream input has nulls in required fields.",
            },
            {
                "hypothesis_id": "hyp-transform",
                "status": "refuted",
                "score": 0.1,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": ["ev:sql:upstream"],
                "missing_evidence": [],
                "rationale": "Nulls already exist one step upstream.",
            },
            {
                "hypothesis_id": "hyp-no",
                "status": "refuted",
                "score": 0.05,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": ["ev:sql:failed"],
                "missing_evidence": [],
                "rationale": "Failed check observed.",
            },
        ],
        "stop": True,
        "selected_hypothesis_id": "hyp-source-null",
    }


def diagnose():
    return {
        "verdict": "confirmed",
        "failure_domain": "data_quality",
        "severity": "high",
        "root_cause": {
            "summary": "The immediate upstream input contains 5 null required values, explaining the failed null check.",
            "component": "staging.stg_shipments",
            "mechanism": "upstream null values in required field",
            "trigger": "source data regression",
            "onset_at": "2026-12-18T00:00:01Z",
            "evidence_ids": ["ev:sql:upstream", "ev:sql:failed"],
            "evidence_quote": "nulls_carrier",
        },
        "causal_chain": [
            {
                "step": 1,
                "claim": "Upstream input has 5 nulls in carrier.",
                "component": "staging.stg_shipments",
                "mechanism": "null source values",
                "at": "2026-12-18T00:00:01Z",
                "evidence_ids": ["ev:sql:upstream"],
                "evidence_quote": "nulls_carrier",
            }
        ],
        "timeline": [],
        "affected_assets": [
            {
                "asset": "marts.daily_delivery_summary",
                "service": "logistics-pipeline",
                "impact": "null check failed",
                "first_seen": "2026-12-18T00:00:01Z",
                "evidence_ids": ["ev:sql:failed"],
                "evidence_quote": "null_required_field_count",
            }
        ],
        "confidence": {"level": "high", "score": 0.9, "reasons": ["upstream query"]},
        "rejected_hypotheses": [
            {
                "hypothesis_id": "hyp-transform",
                "statement": "Transformation introduced nulls.",
                "failure_domain": "sql_transformation",
                "component": "marts.daily_delivery_summary",
                "reason_rejected": "Upstream input already has nulls.",
                "contradicting_evidence_ids": ["ev:sql:upstream"],
                "score_at_rejection": 0.1,
                "evidence_quote": "nulls_carrier",
            }
        ],
        "missing_evidence": [],
        "decision_summary": "Confirmed upstream nulls in required field.",
    }


def skeptic():
    return {
        "assessment": "No contradictions.",
        "verdict": "uncontradicted",
        "contradictions": [],
        "unsupported_claims": [],
        "missing_evidence": [],
        "residual_uncertainty": [],
    }


class UpstreamInspectionTests(unittest.TestCase):
    def test_playbook_triggers_and_upstream_sql(self):
        triggers = PlaybookLibrary().upstream_inspection_triggers()
        for term in ("missing", "null", "duplicate"):
            self.assertIn(term, triggers)
        incident = type(
            "Incident",
            (),
            {"symptom": "null values found in required field", "metadata": {}},
        )()
        self.assertTrue(should_inspect(incident, {}, triggers))
        tables = schema_tables(
            {"ev:schema": fake_evidence("ev:schema", "schema", schema_data())}
        )
        lineage = walk_lineage(
            lineage_data(), ["marts.daily_delivery_summary"]
        )
        target = immediate_upstream(
            "marts.daily_delivery_summary", lineage, tables
        )
        self.assertEqual(target["table"], "staging.stg_shipments")
        sql = build_inspection_sql(
            target["table"], target["columns"], target.get("primary_key")
        )
        self.assertIn("FROM staging.stg_shipments", sql)
        self.assertIn("nulls_carrier", sql)
        self.assertIn("duplicate_key_rows", sql)

    def test_agent_inspects_input_one_step_upstream_automatically(self):
        incident = {
            "incident_id": "INC-NULL-1",
            "services": ["logistics-pipeline"],
            "assets": ["marts.daily_delivery_summary"],
            "symptom": "null values in required fields failed quality check",
            "severity": "high",
            "window": {
                "start": "2026-12-18T00:00:00Z",
                "end": "2026-12-18T01:00:00Z",
            },
        }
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
            client = FakeClient(
                [triage(), hypotheses(), plan(), evaluate(), diagnose(), skeptic()]
            )
            registry = connectors()
            agent = IncidentAgent(
                settings=settings,
                llm=client,
                connector_registry=registry,
                trace_path=root / "trace.jsonl",
            )
            result = agent.run(incident)
            upstream_calls = [
                call
                for call in registry["sql_select"].calls
                if "from staging.stg_shipments" in str(call.get("sql") or "").lower()
                and "nulls_" in str(call.get("sql") or "").lower()
            ]
            self.assertEqual(len(upstream_calls), 1)
            inspection = result.diagnosis.metadata.upstream_inspection
            self.assertEqual(inspection["table"], "staging.stg_shipments")
            self.assertEqual(inspection["result"]["records"][0]["nulls_carrier"], 5)
            self.assertIn("UPSTREAM_INPUT_INSPECTION", agent.bootstrap_summary)
            self.assertTrue(
                any(
                    (event.attributes or {}).get("purpose")
                    == "upstream_input_inspection"
                    for event in result.trace_events
                )
            )


if __name__ == "__main__":
    unittest.main()
