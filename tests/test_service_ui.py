import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.config import AgentSettings
from service.cli import main as service_cli_main
from service.jobs import Job, JobManager
from service.signals import load_available_signals, parse_signal_payload


SIGNAL = {
    "id": "sig:external:abc123",
    "name": "orders.freshness_minutes",
    "service": "orders-pipeline",
    "asset": "marts.orders_summary",
    "timestamp": "2026-12-23T11:06:16Z",
    "value": 95.0,
    "labels": {"run_id": "run-123"},
    "attributes": {"severity": "warning", "message": "orders summary is stale"},
}


class SignalPayloadTests(unittest.TestCase):
    def test_any_signal_json_becomes_incident_context(self):
        incident = parse_signal_payload(SIGNAL)
        self.assertEqual(incident["incident_id"], "sig-sig_external_abc123")
        self.assertEqual(incident["services"], ["orders-pipeline"])
        self.assertEqual(incident["assets"], ["marts.orders_summary"])
        self.assertEqual(incident["severity"], "medium")
        self.assertEqual(incident["symptom"], "orders summary is stale")
        self.assertEqual(incident["metadata"]["run_id"], "run-123")
        self.assertEqual(incident["metadata"]["signal"]["id"], "sig:external:abc123")
        self.assertIn("window", incident)
        self.assertLess(incident["window"]["start"], incident["window"]["end"])

    def test_wrappers_lists_and_jsonl_are_accepted(self):
        for payload in (
            {"signal": SIGNAL},
            {"signals": [SIGNAL]},
            {"alerts": [SIGNAL]},
            [SIGNAL],
            json.dumps(SIGNAL) + "\n" + json.dumps({**SIGNAL, "id": "sig:external:second"}),
        ):
            with self.subTest(payload=type(payload).__name__):
                incident = parse_signal_payload(payload)
                self.assertEqual(incident["services"], ["orders-pipeline"])
                self.assertEqual(incident["metadata"]["signal_name"], SIGNAL["name"])

    def test_minimal_signal_gets_defaults_and_derived_id(self):
        incident = parse_signal_payload(
            {
                "name": "custom.alert",
                "service": "svc",
                "timestamp": "2026-12-23T11:06:16Z",
                "message": "custom symptom",
                "severity": "critical",
            }
        )
        signal = incident["metadata"]["signal"]
        self.assertTrue(signal["id"].startswith("sig:external:"))
        self.assertEqual(incident["symptom"], "custom symptom")
        self.assertEqual(incident["severity"], "critical")
        self.assertEqual(signal["attributes"]["severity"], "critical")

    def test_incident_context_is_passed_through(self):
        incident = {
            "incident_id": "INC-1",
            "services": ["orders"],
            "assets": ["marts.orders"],
            "symptom": "load failed",
            "window": {"start": "2026-12-23T00:00:00Z", "end": "2026-12-23T01:00:00Z"},
        }
        self.assertEqual(parse_signal_payload(incident), incident)

    def test_available_signals_include_artifacts_and_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "platform" / "artifacts").mkdir(parents=True)
            (root / "platform" / "artifacts" / "signals.jsonl").write_text(
                json.dumps(SIGNAL) + "\n", encoding="utf-8"
            )
            (root / "examples" / "signals").mkdir(parents=True)
            (root / "examples" / "signals" / "sample.json").write_text(
                json.dumps({**SIGNAL, "id": "sig:sample:1"}), encoding="utf-8"
            )
            with patch.dict(
                os.environ,
                {
                    "WORKSPACE_ROOT": str(root),
                    "AGENT_READONLY_DATABASE_URL": "",
                    "READONLY_DATABASE_URL": "",
                    "PLATFORM_READONLY_DATABASE_URL": "",
                    "POSTGRES_READONLY_DSN": "",
                },
                clear=False,
            ):
                data = load_available_signals(workspace_root=root, dsn="")
            self.assertEqual(len(data["signals"]), 1)
            self.assertEqual(data["signals"][0]["source"], "artifacts")
            self.assertEqual(len(data["samples"]), 1)
            self.assertEqual(data["samples"][0]["source"], "sample")


