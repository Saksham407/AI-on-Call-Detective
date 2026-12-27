import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
for entry in (ROOT, TESTS):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from agent.cli import main as cli_main
from agent.config import AgentSettings
from agent.llm import LLMResponse
from agent.platform_profile import PlatformProfile
from agent.recommend import build_recommendations, needs_model_recommendation
from agent.schemas import RemediationType, TokenUsage, Verdict
from agent.state_machine import IncidentAgent
from connectors import ConnectorContext, ServiceHealthConnector
from test_agent import (
    FakeClient,
    LOGS_EVIDENCE_ID,
    diagnose_response,
    evaluate_response,
    fake_connectors,
    hypotheses_response,
    incident_context,
    make_settings,
    plan_response,
    skeptic_response,
    triage_response,
)
from test_recommend import evidence as recommend_evidence
from test_recommend import make_diagnosis
from test_resilience import connectors as resilient_connectors


class InvalidModelOutputFallbackTests(unittest.TestCase):
    def _run_invalid_plan(self, tmp):
        client = FakeClient(
            [
                triage_response(),
                hypotheses_response(),
                "not json",
                "still not json",
                "{",
            ]
        )
        agent = IncidentAgent(
            settings=make_settings(tmp),
            llm=client,
            connector_registry=resilient_connectors(with_error=True),
            trace_path=Path(tmp) / "trace.jsonl",
        )
        return agent.run(incident_context())

    def test_validation_failure_after_retries_is_labelled_inconclusive_with_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run_invalid_plan(tmp)
            diagnosis = result.diagnosis
            self.assertEqual(diagnosis.verdict, Verdict.inconclusive)
            self.assertTrue(diagnosis.metadata.fallback)
            self.assertIsNotNone(diagnosis.metadata.error)
            self.assertEqual(diagnosis.metadata.error["type"], "LLMValidationError")
            self.assertIn("not valid JSON", diagnosis.metadata.error["message"])
            self.assertTrue(diagnosis.metadata.validation_errors)
            self.assertTrue(
                any("not valid JSON" in item for item in diagnosis.metadata.validation_errors)
            )
            self.assertIn("PLAN_TESTS model output invalid", diagnosis.metadata.fallback_reason)
            self.assertIn("inconclusive", diagnosis.metadata.fallback_reason.lower())
            self.assertTrue(result.evidence_ids)
            self.assertTrue(diagnosis.evidence)
            plan_events = [event for event in result.trace_events if event.step == "PLAN_TESTS"]
            self.assertTrue(any(event.status == "fallback" for event in plan_events))

    def test_cli_does_not_fail_run_when_validation_fallback_diagnosis_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run_invalid_plan(tmp)

            class StubAgent:
                def __init__(self, *args, **kwargs):
                    pass

                def run(self, incident, human_guidance=None):
                    return result

            out = Path(tmp) / "diagnosis.json"
            with patch("agent.cli.AgentSettings.from_env", return_value=object()), patch(
                "agent.cli.IncidentAgent", StubAgent
            ):
                code = cli_main(
                    [
                        "--incident-json",
                        json.dumps(incident_context()),
                        "--diagnosis-out",
                        str(out),
                    ]
                )
            self.assertEqual(code, 0)
            self.assertTrue(out.is_file())
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["verdict"], "inconclusive")
            self.assertTrue(payload["metadata"]["validation_errors"])

    def test_service_health_accepts_until_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root
            context = ConnectorContext(
                workspace_root=workspace,
                platform_root=workspace / "platform",
                runtime_repo=workspace / "runtime" / "platform-repo",
                artifacts_dir=workspace / "platform" / "artifacts",
                dsn=None,
                db=None,
                timeout_ms=2000,
                max_rows=50,
            )
            conn = sqlite3.connect(":memory:")
            conn.execute("ATTACH DATABASE ':memory:' AS ops")
            conn.execute(
                "CREATE TABLE ops.service_health ("
                "id INTEGER, service TEXT, status TEXT, checked_at TEXT, "
                "latency_ms INTEGER, details TEXT, run_id TEXT)"
            )
            conn.executemany(
                "INSERT INTO ops.service_health VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (1, "carrier-api", "ok", "2026-01-01T00:00:00Z", 10, "{}", "run-1"),
                    (2, "carrier-api", "degraded", "2026-01-01T01:00:00Z", 50, "{}", "run-1"),
                    (3, "carrier-api", "failed", "2026-01-01T02:00:00Z", 90, "{}", "run-1"),
                ],
            )
            conn.commit()
            context.db = conn
            try:
                connector = ServiceHealthConnector(context=context)
                validated = connector.validate_arguments(
                    {
                        "service": "carrier-api",
                        "since": "2026-01-01T00:30:00Z",
                        "until": "2026-01-01T01:30:00Z",
                        "limit": 10,
                        "source": "db",
                    }
                )
                self.assertEqual(validated["until"], "2026-01-01T01:30:00Z")
                evidence = connector.run(
                    {
                        "service": "carrier-api",
                        "since": "2026-01-01T00:30:00Z",
                        "until": "2026-01-01T01:30:00Z",
                        "limit": 10,
                        "source": "db",
                    }
                )
                self.assertEqual(evidence.masked_content["source"], "db")
                records = evidence.masked_content["records"]
                self.assertEqual([item["checked_at"] for item in records], ["2026-01-01T01:00:00Z"])
            finally:
                conn.close()


