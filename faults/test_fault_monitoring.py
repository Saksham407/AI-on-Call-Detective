import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "faults" / "cli.py"
GROUND_TRUTH = ROOT / "eval" / "ground_truth" / "faults.yaml"
COMPOSE = ROOT / "platform" / "docker-compose.yml"

GENERIC_SIGNAL_NAMES = {
    "pipeline.job_failure",
    "pipeline.data_quality_failures",
    "pipeline.api_retry_events",
    "pipeline.ingestion_duration_ms",
    "delivery.shipment_volume",
    "delivery.on_time_rate",
    "delivery.exception_rate",
    "delivery.avg_delivery_hours",
}


def _fault_names():
    names = []
    in_faults = False
    for line in GROUND_TRUTH.read_text(encoding="utf-8").splitlines():
        if line.startswith("faults:"):
            in_faults = True
            continue
        if in_faults:
            match = re.match(r"^  ([a-z0-9_]+):\s*$", line)
            if match:
                names.append(match.group(1))
    return names


def _run_cli(*args, timeout=900):
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        cwd=str(ROOT),
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _signals():
    result = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(COMPOSE),
            "exec",
            "-T",
            "postgres",
            "psql",
            "-U",
            "platform",
            "-d",
            "logistics",
            "-tAc",
            "SELECT COALESCE(json_agg(signal ORDER BY signal->>'name'), '[]'::json) FROM ops.monitor_signals;",
        ],
        cwd=str(ROOT / "platform"),
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    if result.returncode != 0:
        raise AssertionError(f"signal query failed: {result.stderr}")
    text = result.stdout.strip()
    return json.loads(text) if text else []


class FaultMonitoringTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("docker"):
            raise unittest.SkipTest("docker CLI is not available")
        result = _run_cli("reset", timeout=900)
        if result.returncode != 0:
            raise AssertionError(f"initial reset failed: {result.stderr}\n{result.stdout}")

    def test_reset_refuses_uncommitted_platform_changes(self):
        probe = ROOT / "platform" / "_uncommitted_probe.txt"
        probe.write_text("local unfinished work\n", encoding="utf-8")
        try:
            result = _run_cli("reset", timeout=60)
            self.assertNotEqual(result.returncode, 0)
            combined = result.stdout + result.stderr
            self.assertIn("Refusing to reset", combined)
            self.assertTrue(probe.exists())
            self.assertEqual(probe.read_text(encoding="utf-8"), "local unfinished work\n")
        finally:
            if probe.exists():
                probe.unlink()

        tracked = ROOT / "platform" / "docs" / "operations_tips.md"
        original = tracked.read_text(encoding="utf-8")
        try:
            tracked.write_text(original + "\nLocal uncommitted note.\n", encoding="utf-8")
            result = _run_cli("reset", timeout=60)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Refusing to reset", result.stdout + result.stderr)
            self.assertIn("Local uncommitted note.", tracked.read_text(encoding="utf-8"))
        finally:
            tracked.write_text(original, encoding="utf-8", newline="\n")

    def test_clean_baseline_emits_zero_signals(self):
        result = _run_cli("reset", timeout=900)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(_signals(), [])

    def test_each_fault_emits_generic_monitoring_signals(self):
        names = _fault_names()
        self.assertEqual(len(names), 11)
        rows = []
        for name in names:
            injected = _run_cli("inject", name, timeout=1200)
            self.assertEqual(
                injected.returncode,
                0,
                f"inject failed for {name}: {injected.stderr}\n{injected.stdout}",
            )
            signals = _signals()
            self.assertGreaterEqual(len(signals), 1, f"no signals emitted for {name}")
            signal_names = sorted({signal["name"] for signal in signals})
            self.assertTrue(
                set(signal_names).issubset(GENERIC_SIGNAL_NAMES),
                f"unexpected signal names for {name}: {signal_names}",
            )
            blob = json.dumps(signals).lower()
            self.assertNotIn(name.lower(), blob)
            rows.append((name, signal_names, len(signals)))

            reset_result = _run_cli("reset", timeout=900)
            self.assertEqual(
                reset_result.returncode,
                0,
                f"reset failed after {name}: {reset_result.stderr}\n{reset_result.stdout}",
            )
            self.assertEqual(_signals(), [], f"baseline not clean after reset from {name}")

        for name, signal_names, count in rows:
            print(f"FAULT_SIGNAL_ROW|{name}|{', '.join(signal_names)}|{count}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
