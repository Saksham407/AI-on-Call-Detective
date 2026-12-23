import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from connectors import (
    ConfigConnector,
    ConnectorContext,
    Evidence,
    LineageConnector,
    LogsConnector,
    PastIncidentsConnector,
    SchemaConnector,
    SqlSelectConnector,
    UnsafeQueryError,
    list_connectors,
)
from safety.paths import PathAccessError, PathTraversalError


PLANTED = {
    "secret": "carrier_api_fake_plantedsecret123456",
    "email": "planted.person@example.test",
    "phone": "+1-555-867-5309",
    "name": "Alice Johnson",
}


def make_context(root, db=None):
    workspace = Path(root)
    return ConnectorContext(
        workspace_root=workspace,
        platform_root=workspace / "platform",
        runtime_repo=workspace / "runtime" / "platform-repo",
        artifacts_dir=workspace / "platform" / "artifacts",
        dsn=None,
        db=db,
        timeout_ms=2000,
        max_rows=50,
    )


def assert_no_planted(testcase, rendered):
    for value in PLANTED.values():
        testcase.assertNotIn(value, rendered)


class ConnectorInterfaceTests(unittest.TestCase):
    def test_all_connectors_expose_common_interface(self):
        expected = {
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
        }
        descriptors = list_connectors()
        names = {item["name"] for item in descriptors}
        self.assertEqual(names, expected)
        for item in descriptors:
            self.assertTrue(item["description"])
            self.assertEqual(item["argument_schema"]["type"], "object")
            self.assertIn("properties", item["argument_schema"])


class FileConnectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.platform = self.root / "platform"
        for relative in (
            "config",
            "docs/incidents",
            "artifacts/raw",
            "warehouse/sql",
        ):
            (self.platform / relative).mkdir(parents=True, exist_ok=True)
        self.faults = self.root / "faults"
        self.eval = self.root / "eval" / "ground_truth"
        self.tests = self.root / "tests"
        self.runtime = self.root / "runtime"
        for directory in (self.faults, self.eval, self.tests, self.runtime):
            directory.mkdir(parents=True, exist_ok=True)
        (self.faults / "secret.txt").write_text("FAULT_HARNESS_SECRET", encoding="utf-8")
        (self.eval / "faults.yaml").write_text("GROUND_TRUTH_SECRET", encoding="utf-8")
        (self.tests / "test_hidden.py").write_text("TEST_FILE_SECRET", encoding="utf-8")
        (self.runtime / "fault_hashes.json").write_text("HASH_RECORD_SECRET", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_config_evidence_is_masked_untrusted_and_stable(self):
        (self.platform / "config" / "app.yaml").write_text(
            "\n".join(
                [
                    f"carrier_api_token: {PLANTED['secret']}",
                    f"customer_email: {PLANTED['email']}",
                    f"customer_phone: \"{PLANTED['phone']}\"",
                    f"customer_name: \"{PLANTED['name']}\"",
                ]
            ),
            encoding="utf-8",
        )
        connector = ConfigConnector(context=make_context(self.root))
        first = connector.run(name="app.yaml")
        second = connector.run({"name": "app.yaml"})
        self.assertIsInstance(first, Evidence)
        self.assertEqual(first.source, "config")
        self.assertTrue(first.id.startswith("ev:config:"))
        self.assertEqual(len(first.sha256), 64)
        self.assertEqual(first.id, second.id)
        self.assertEqual(first.sha256, second.sha256)
        self.assertTrue(first.content["untrusted"])
        self.assertEqual(first.content["trust"], "untrusted")
        rendered = json.dumps(first.to_dict())
        assert_no_planted(self, rendered)
        self.assertIn("[REDACTED_SECRET]", rendered)

    def test_logs_masks_planted_values(self):
        (self.platform / "artifacts" / "raw" / "app.log").write_text(
            f"login name={PLANTED['name']} email={PLANTED['email']} "
            f"phone={PLANTED['phone']} token={PLANTED['secret']}\n",
            encoding="utf-8",
        )
        connector = LogsConnector(context=make_context(self.root))
        evidence = connector.run(path="raw/app.log")
        rendered = json.dumps(evidence.to_dict())
        assert_no_planted(self, rendered)

    def test_past_incidents_masks_and_blocks_traversal(self):
        (self.platform / "docs" / "incidents" / "INC-1.md").write_text(
            f"# INC-1\nContact {PLANTED['name']} {PLANTED['email']} {PLANTED['secret']}\n",
            encoding="utf-8",
        )
        connector = PastIncidentsConnector(context=make_context(self.root))
        evidence = connector.run(incident_id="INC-1")
        rendered = json.dumps(evidence.to_dict())
        assert_no_planted(self, rendered)
        with self.assertRaises(PathTraversalError):
            connector.run(incident_id="../faults/secret")
        with self.assertRaises(PathTraversalError):
            connector.run(path="../../tests/test_hidden.py")
        with self.assertRaises(PathAccessError):
            connector.run(path=str(self.faults / "secret.txt"))

    def test_lineage_only_reads_lineage_file_and_masks(self):
        (self.platform / "docs" / "lineage.yaml").write_text(
            f"datasets:\n  - name: raw.shipments\n    owner: {PLANTED['name']}\n"
            f"    token: {PLANTED['secret']}\n",
            encoding="utf-8",
        )
        connector = LineageConnector(context=make_context(self.root))
        evidence = connector.run()
        rendered = json.dumps(evidence.to_dict())
        assert_no_planted(self, rendered)
        with self.assertRaises(PathTraversalError):
            connector.run(path="../faults/secret.txt")
        with self.assertRaises(PathAccessError):
            connector.run(path="other.md")

    def test_schema_fallback_reads_schema_ddl(self):
        (self.platform / "warehouse" / "sql" / "00_schema.sql").write_text(
            "CREATE TABLE raw.shipments (shipment_id text PRIMARY KEY, carrier text);\n",
            encoding="utf-8",
        )
        connector = SchemaConnector(context=make_context(self.root))
        evidence = connector.run(source="file")
        rendered = json.dumps(evidence.to_dict())
        self.assertIn("raw", rendered)
        self.assertIn("shipments", rendered)

    def test_connectors_cannot_read_faults_eval_tests_or_hash_records(self):
        context = make_context(self.root)
        attempts = [
            lambda: ConfigConnector(context=context).run(path="../faults/secret.txt"),
            lambda: ConfigConnector(context=context).run(path="../eval/ground_truth/faults.yaml"),
            lambda: ConfigConnector(context=context).run(path="../tests/test_hidden.py"),
            lambda: ConfigConnector(context=context).run(path="../runtime/fault_hashes.json"),
            lambda: ConfigConnector(context=context).run(path=str(self.faults / "secret.txt")),
            lambda: ConfigConnector(context=context).run(path=str(self.eval / "faults.yaml")),
            lambda: ConfigConnector(context=context).run(path=str(self.tests / "test_hidden.py")),
            lambda: LogsConnector(context=context).run(path="../faults/secret.txt"),
            lambda: LogsConnector(context=context).run(path=str(self.faults / "secret.txt")),
            lambda: PastIncidentsConnector(context=context).run(
                path="../../faults/secret.txt"
            ),
            lambda: PastIncidentsConnector(context=context).run(
                path=str(self.faults / "secret.txt")
            ),
            lambda: LineageConnector(context=context).run(path="../faults/secret.txt"),
        ]
        for attempt in attempts:
            with self.subTest(attempt=attempt):
                with self.assertRaises((PathTraversalError, PathAccessError)):
                    attempt()

    def test_real_repository_forbidden_paths_are_blocked(self):
        connector = ConfigConnector()
        for path in (
            "../faults/README.md",
            "../eval/ground_truth/faults.yaml",
            "../tests/test_connectors.py",
            "../faults/fault_hashes.json",
            "../runtime/fault_hashes.json",
        ):
            with self.subTest(path=path):
                with self.assertRaises((PathTraversalError, PathAccessError)):
                    connector.run(path=path)
        with self.assertRaises((PathTraversalError, PathAccessError)):
            PastIncidentsConnector().run(path="../../tests/test_connectors.py")
        with self.assertRaises((PathTraversalError, PathAccessError)):
            LogsConnector().run(path="../tests/test_connectors.py")


class LogsConnectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "platform" / "artifacts").mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("ATTACH DATABASE ':memory:' AS ops")
        self.conn.execute(
            "CREATE TABLE ops.pipeline_logs ("
            "id INTEGER, run_id TEXT, ts TEXT, level TEXT, service TEXT, "
            "event TEXT, message TEXT, context TEXT)"
        )
        self.conn.executemany(
            "INSERT INTO ops.pipeline_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "run-1", "2026-01-01T00:00:01Z", "INFO", "ingestion", "started", "starting", "{}"),
                (2, "run-1", "2026-01-01T00:00:02Z", "ERROR", "ingestion", "failed", "failed: gate", "{}"),
                (3, "run-1", "2026-01-01T02:00:00Z", "INFO", "ingestion", "late", "outside window", "{}"),
                (4, "run-2", "2026-01-01T00:00:03Z", "INFO", "monitor", "other", "other run", "{}"),
            ],
        )
        self.conn.commit()
        self.context = make_context(self.root, db=self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_logs_relaxes_service_filter_when_exact_service_has_no_rows(self):
        connector = LogsConnector(context=self.context)
        evidence = connector.run(
            run_id="run-1",
            service="logistics-pipeline",
            since="2026-01-01T00:00:00Z",
            until="2026-01-01T00:01:00Z",
            limit=10,
        )
        data = evidence.masked_content
        self.assertEqual(data["row_count"], 2)
        self.assertTrue(data["service_filter_relaxed"])
        self.assertEqual(data["requested_service"], "logistics-pipeline")
        self.assertEqual(data["services_returned"], ["ingestion"])
        self.assertEqual(
            {item["event"] for item in data["records"]}, {"started", "failed"}
        )

    def test_logs_keeps_exact_service_filter_when_it_matches(self):
        connector = LogsConnector(context=self.context)
        evidence = connector.run(
            run_id="run-1",
            service="ingestion",
            since="2026-01-01T00:00:00Z",
            until="2026-01-01T00:01:00Z",
            limit=10,
        )
        data = evidence.masked_content
        self.assertEqual(data["row_count"], 2)
        self.assertFalse(data["service_filter_relaxed"])


class SqlSelectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "platform" / "config").mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(
            "CREATE TABLE records (id INTEGER, name TEXT, email TEXT, phone TEXT, token TEXT)"
        )
        self.conn.executemany(
            "INSERT INTO records VALUES (?, ?, ?, ?, ?)",
            [
                (index, PLANTED["name"], PLANTED["email"], PLANTED["phone"], PLANTED["secret"])
                for index in range(10)
            ],
        )
        self.conn.commit()
        self.context = make_context(self.root, db=self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_select_returns_masked_untrusted_evidence_with_limit(self):
        connector = SqlSelectConnector(context=self.context)
        evidence = connector.run(sql="SELECT id, name, email, phone, token FROM records", limit=3)
        rendered = json.dumps(evidence.to_dict())
        assert_no_planted(self, rendered)
        self.assertTrue(evidence.content["untrusted"])
        data = evidence.masked_content
        self.assertEqual(data["row_count"], 3)
        self.assertTrue(data["truncated"])
        self.assertEqual(len(data["rows"]), 3)

    def test_write_and_stacked_queries_fail(self):
        connector = SqlSelectConnector(context=self.context)
        bad = [
            "INSERT INTO records VALUES (99, 'x', 'x', 'x', 'x')",
            "UPDATE records SET name = 'changed'",
            "DELETE FROM records",
            "DROP TABLE records",
            "SELECT 1; DROP TABLE records",
            "SELECT 1; SELECT 2",
            "SELECT * FROM records; INSERT INTO records VALUES (99, 'x', 'x', 'x', 'x')",
            "WITH x AS (DELETE FROM records RETURNING *) SELECT * FROM x",
            "SELECT * INTO backup FROM records",
            "SELECT pg_read_file('/etc/passwd')",
        ]
        for sql in bad:
            with self.subTest(sql=sql):
                with self.assertRaises(UnsafeQueryError):
                    connector.run(sql=sql)

    def test_sqlite_session_is_left_read_only(self):
        connector = SqlSelectConnector(context=self.context)
        connector.run(sql="SELECT 1 AS one")
        with self.assertRaises(sqlite3.OperationalError):
            self.conn.execute("INSERT INTO records VALUES (100, 'x', 'x', 'x', 'x')")

    def test_missing_or_unknown_arguments_fail(self):
        connector = SqlSelectConnector(context=self.context)
        with self.assertRaises(ValueError):
            connector.run()
        with self.assertRaises(ValueError):
            connector.run(sql="SELECT 1", unknown=True)


if __name__ == "__main__":
    unittest.main()