class ServiceCliTests(unittest.TestCase):
    def test_cli_accepts_signal_file_and_prints_incident(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signal.json"
            path.write_text(json.dumps(SIGNAL), encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = service_cli_main(["--signal-file", str(path), "--print-incident"])
            self.assertEqual(code, 0)
            incident = json.loads(output.getvalue())
            self.assertEqual(incident["services"], ["orders-pipeline"])
            self.assertEqual(incident["metadata"]["signal_id"], "sig:external:abc123")

    def test_cli_accepts_inline_signal_json(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = service_cli_main(["--signal-json", json.dumps(SIGNAL), "--print-incident"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["symptom"], "orders summary is stale")


class FakeTrace:
    def __init__(self, trace_id="trc-test"):
        self.trace_id = trace_id
        self.events = []


class FakeState:
    value = "DIAGNOSE"


class FakeEvent:
    def __init__(self, seq=0):
        self.seq = seq

    def model_dump(self, mode="json"):
        return {
            "seq": self.seq,
            "step": "GATHER",
            "status": "ok",
            "decision_summary": "collected evidence",
            "attributes": {
                "lineage": {
                    "available": True,
                    "seeds": ["marts.orders_summary"],
                    "nodes": [
                        {
                            "name": "marts.orders_summary",
                            "depth": 0,
                            "layer": "mart",
                            "upstream": ["staging.stg_orders"],
                        }
                    ],
                    "edges": [{"from": "marts.orders_summary", "to": "staging.stg_orders"}],
                    "upstream_order": ["marts.orders_summary", "staging.stg_orders"],
                }
            },
            "evidence": {"id": "ev:logs:1", "big": True},
            "settings": {"secret": "never-exposed"},
        }


class FakeHypothesis:
    def model_dump(self, mode="json"):
        return {
            "id": "hyp-1",
            "statement": "stale orders data",
            "failure_domain": "data_pipeline",
            "component": "orders-pipeline",
            "status": "supported",
            "score": 0.8,
            "supporting_evidence_ids": ["ev:logs:1"],
            "contradicting_evidence_ids": [],
        }


class FakeDiagnosis:
    def __init__(self):
        self.evidence = [
            {
                "id": "ev:logs:1",
                "source": "logs",
                "arguments": {},
                "timestamp": "2026-12-23T11:06:16Z",
                "masked_content": {"records": []},
            }
        ]
        self.verdict = SimpleNamespace(value="confirmed")
        self.failure_domain = SimpleNamespace(value="data_pipeline")
        self.severity = SimpleNamespace(value="high")
        self.confidence = SimpleNamespace(level=SimpleNamespace(value="high"))

    def model_dump(self, mode="json"):
        return {
            "verdict": "confirmed",
            "failure_domain": "data_pipeline",
            "severity": "high",
            "confidence": {"level": "high", "score": 0.9, "reasons": ["ev:logs:1"]},
            "evidence": self.evidence,
        }


class FakeResult:
    def __init__(self):
        self.trace_id = "trc-test"
        self.trace_events = [FakeEvent(0)]
        self.hypotheses = [FakeHypothesis()]
        self.diagnosis = FakeDiagnosis()
        self.tool_calls = 2
        self.tokens_used = 50
        self.tokens_by_step = {"GATHER": 50}
        self.stopped_reason = "hypotheses_separated"


class FakeAgent:
    def __init__(self, settings=None, trace_path=None, record_responses_path=None, bundle_dir=None):
        self.settings = settings
        self.trace = FakeTrace()
        self.state = FakeState()
        self.hypotheses = []
        self.evidence_store = {
            "ev:logs:1": {
                "id": "ev:logs:1",
                "source": "logs",
                "arguments": {},
                "timestamp": "2026-12-23T11:06:16Z",
                "masked_content": {"records": []},
            }
        }
        self.evidence_order = ["ev:logs:1"]
        self.tool_calls = 0
        self.tokens_used = 0
        self.stopped_reason = ""
        self.trace_path = trace_path

    def run(self, incident):
        self.hypotheses = [FakeHypothesis()]
        return FakeResult()

    def _tokens_by_step(self):
        return {"GATHER": 50}


class JobSnapshotTests(unittest.TestCase):
    def test_job_snapshot_streams_events_hypotheses_evidence_and_lineage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            incident = parse_signal_payload(SIGNAL)
            job = Job("job-test", incident, [incident["metadata"]["signal"]], root=root)
            job.status = "running"
            job.agent = FakeAgent()
            job.agent.hypotheses = [FakeHypothesis()]
            job.agent.trace.events = [FakeEvent(0)]
            snapshot = job.snapshot()
            self.assertEqual(snapshot["status"], "running")
            self.assertEqual(snapshot["hypotheses"][0]["status"], "supported")
            self.assertEqual(snapshot["evidence"][0]["id"], "ev:logs:1")
            self.assertNotIn("evidence", snapshot["trace_events"][0])
            self.assertNotIn("settings", snapshot["trace_events"][0])
            self.assertEqual(snapshot["lineage"]["seeds"], ["marts.orders_summary"])
            self.assertEqual(snapshot["lineage"]["edges"][0]["to"], "staging.stg_orders")

    def test_job_manager_completes_job_and_writes_diagnosis(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "platform" / "docs").mkdir(parents=True)
            (root / "platform" / "docs" / "lineage.yaml").write_text(
                "sources: []\ndatasets:\n  - name: marts.orders_summary\n    layer: mart\n    upstream: []\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"WORKSPACE_ROOT": str(root)}, clear=False):
                with patch(
                    "service.jobs.AgentSettings.from_env",
                    return_value=AgentSettings(model="fake-model", workspace_root=root),
                ):
                    with patch("service.jobs.IncidentAgent", FakeAgent):
                        manager = JobManager()
                        job = manager.submit(SIGNAL)
                        import time

                        deadline = time.time() + 5
                        while job.status in ("queued", "running") and time.time() < deadline:
                            time.sleep(0.02)
                        snapshot = manager.snapshot(job.id)
                        self.assertEqual(snapshot["status"], "completed")
                        self.assertEqual(snapshot["diagnosis"]["verdict"], "confirmed")
                        self.assertTrue(job.diagnosis_path.is_file())
                        self.assertTrue(job.incident_path.is_file())
                        self.assertEqual(manager.list()[0]["job_id"], job.id)


if __name__ == "__main__":
    unittest.main()
