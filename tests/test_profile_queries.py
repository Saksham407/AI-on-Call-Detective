import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import psycopg
except ImportError:
    psycopg = None

from agent.metric_signals import (
    build_volume_counts_sql,
    extract_metric_targets,
    query_dates_for_targets,
)
from agent.platform_profile import load_platform_profile


DSN_ENV_KEYS = (
    "AGENT_READONLY_DATABASE_URL",
    "READONLY_DATABASE_URL",
    "PLATFORM_READONLY_DATABASE_URL",
    "POSTGRES_READONLY_DSN",
)
DEFAULT_DSN = (
    "postgresql://agent_ro:agent_ro_fake_password_do_not_use"
    "@localhost:55432/logistics"
)


def _live_dsn():
    for key in DSN_ENV_KEYS:
        value = os.environ.get(key)
        if value:
            return value
    return DEFAULT_DSN


class LiveProfileQueriesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if psycopg is None:
            raise unittest.SkipTest("psycopg is not installed")
        cls.profile = load_platform_profile(
            explicit=ROOT / "config" / "platform_profile.yaml"
        )
        try:
            cls.conn = psycopg.connect(
                _live_dsn(),
                autocommit=True,
                connect_timeout=3,
                options="-c default_transaction_read_only=on -c statement_timeout=15000",
            )
        except Exception as exc:
            raise unittest.SkipTest(f"live database is not available: {exc}")
        cls.conn.execute("SELECT 1").fetchone()

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "conn", None) is not None:
            cls.conn.close()

    def _rows(self, sql):
        with self.conn.cursor() as cur:
            cur.execute(sql)
            columns = [item.name for item in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]

    def _live_target(self):
        columns = self.profile.get("columns.monitor_signals") or {}
        table = self.profile.identifier(self.profile.table("monitor_signals"))
        signal_col = self.profile.sql_identifier(columns.get("signal"), "signal")
        emitted_col = self.profile.sql_identifier(columns.get("emitted_at"), "emitted_at")
        id_col = self.profile.sql_identifier(columns.get("signal_id"), "signal_id")
        if table and signal_col:
            order = f" ORDER BY {emitted_col} DESC" if emitted_col else ""
            if id_col:
                order += (", " if order else " ORDER BY ") + f"{id_col} DESC"
            rows = self._rows(f"SELECT {signal_col} FROM {table}{order} LIMIT 1")
            if rows:
                value = rows[0][signal_col]
                if isinstance(value, str):
                    try:
                        value = json.loads(value)
                    except ValueError:
                        value = None
                if isinstance(value, dict):
                    targets = extract_metric_targets([value], self.profile)
                    if targets:
                        return targets[0]
        layers = self.profile.metric_layers()
        if not layers:
            self.skipTest("profile declares no metric layers")
        layer = layers[-1]
        table = self.profile.identifier(layer.get("table"))
        date_col = self.profile.sql_identifier(layer.get("date_column"))
        dim_columns = layer.get("dimensions") or {}
        dim_cols = {
            dim: self.profile.sql_identifier(dim_columns.get(dim), dim)
            for dim in self.profile.dimensions
        }
        select_cols = [date_col, *[col for col in dim_cols.values() if col]]
        sql = (
            f"SELECT {', '.join(select_cols)} FROM {table} "
            f"WHERE {date_col} IS NOT NULL ORDER BY {date_col} DESC LIMIT 1"
        )
        rows = self._rows(sql)
        if not rows:
            self.skipTest("live mart table has no rows")
        row = rows[0]
        return {
            "name": self.profile.quantity or "volume",
            "asset": table,
            "date": str(row[date_col]),
            "dimensions": {
                dim: str(row[col]) for dim, col in dim_cols.items() if col and row.get(col) is not None
            },
        }

    def test_profile_bootstrap_queries_run_against_live_database(self):
        for sql in self.profile.source_range_queries():
            rows = self._rows(" ".join(sql.split()))
            self.assertEqual(len(rows), 1)
            self.assertIn("source_rows", rows[0])
        quality_rows = self._rows(" ".join(self.profile.quality_checks_query.split()))
        self.assertGreaterEqual(len(quality_rows), 1)
        failed_rows = self._rows(" ".join(self.profile.failed_checks_query.split()))
        self.assertIsInstance(failed_rows, list)

    def test_layer_count_query_reconciles_live_slices(self):
        target = self._live_target()
        flagged, baseline = query_dates_for_targets([target])
        dates = sorted(set(flagged) | set(baseline))
        sql = build_volume_counts_sql(dates, profile=self.profile, targets=[target])
        self.assertTrue(sql)
        rows = self._rows(sql)
        self.assertTrue(rows)
        layer_names = [
            str(layer.get("name"))
            for layer in self.profile.metric_layers()
            if layer.get("name")
        ]
        dims = target["dimensions"]
        counts = {}
        for row in rows:
            day = str(row.get("summary_date"))
            layer = str(row.get("source_layer"))
            if day != target["date"]:
                continue
            if any(str(row.get(dim)) != str(dims.get(dim)) for dim in self.profile.dimensions):
                continue
            counts[layer] = int(row.get("shipment_count"))
        self.assertEqual(set(counts), set(layer_names))
        self.assertEqual(len(set(counts.values())), 1)


if __name__ == "__main__":
    unittest.main()
