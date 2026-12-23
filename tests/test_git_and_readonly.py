import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from connectors import (
    ConnectorContext,
    GitDiffConnector,
    GitHistoryConnector,
    list_connectors,
)
from safety.paths import PathAccessError, PathTraversalError


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


@unittest.skipUnless(shutil.which("git"), "git is required")
class GitConnectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.platform = self.root / "platform"
        (self.platform / "artifacts").mkdir(parents=True, exist_ok=True)
        self.repo = self.root / "runtime" / "platform-repo"
        self.repo.mkdir(parents=True, exist_ok=True)
        git(self.repo, "init", "-b", "main")
        git(self.repo, "config", "user.name", "Alice Johnson")
        git(self.repo, "config", "user.email", "alice.johnson@example.test")
        (self.repo / "config").mkdir(parents=True, exist_ok=True)
        (self.repo / "tests").mkdir(parents=True, exist_ok=True)
        (self.repo / "config" / "ok.txt").write_text("SAFE_CHANGE\n", encoding="utf-8")
        (self.repo / "tests" / "test_secret.py").write_text(
            "TEST_FILE_SECRET = 'carrier_api_fake_gitsecret123456'\n", encoding="utf-8"
        )
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "Change platform config")
        self.context = ConnectorContext(
            workspace_root=self.root,
            platform_root=self.platform,
            runtime_repo=self.repo,
            artifacts_dir=self.platform / "artifacts",
            dsn=None,
            db=None,
            timeout_ms=5000,
            max_rows=50,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_git_history_masks_identity_and_blocks_forbidden_paths(self):
        connector = GitHistoryConnector(context=self.context)
        evidence = connector.run(limit=5)
        rendered = json.dumps(evidence.to_dict())
        self.assertIn("Change platform config", rendered)
        self.assertNotIn("Alice Johnson", rendered)
        self.assertNotIn("alice.johnson@example.test", rendered)
        with self.assertRaises(PathAccessError):
            connector.run(path="tests/test_secret.py")
        with self.assertRaises(PathTraversalError):
            connector.run(path="../faults/README.md")
        with self.assertRaises(PathAccessError):
            connector.run(repo=str(ROOT))

    def test_git_history_normalizes_commit_dates_to_utc(self):
        (self.repo / "config" / "tz.txt").write_text("offset\n", encoding="utf-8")
        git(self.repo, "add", ".")
        env = {
            **__import__("os").environ,
            "GIT_AUTHOR_DATE": "2026-12-23T10:56:00+05:30",
            "GIT_COMMITTER_DATE": "2026-12-23T10:56:00+05:30",
        }
        subprocess.run(
            [
                "git",
                "-C",
                str(self.repo),
                "commit",
                "-m",
                "Offset commit",
            ],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        history = GitHistoryConnector(context=self.context).run(limit=1)
        record = history.masked_content["records"][0]
        self.assertEqual(record["date"], "2026-12-23T05:26:00Z")
        diff = GitDiffConnector(context=self.context).run(commit="HEAD")
        self.assertEqual(diff.masked_content["commit_date_utc"], "2026-12-23T05:26:00Z")

    def test_git_diff_filters_forbidden_test_files_and_masks_secrets(self):
        connector = GitDiffConnector(context=self.context)
        evidence = connector.run(commit="HEAD")
        rendered = json.dumps(evidence.to_dict())
        self.assertIn("SAFE_CHANGE", rendered)
        self.assertNotIn("TEST_FILE_SECRET", rendered)
        self.assertNotIn("carrier_api_fake_gitsecret123456", rendered)
        self.assertNotIn("Alice Johnson", rendered)
        with self.assertRaises(PathAccessError):
            connector.run(commit="HEAD", path="tests/test_secret.py")
        with self.assertRaises(PathTraversalError):
            connector.run(commit="HEAD", path="../faults/README.md")

    def test_git_diff_explicit_forbidden_path_is_blocked_before_git(self):
        connector = GitDiffConnector(context=self.context)
        for path in (
            "tests/test_secret.py",
            "faults/secret.txt",
            "eval/ground_truth/faults.yaml",
            "runtime/fault_hashes.json",
        ):
            with self.subTest(path=path):
                with self.assertRaises((PathAccessError, PathTraversalError)):
                    connector.run(commit="HEAD", path=path)


class ReadOnlyGuardTests(unittest.TestCase):
    def test_readonly_role_sql_is_select_only_and_read_only(self):
        for path in (
            ROOT / "connectors" / "readonly_role.sql",
            ROOT / "platform" / "warehouse" / "init" / "10_agent_readonly_role.sql",
        ):
            text = path.read_text(encoding="utf-8")
            self.assertIn("CREATE ROLE agent_ro", text)
            self.assertIn("GRANT SELECT ON ALL TABLES", text)
            self.assertIn("ALTER ROLE agent_ro SET default_transaction_read_only = on", text)
            self.assertIn("REVOKE INSERT, UPDATE, DELETE, TRUNCATE", text)
            for forbidden in (
                "GRANT INSERT",
                "GRANT UPDATE",
                "GRANT DELETE",
                "GRANT TRUNCATE",
                "GRANT ALL",
                "GRANT CREATE",
            ):
                self.assertNotIn(forbidden, text)

    def test_compose_uses_readonly_volume_mounts(self):
        import yaml

        text = (ROOT / "platform" / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("..:/workspace:ro", text)
        self.assertIn("./warehouse/init:/docker-entrypoint-initdb.d:ro", text)
        self.assertIn("AGENT_READONLY_DATABASE_URL", text)
        agent = yaml.safe_load(text)["services"]["agent"]
        self.assertEqual(agent["build"]["dockerfile"], "agent/Dockerfile")
        self.assertTrue(agent["read_only"])
        self.assertEqual(str(agent["user"]), "10001:10001")
        self.assertIn("ALL", agent["cap_drop"])
        self.assertTrue(
            any("no-new-privileges" in item for item in agent["security_opt"])
        )
        self.assertTrue(agent["volumes"])
        for mount in agent["volumes"]:
            self.assertTrue(str(mount).endswith(":ro"), mount)
        env = agent["environment"]
        self.assertIn("AGENT_READONLY_DATABASE_URL", env)
        allowed = {
            "WORKSPACE_ROOT",
            "PLATFORM_ROOT",
            "RUNTIME_REPO",
            "ARTIFACTS_DIR",
            "AGENT_READONLY_DATABASE_URL",
            "LLM_MODEL",
            "LLM_BASE_URL",
            "LLM_API_KEY",
        }
        self.assertTrue(set(env).issubset(allowed), set(env) - allowed)
        for forbidden in (
            "CARRIER_API_TOKEN",
            "POSTGRES_PASSWORD",
            "DATABASE_URL",
            "ADMIN_DATABASE_URL",
            "PLATFORM_ADMIN_DATABASE_URL",
            "WEBHOOK_SIGNING_SECRET",
            "INGESTION_DB_PASSWORD",
        ):
            self.assertNotIn(forbidden, env)
        dockerfile = (ROOT / "platform" / "agent" / "Dockerfile").read_text(
            encoding="utf-8"
        )
        self.assertIn("USER 10001:10001", dockerfile)
        self.assertIn("PYTHONPATH=/workspace", dockerfile)
        self.assertNotIn("ADMIN_DATABASE_URL", dockerfile)
        self.assertNotIn("CARRIER_API_TOKEN", dockerfile)

    def test_agent_api_compose_is_hardened_and_isolates_writable_output(self):
        import yaml

        compose = yaml.safe_load(
            (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        )
        api = compose["services"]["agent-api"]
        self.assertTrue(api["read_only"])
        self.assertEqual(str(api["user"]), "10001:10001")
        self.assertTrue(api["init"])
        self.assertIn("ALL", api["cap_drop"])
        self.assertTrue(
            any("no-new-privileges" in item for item in api["security_opt"])
        )
        self.assertTrue(api["tmpfs"])
        dockerfile = (ROOT / "service" / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("USER 10001:10001", dockerfile)
        mounts = [str(mount) for mount in api["volumes"]]
        self.assertTrue(any(mount.endswith(":/workspace:ro") for mount in mounts))
        output_mounts = [
            mount for mount in mounts if "/workspace/runtime/agent_runs" in mount
        ]
        self.assertEqual(len(output_mounts), 1)
        self.assertFalse(output_mounts[0].endswith(":ro"), output_mounts[0])
        for mount in mounts:
            if ":/workspace/runtime/agent_runs" in mount:
                continue
            self.assertFalse(mount.endswith(":/workspace/runtime"), mount)
            self.assertTrue(mount.endswith(":ro"), mount)
        self.assertFalse(
            any("fault_state" in mount and not mount.endswith(":ro") for mount in mounts)
        )

    def test_connector_registry_has_all_required_connectors(self):
        names = {item["name"] for item in list_connectors()}
        self.assertEqual(
            names,
            {
                "logs",
                "run_history",
                "metrics",
                "sql_select",
                "schema",
                "git_history",
                "git_diff",
                "config",
                "lineage",
                "service_health",
                "past_incidents",
                "permissions",
            },
        )


if __name__ == "__main__":
    unittest.main()
