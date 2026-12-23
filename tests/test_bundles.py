import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.bundles import load_bundle_incident
from agent.cli import main as cli_main
from agent.config import AgentSettings
from agent.llm import LLMResponse
from agent.preflight import DatabasePreflightError, ensure_database_available
from agent.schemas import TokenUsage
from agent.state_machine import IncidentAgent
from connectors.bundle import (
    BundleAlertsConnector,
    BundleLogsConnector,
    bundle_inventory,
    load_bundle_connectors,
)


def write_bundle(root, include_incident=True):
    root = Path(root)
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "history").mkdir(parents=True, exist_ok=True)
    (root / "past_incidents").mkdir(parents=True, exist_ok=True)
    if include_incident:
        (root / "incident.json").write_text(
            json.dumps(
                {
                    "incident_id": "INC-BUNDLE-1",
                    "services": ["orders"],
                    "assets": ["marts.orders_summary"],
                    "symptom": "orders load failed",
                    "window": {
                        "start": "2026-01-01T00:00:00Z",
                        "end": "2026-01-01T00:30:00Z",
                    },
                }
            ),
            encoding="utf-8",
        )
    (root / "alerts.jsonl").write_text(
        json.dumps(
            {
                "timestamp": "2026-01-01T00:05:00Z",
                "service": "orders",
                "severity": "critical",
                "message": "orders freshness alert",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "logs.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "timestamp": "2026-01-01T00:04:00Z",
                        "run_id": "run-1",
                        "level": "INFO",
                        "service": "orders",
                        "event": "started",
                        "message": "load started",
                    }
                ),
                json.dumps(
                    {
                        "timestamp": "2026-01-01T00:06:00Z",
                        "run_id": "run-1",
                        "level": "ERROR",
                        "service": "orders",
                        "event": "failed",
                        "message": "load failed",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "metrics.jsonl").write_text(
        json.dumps(
            {
                "timestamp": "2026-01-01T00:05:00Z",
                "name": "delivery.on_time_rate",
                "service": "orders",
                "asset": "marts.orders_summary",
                "value": 0.12,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "config" / "pipeline.yaml").write_text(
        "pipeline:\n  name: orders\nquality:\n  min_rows: 10\n",
        encoding="utf-8",
    )
    (root / "history" / "run_history.jsonl").write_text(
        json.dumps(
            {
                "run_id": "run-1",
                "pipeline_name": "orders_load",
                "status": "failed",
                "started_at": "2026-01-01T00:04:00Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "history" / "git_history.jsonl").write_text(
        json.dumps(
            {
                "hash": "abc123",
                "date": "2026-01-01T00:01:00Z",
                "subject": "Change config",
                "paths": ["config/pipeline.yaml"],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "history" / "git_diff.json").write_text(
        json.dumps(
            {
                "commit": "abc123",
                "paths": ["config/pipeline.yaml"],
                "diff": "-  min_rows: 5\n+  min_rows: 10\n",
            }
        ),
        encoding="utf-8",
    )
    (root / "past_incidents" / "INC-OLD.md").write_text(
        "# Past hint\nA previous load failure was access related.\n",
        encoding="utf-8",
    )
    return root


class BundleConnectorTests(unittest.TestCase):
    def test_bundle_connectors_use_common_interface_and_are_masked_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = write_bundle(tmp)
            connectors = load_bundle_connectors(root)
            for name in (
                "alerts",
                "logs",
                "metrics",
                "config",
                "run_history",
                "git_history",
                "git_diff",
                "past_incidents",
                "service_health",
                "schema",
                "lineage",
                "permissions",
            ):
                self.assertIn(name, connectors)
                connector = connectors[name]
                self.assertTrue(connector.name)
                self.assertTrue(connector.description)
                self.assertEqual(connector.argument_schema["type"], "object")
            logs = connectors["logs"]
            first = logs.run(level="ERROR", limit=10)
            second = logs.run({"level": "ERROR", "limit": 10})
            self.assertEqual(first.id, second.id)
            self.assertTrue(first.content["untrusted"])
            self.assertEqual(first.masked_content["row_count"], 1)
            alerts = connectors["alerts"].run(severity="critical")
            self.assertEqual(alerts.masked_content["row_count"], 1)
            config = connectors["config"].run(name="pipeline.yaml")
            self.assertEqual(config.masked_content["data"]["quality"]["min_rows"], 10)
            hints = connectors["past_incidents"].run(limit=5)
            self.assertTrue(hints.masked_content["hint_only"])
            self.assertEqual(hints.masked_content["row_count"], 1)

    def test_missing_bundle_parts_are_tolerated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            connectors = load_bundle_connectors(root)
            evidence = connectors["logs"].run(limit=5)
            self.assertFalse(evidence.masked_content["available"])
            self.assertEqual(evidence.masked_content["records"], [])
            alerts = connectors["alerts"].run(limit=5)
            self.assertFalse(alerts.masked_content["available"])
            inventory = bundle_inventory(root)
            self.assertEqual(
                set(inventory["missing"]),
                {"alerts", "logs", "metrics", "config", "history", "past_incidents"},
            )

    def test_bundle_incident_is_inferred_when_incident_file_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = write_bundle(tmp, include_incident=False)
            incident = load_bundle_incident(root)
            self.assertEqual(incident["services"], ["orders"])
            self.assertEqual(incident["symptom"], "orders freshness alert")
            self.assertIn("window", incident)
            self.assertEqual(incident["metadata"]["source"], "offline_bundle")

    def test_missing_parts_tolerated_by_agent_and_no_database_needed(self):
        class FakeClient:
            def __init__(self):
                self.calls = 0
                self.message_log = []

            def chat(self, messages, **kwargs):
                self.calls += 1
                self.message_log.append(messages)
                if self.calls == 1:
                    content = json.dumps(
                        {
                            "incident_summary": "orders load failed",
                            "primary_symptom": "orders load failed",
                            "affected_components": ["orders"],
                            "initial_hypothesis_areas": ["data"],
                            "recommended_connectors": ["logs", "run_history"],
                            "playbook_ids": ["data_pipeline"],
                        }
                    )
                else:
                    content = "not json"
                return LLMResponse(
                    content=content,
                    usage=TokenUsage(prompt_tokens=5, completion_tokens=5, total_tokens=10),
                    latency_ms=1.0,
                    model="fake-model",
                    raw={},
                )

        with tempfile.TemporaryDirectory() as tmp:
            root = write_bundle(tmp)
            with patch.dict(os.environ, {}, clear=False):
                for key in (
                    "AGENT_READONLY_DATABASE_URL",
                    "READONLY_DATABASE_URL",
                    "PLATFORM_READONLY_DATABASE_URL",
                    "POSTGRES_READONLY_DSN",
                ):
                    os.environ.pop(key, None)
                settings = AgentSettings(
                    model="fake-model",
                    workspace_root=root,
                    platform_root=root,
                    runtime_repo=root / "runtime",
                    artifacts_dir=root / "artifacts",
                    token_budget=200000,
                    diagnosis_reserve_tokens=1000,
                    max_tokens=512,
                )
                client = FakeClient()
                agent = IncidentAgent(
                    settings=settings,
                    llm=client,
                    trace_path=root / "trace.jsonl",
                    bundle_dir=root,
                )
                result = agent.run(load_bundle_incident(root))
                self.assertEqual(result.diagnosis.verdict.value, "inconclusive")
                bootstrap_tools = {
                    event.tool_call.get("tool")
                    for event in result.trace_events
                    if event.attributes.get("bootstrap") and event.tool_call
                }
                self.assertTrue(
                    {"logs", "run_history", "config", "git_history", "git_diff"}
                    <= bootstrap_tools
                )
                self.assertFalse(any(item.startswith("ev:sql_select") for item in result.evidence_ids))
                self.assertTrue(
                    any("selected_playbooks" in entry[-1]["content"] for entry in client.message_log[1:])
                )


class BundleDirValidationTests(unittest.TestCase):
    def _make_repo(self, tmp):
        root = Path(tmp)
        write_bundle(root / "bundles" / "valid")
        for name in ("faults", "eval", "traces", "tests"):
            folder = root / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "incident.json").write_text(
                json.dumps({"incident_id": f"INC-{name}", "symptom": "leak"}),
                encoding="utf-8",
            )
        (root / ".env").write_text("SECRET=leak\n", encoding="utf-8")
        return root

    def test_api_bundle_dir_only_accepts_folders_under_bundles(self):
        from service.jobs import JobManager

        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_repo(tmp)
            manager = JobManager()
            resolved = manager.resolve_bundle_dir("bundles/valid", root=root)
            self.assertEqual(resolved, (root / "bundles" / "valid").resolve())
            for bypass in (
                "faults",
                "eval",
                "traces",
                "tests",
                ".env",
                "bundles/../faults",
                "bundles/../eval",
                "bundles/../traces",
                "bundles/../tests",
                "bundles/../.env",
                str(root / "faults"),
                str(root / "eval"),
                str(root / "traces"),
                str(root / "tests"),
                str(root / ".env"),
            ):
                with self.subTest(bypass=bypass):
                    with self.assertRaises(ValueError):
                        manager.resolve_bundle_dir(bypass, root=root)

    def test_cli_bundle_dir_rejects_forbidden_repository_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_repo(tmp)
            for bypass in (
                "faults",
                "eval",
                "traces",
                "tests",
                ".env",
                "bundles/../faults",
                str(root / "faults"),
                str(root / "tests"),
                str(root / ".env"),
            ):
                with self.subTest(bypass=bypass):
                    stderr = io.StringIO()
                    stdout = io.StringIO()
                    with patch.dict(
                        os.environ, {"WORKSPACE_ROOT": str(root)}, clear=False
                    ):
                        with contextlib.redirect_stderr(stderr):
                            with contextlib.redirect_stdout(stdout):
                                code = cli_main(["--bundle-dir", bypass])
                    self.assertEqual(code, 2)
                    self.assertIn("ERROR", stderr.getvalue())
                    self.assertEqual(stdout.getvalue(), "")

    def test_repository_forbidden_paths_are_always_blocked(self):
        from service.jobs import JobManager

        manager = JobManager()
        for bypass in (
            "faults",
            "eval",
            "traces",
            "tests",
            ".env",
            str(ROOT / "faults"),
            str(ROOT / "eval"),
            str(ROOT / "traces"),
            str(ROOT / "tests"),
            str(ROOT / ".env"),
        ):
            with self.subTest(bypass=bypass):
                with self.assertRaises(ValueError):
                    manager.resolve_bundle_dir(bypass, root=ROOT)
                with patch.dict(os.environ, {"WORKSPACE_ROOT": str(ROOT)}, clear=False):
                    with contextlib.redirect_stderr(io.StringIO()):
                        code = cli_main(["--bundle-dir", bypass])
                self.assertEqual(code, 2)


class LiveDatabasePreflightTests(unittest.TestCase):
    def test_dotenv_example_has_placeholder_and_settings_load_dsn(self):
        example = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("AGENT_READONLY_DATABASE_URL=", example)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, ".env").write_text(
                "AGENT_READONLY_DATABASE_URL=postgresql://agent_ro:secret@example.test/db\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=False):
                for key in (
                    "AGENT_READONLY_DATABASE_URL",
                    "READONLY_DATABASE_URL",
                    "PLATFORM_READONLY_DATABASE_URL",
                    "POSTGRES_READONLY_DSN",
                ):
                    os.environ.pop(key, None)
                settings = AgentSettings.from_env(workspace_root=tmp)
                self.assertEqual(
                    settings.db_dsn, "postgresql://agent_ro:secret@example.test/db"
                )
                self.assertNotIn("secret", json.dumps(settings.public_dict()))
                self.assertNotIn("secret", repr(settings))

    def test_live_run_stops_with_clear_error_when_db_not_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {}, clear=False):
                for key in (
                    "AGENT_READONLY_DATABASE_URL",
                    "READONLY_DATABASE_URL",
                    "PLATFORM_READONLY_DATABASE_URL",
                    "POSTGRES_READONLY_DSN",
                ):
                    os.environ.pop(key, None)
                settings = AgentSettings(
                    model="fake-model",
                    workspace_root=Path(tmp),
                    platform_root=Path(tmp) / "platform",
                    runtime_repo=Path(tmp) / "runtime",
                    artifacts_dir=Path(tmp) / "artifacts",
                    db_dsn=None,
                )
                with self.assertRaises(DatabasePreflightError) as ctx:
                    IncidentAgent(settings=settings, llm=object())
                self.assertIn("AGENT_READONLY_DATABASE_URL", str(ctx.exception))
                self.assertIn("--bundle-dir", str(ctx.exception))

    def test_live_run_stops_clearly_when_db_unreachable(self):
        class FakePsycopg:
            @staticmethod
            def connect(*args, **kwargs):
                raise RuntimeError("connection refused for secret-dsn")

        with patch.dict(sys.modules, {"psycopg": FakePsycopg}):
            settings = AgentSettings(
                model="fake-model",
                db_dsn="postgresql://agent_ro:secret@example.test/db",
            )
            with self.assertRaises(DatabasePreflightError) as ctx:
                ensure_database_available(settings)
            message = str(ctx.exception)
            self.assertIn("unreachable", message)
            self.assertIn("--bundle-dir", message)
            self.assertNotIn("secret-dsn", message)
            self.assertNotIn("secret@", message)

    def test_cli_returns_clear_error_for_live_unreachable_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            incident_path = Path(tmp) / "incident.json"
            incident_path.write_text(
                json.dumps(
                    {
                        "incident_id": "INC-LIVE-1",
                        "services": ["orders"],
                        "symptom": "orders failed",
                    }
                ),
                encoding="utf-8",
            )
            env = {
                "AGENT_READONLY_DATABASE_URL": "postgresql://agent_ro:pw@127.0.0.1:1/db",
                "LLM_MODEL": "fake-model",
                "LLM_BASE_URL": "https://example.test/v1",
                "LLM_API_KEY": "test-key",
            }
            with patch.dict(os.environ, env, clear=False):
                with patch(
                    "agent.state_machine.ensure_database_available",
                    side_effect=DatabasePreflightError("read-only database is unreachable (OperationalError). Use --bundle-dir for offline runs."),
                ):
                    code = cli_main(["--incident-file", str(incident_path)])
            self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