class MechanismScopedOptionsTests(unittest.TestCase):
    def test_config_change_does_not_add_unrelated_permission_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "config" / "pipeline.yaml"
            config_path.parent.mkdir(parents=True, exist_ok=True)
            config_path.write_text(
                "pipeline:\n  name: demo\nquality:\n  min_summary_rows: 50000\n",
                encoding="utf-8",
            )
            role_file = root / "warehouse" / "init" / "01_roles.sql"
            role_file.parent.mkdir(parents=True, exist_ok=True)
            role_file.write_text("-- roles\n", encoding="utf-8")
            items = [
                recommend_evidence(
                    "ev:config:1",
                    "config",
                    {
                        "path": "config/pipeline.yaml",
                        "format": "yaml",
                        "data": {"quality": {"min_summary_rows": 50000}},
                    },
                    {"name": "config/pipeline.yaml"},
                ),
                recommend_evidence(
                    "ev:git_diff:1",
                    "git_diff",
                    {
                        "commit": "abc123",
                        "paths": ["config/pipeline.yaml"],
                        "diff": (
                            "--- a/config/pipeline.yaml\n"
                            "+++ b/config/pipeline.yaml\n"
                            "@@ -3,2 +3,2 @@\n"
                            "-  min_summary_rows: 100\n"
                            "+  min_summary_rows: 50000\n"
                        ),
                    },
                    {"commit": "abc123", "path": "config/pipeline.yaml"},
                ),
                recommend_evidence(
                    "ev:sql_select:1",
                    "sql_select",
                    {
                        "records": [
                            {
                                "metric_name": "summary_populated",
                                "metric_value": 252.0,
                                "threshold": 50000,
                                "passed": False,
                            }
                        ]
                    },
                ),
                recommend_evidence(
                    "ev:permissions:1",
                    "permissions",
                    {
                        "records": [
                            {
                                "role": "ingestion_app",
                                "table": "raw.shipments",
                                "privileges": {"SELECT": True, "INSERT": False},
                                "missing_privileges": ["INSERT"],
                            }
                        ]
                    },
                ),
            ]
            diagnosis, store = make_diagnosis(
                domain="infrastructure_config_change",
                root_component="config/pipeline.yaml",
                root_summary=(
                    "A configuration change in config/pipeline.yaml raised "
                    "quality.min_summary_rows from 100 to 50000 and failed the check."
                ),
                evidence_items=items,
                root_evidence_ids=["ev:config:1", "ev:git_diff:1", "ev:sql_select:1"],
            )
            setting_history = [
                {
                    "status": "found",
                    "config_path": "config/pipeline.yaml",
                    "setting": "quality.min_summary_rows",
                    "current_value": "50000",
                    "previous_value": "100",
                    "introduced_by": "abc123",
                    "evidence_ids": ["ev:git_diff:1", "ev:config:1"],
                }
            ]
            profile = PlatformProfile(
                {
                    "pipeline": {"service": "demo-service"},
                    "remediation": {"permission_file": "warehouse/init/01_roles.sql"},
                }
            )
            options, _checks, _info = build_recommendations(
                diagnosis,
                evidence_store=store,
                profile=profile,
                setting_history=setting_history,
                roots=[root],
            )
            self.assertTrue(options)
            self.assertEqual({item.type for item in options}, {RemediationType.config})
            self.assertFalse(any(item.type == RemediationType.permission for item in options))

    def test_connectivity_failure_with_permissions_evidence_adds_no_permission_fix(self):
        permissions = recommend_evidence(
            "ev:permissions:1",
            "permissions",
            {
                "records": [
                    {
                        "role": "agent_ro",
                        "table": "marts.daily_delivery_summary",
                        "privileges": {"SELECT": True, "INSERT": False},
                        "missing_privileges": ["INSERT", "UPDATE"],
                    }
                ]
            },
        )
        diagnosis, store = make_diagnosis(
            domain="auth_permissions_connectivity",
            root_component="ingestion",
            root_summary=(
                "Authentication, authorization, or connectivity failure: carrier API "
                "health check failed with connection refused."
            ),
            evidence_items=[permissions],
            root_evidence_ids=["ev:permissions:1"],
        )
        diagnosis = diagnosis.model_copy(
            update={
                "root_cause": diagnosis.root_cause.model_copy(
                    update={
                        "mechanism": (
                            "Authentication, authorization, or connectivity failure: "
                            "carrier API health check failed"
                        )
                    }
                )
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            role_file = root / "warehouse" / "init" / "01_roles.sql"
            role_file.parent.mkdir(parents=True, exist_ok=True)
            role_file.write_text("-- roles\n", encoding="utf-8")
            profile = PlatformProfile(
                {
                    "pipeline": {"service": "demo-service"},
                    "remediation": {"permission_file": "warehouse/init/01_roles.sql"},
                }
            )
            options, _checks, _info = build_recommendations(
                diagnosis,
                evidence_store=store,
                profile=profile,
                roots=[root],
            )
            self.assertFalse(
                any(item.type == RemediationType.permission for item in options)
            )

    def test_revoked_permission_targets_mechanism_role_table_and_privilege(self):
        permissions = recommend_evidence(
            "ev:permissions:1",
            "permissions",
            {
                "records": [
                    {
                        "role": "ingestion_app",
                        "table": "marts.daily_delivery_summary",
                        "privileges": {"SELECT": True},
                        "missing_privileges": ["REFERENCES", "TRIGGER"],
                    },
                    {
                        "role": "ingestion_app",
                        "table": "raw.shipments",
                        "privileges": {"SELECT": True},
                        "missing_privileges": ["INSERT", "REFERENCES", "TRIGGER"],
                    },
                ]
            },
        )
        diagnosis, store = make_diagnosis(
            domain="auth_permissions_connectivity",
            root_component="raw.shipments",
            root_summary=(
                "Effective privileges for ingestion_app lack INSERT on raw.shipments, "
                "so the write failed with InsufficientPrivilege."
            ),
            evidence_items=[permissions],
            root_evidence_ids=["ev:permissions:1"],
        )
        diagnosis = diagnosis.model_copy(
            update={
                "root_cause": diagnosis.root_cause.model_copy(
                    update={
                        "mechanism": (
                            "Missing INSERT privilege for role ingestion_app on raw.shipments"
                        )
                    }
                )
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            role_file = root / "warehouse" / "init" / "01_roles.sql"
            role_file.parent.mkdir(parents=True, exist_ok=True)
            role_file.write_text("-- roles\n", encoding="utf-8")
            profile = PlatformProfile(
                {
                    "pipeline": {"service": "demo-service"},
                    "remediation": {"permission_file": "warehouse/init/01_roles.sql"},
                }
            )
            options, _checks, _info = build_recommendations(
                diagnosis,
                evidence_store=store,
                profile=profile,
                roots=[root],
            )
            self.assertEqual(len(options), 1)
            option = options[0]
            self.assertEqual(option.type, RemediationType.permission)
            self.assertIn("role:ingestion_app", option.target_setting)
            self.assertIn("table:raw.shipments", option.target_setting)
            self.assertIn("GRANT INSERT ON raw.shipments TO ingestion_app;", option.diff)


class RulesEscalateModelFixTests(unittest.TestCase):
    def test_escalate_only_for_familiar_domain_lets_model_propose_cited_source_fix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "ingestion" / "app" / "ingest.py"
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text(
                "def load(rows):\n"
                "    for row in rows:\n"
                "        insert(row)\n",
                encoding="utf-8",
            )

            class GitDiffConnector:
                name = "git_diff"
                description = "fake git diff"
                argument_schema = {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": True,
                }

                def validate_arguments(self, arguments):
                    return dict(arguments or {})

                def run(self, arguments=None, **kwargs):
                    return {
                        "id": "ev:git_diff:head",
                        "source": "git_diff",
                        "arguments": dict(arguments or {}),
                        "timestamp": "2026-01-01T00:00:04Z",
                        "content": {
                            "trust": "untrusted",
                            "untrusted": True,
                            "data": {
                                "commit": "abc123",
                                "paths": ["ingestion/app/ingest.py"],
                                "diff": (
                                    "--- a/ingestion/app/ingest.py\n"
                                    "+++ b/ingestion/app/ingest.py\n"
                                    "@@ -2,2 +2,2 @@\n"
                                    "     for row in rows:\n"
                                    "-        insert(row)\n"
                                    "+        upsert(row)\n"
                                ),
                            },
                        },
                        "masked_content": {
                            "commit": "abc123",
                            "paths": ["ingestion/app/ingest.py"],
                            "diff": (
                                "--- a/ingestion/app/ingest.py\n"
                                "+++ b/ingestion/app/ingest.py\n"
                                "@@ -2,2 +2,2 @@\n"
                                "     for row in rows:\n"
                                "-        insert(row)\n"
                                "+        upsert(row)\n"
                            ),
                        },
                        "sha256": "b" * 64,
                        "injection_flags": [],
                    }

            connectors = fake_connectors()
            connectors["git_diff"] = GitDiffConnector()
            diagnose = diagnose_response()
            diagnose["verdict"] = "probable"
            diagnose["failure_domain"] = "data_pipeline"
            diagnose["root_cause"] = {
                "summary": (
                    "The ingestion job failed with a duplicate-key error because "
                    "ingestion/app/ingest.py uses a plain insert instead of an upsert."
                ),
                "component": "ingestion/app/ingest.py",
                "mechanism": "plain insert of existing key instead of upsert",
                "trigger": "rerun over existing keys",
                "onset_at": "2026-01-01T00:00:05Z",
                "evidence_ids": [LOGS_EVIDENCE_ID],
                "evidence_quote": "job failed",
            }
            recommend_payload = {
                "options": [
                    {
                        "type": "code",
                        "title": "Use upsert instead of plain insert",
                        "target_file": "ingestion/app/ingest.py",
                        "target_setting": "ingestion/app/ingest.py:load",
                        "diff": (
                            "--- a/ingestion/app/ingest.py\n"
                            "+++ b/ingestion/app/ingest.py\n"
                            "@@ -2,2 +2,2 @@\n"
                            "     for row in rows:\n"
                            "-        insert(row)\n"
                            "+        upsert(row)\n"
                        ),
                        "why": "Replacing the plain insert with upsert avoids duplicate-key failures on reruns.",
                        "risks": ["Upsert semantics change conflict handling."],
                        "impacted_components": ["raw.orders"],
                        "validation_steps": [
                            "Re-run the ingestion over existing keys and confirm no duplicate-key error."
                        ],
                        "rollback_steps": ["Restore insert(row) in ingestion/app/ingest.py."],
                        "if_nothing_done": "Reruns continue to fail on duplicate keys.",
                        "evidence_ids": [LOGS_EVIDENCE_ID],
                        "citations": [
                            {
                                "field": "why",
                                "claim": "Plain insert causes duplicate-key failure.",
                                "evidence_ids": [LOGS_EVIDENCE_ID],
                                "evidence_quote": "job failed",
                            },
                            {
                                "field": "risks[0]",
                                "claim": "Upsert changes conflict handling.",
                                "evidence_ids": [LOGS_EVIDENCE_ID],
                                "evidence_quote": "job failed",
                            },
                            {
                                "field": "validation_steps[0]",
                                "claim": "Rerun without duplicate error.",
                                "evidence_ids": [LOGS_EVIDENCE_ID],
                                "evidence_quote": "job failed",
                            },
                            {
                                "field": "rollback_steps[0]",
                                "claim": "Restore previous code.",
                                "evidence_ids": [LOGS_EVIDENCE_ID],
                                "evidence_quote": "job failed",
                            },
                            {
                                "field": "if_nothing_done",
                                "claim": "Reruns keep failing.",
                                "evidence_ids": [LOGS_EVIDENCE_ID],
                                "evidence_quote": "job failed",
                            },
                        ],
                    }
                ]
            }
            client = FakeClient(
                [
                    triage_response(),
                    hypotheses_response(),
                    plan_response(),
                    evaluate_response(),
                    diagnose,
                    skeptic_response(),
                    recommend_payload,
                ]
            )
            agent = IncidentAgent(
                settings=make_settings(root),
                llm=client,
                connector_registry=connectors,
                trace_path=root / "trace.jsonl",
            )
            result = agent.run(incident_context())
            recommend_event = [
                event for event in result.trace_events if event.step == "RECOMMEND"
            ][-1]
            self.assertTrue(recommend_event.attributes.get("model_fallback_used"))
            self.assertTrue(recommend_event.attributes.get("model_fallback_options"))
            options = result.diagnosis.recommendations
            self.assertEqual(len(options), 1)
            option = options[0]
            self.assertEqual(option.type, RemediationType.code)
            self.assertEqual(option.target_file, "ingestion/app/ingest.py")
            self.assertTrue(option.temp_copy_check.checked)
            self.assertTrue(option.temp_copy_check.applies)
            self.assertTrue(option.temp_copy_check.real_repo_unchanged)
            self.assertIn("+        upsert(row)", option.diff)
            self.assertEqual(
                source.read_text(encoding="utf-8"),
                "def load(rows):\n    for row in rows:\n        insert(row)\n",
            )

    def test_needs_model_recommendation_for_escalate_only_with_cited_code_file(self):
        git_diff = recommend_evidence(
            "ev:git_diff:1",
            "git_diff",
            {
                "commit": "abc123",
                "paths": ["ingestion/app/ingest.py"],
                "diff": "--- a/ingestion/app/ingest.py\n+++ b/ingestion/app/ingest.py\n",
            },
        )
        diagnosis, _store = make_diagnosis(
            verdict=Verdict.probable,
            domain="data_pipeline",
            root_component="ingestion/app/ingest.py",
            root_summary="Rerun uses plain insert in ingestion/app/ingest.py.",
            evidence_items=[git_diff],
            root_evidence_ids=["ev:git_diff:1"],
        )
        escalate_option = build_recommendations(
            diagnosis,
            evidence_store={"ev:git_diff:1": git_diff},
            roots=[],
        )[0][0]
        self.assertEqual(escalate_option.type, RemediationType.escalate)
        self.assertTrue(
            needs_model_recommendation(
                diagnosis, [escalate_option], {"ev:git_diff:1": git_diff}
            )
        )


class VerdictLabelsAndFalseAlarmTests(unittest.TestCase):
    def test_probable_fix_is_labelled_verify_first_with_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "config" / "pipeline.yaml"
            config_path.parent.mkdir(parents=True, exist_ok=True)
            config_path.write_text(
                "pipeline:\n  name: demo\nquality:\n  min_summary_rows: 50000\n",
                encoding="utf-8",
            )
            items = [
                recommend_evidence(
                    "ev:config:1",
                    "config",
                    {
                        "path": "config/pipeline.yaml",
                        "format": "yaml",
                        "data": {"quality": {"min_summary_rows": 50000}},
                    },
                    {"name": "config/pipeline.yaml"},
                ),
                recommend_evidence(
                    "ev:git_diff:1",
                    "git_diff",
                    {
                        "commit": "abc123",
                        "paths": ["config/pipeline.yaml"],
                        "diff": (
                            "--- a/config/pipeline.yaml\n"
                            "+++ b/config/pipeline.yaml\n"
                            "@@ -3,2 +3,2 @@\n"
                            "-  min_summary_rows: 100\n"
                            "+  min_summary_rows: 50000\n"
                        ),
                    },
                    {"commit": "abc123", "path": "config/pipeline.yaml"},
                ),
            ]
            diagnosis, store = make_diagnosis(
                verdict=Verdict.probable,
                domain="infrastructure_config_change",
                root_component="config/pipeline.yaml",
                root_summary=(
                    "quality.min_summary_rows was raised from 100 to 50000 in "
                    "config/pipeline.yaml and likely caused the check failure."
                ),
                evidence_items=items,
                root_evidence_ids=["ev:config:1", "ev:git_diff:1"],
            )
            setting_history = [
                {
                    "status": "found",
                    "config_path": "config/pipeline.yaml",
                    "setting": "quality.min_summary_rows",
                    "current_value": "50000",
                    "previous_value": "100",
                    "introduced_by": "abc123",
                    "evidence_ids": ["ev:git_diff:1", "ev:config:1"],
                }
            ]
            options, _checks, _info = build_recommendations(
                diagnosis,
                evidence_store=store,
                setting_history=setting_history,
                roots=[root],
            )
            self.assertEqual(len(options), 1)
            option = options[0]
            self.assertEqual(option.label, "verify first")
            self.assertTrue(option.verify_check)
            self.assertTrue(option.title.lower().startswith("verify first"))
            self.assertTrue(option.validation_steps[0].lower().startswith("verify first"))
            self.assertIn(option.verify_check, option.validation_steps[0])
            self.assertFalse(option.applied)
            self.assertTrue(option.diff.startswith("NOT APPLIED"))

    def test_apply_probable_label_ignores_confirmed_and_non_fix(self):
        diagnosis, store = make_diagnosis(verdict=Verdict.confirmed)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "config" / "pipeline.yaml"
            config_path.parent.mkdir(parents=True, exist_ok=True)
            config_path.write_text("quality:\n  min_summary_rows: 50000\n", encoding="utf-8")
            items = [
                recommend_evidence(
                    "ev:config:1",
                    "config",
                    {
                        "path": "config/pipeline.yaml",
                        "format": "yaml",
                        "data": {"quality": {"min_summary_rows": 50000}},
                    },
                    {"name": "config/pipeline.yaml"},
                )
            ]
            diagnosis, store = make_diagnosis(
                verdict=Verdict.confirmed,
                domain="infrastructure_config_change",
                root_component="config/pipeline.yaml",
                root_summary="quality.min_summary_rows is 50000 in config/pipeline.yaml.",
                evidence_items=items,
                root_evidence_ids=["ev:config:1"],
            )
            setting_history = [
                {
                    "status": "found",
                    "config_path": "config/pipeline.yaml",
                    "setting": "quality.min_summary_rows",
                    "current_value": "50000",
                    "previous_value": "100",
                    "evidence_ids": ["ev:config:1"],
                }
            ]
            options, _checks, _info = build_recommendations(
                diagnosis,
                evidence_store=store,
                setting_history=setting_history,
                roots=[root],
            )
            self.assertNotIn(options[0].label, {"verify first"})

    def test_false_alarm_recommends_no_action(self):
        items = [
            recommend_evidence(
                "ev:logs:1",
                "logs",
                {
                    "records": [
                        {
                            "ts": "2026-01-01T00:00:05Z",
                            "level": "INFO",
                            "message": "expected holiday volume drop reconciles",
                        }
                    ]
                },
            )
        ]
        diagnosis, store = make_diagnosis(
            verdict=Verdict.false_alarm,
            domain="unknown",
            root_component="marts.orders_summary",
            root_summary="Expected holiday volume drop reconciles across layers.",
            evidence_items=items,
            root_evidence_ids=["ev:logs:1"],
            affected_assets=[],
        )
        options, checks, info = build_recommendations(diagnosis, evidence_store=store)
        self.assertEqual(options, [])
        self.assertEqual(checks, [])
        self.assertTrue(info["no_action"])
        self.assertEqual(info["recommended_action"], "no action")


if __name__ == "__main__":
    unittest.main()
