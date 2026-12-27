import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ui.console_server import ConsoleServer  # noqa: E402


class ConsoleServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp.name)
        self.replay_root = self.workspace / "runtime" / "agent_runs"
        self.job_dir = self.replay_root / "job-test-1"
        (self.job_dir / "approval_packages" / "v1").mkdir(parents=True)
        self._write_job_files()
        self._old_replay_env = None
        import os

        self._old_replay_env = os.environ.pop("CONSOLE_REPLAY_DIR", None)
        self.server = ConsoleServer(
            ("127.0.0.1", 0),
            api_url="http://127.0.0.1:1",
            workspace_root=self.workspace,
            static_dir=ROOT / "ui" / "console",
            tokens_path=ROOT / "tokens.css",
            fonts_dir=ROOT / "fonts",
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        import os

        if self._old_replay_env is not None:
            os.environ["CONSOLE_REPLAY_DIR"] = self._old_replay_env
        self.temp.cleanup()

    def _write_job_files(self):
        incident = {
            "incident_id": "inc-test-1",
            "symptom": "A test symptom occurred.",
            "severity": "high",
            "services": ["test-service"],
            "assets": ["marts.test_summary"],
            "window": {
                "start": "2026-01-01T00:00:00Z",
                "end": "2026-01-01T00:10:00Z",
            },
            "metadata": {"signals": [{"name": "test.signal"}]},
        }
        diagnosis = {
            "incident_id": "inc-test-1",
            "verdict": "confirmed",
            "severity": "high",
            "failure_domain": "application_code",
            "trace_id": "trc-test-1",
            "confidence": {
                "level": "high",
                "score": 0.9,
                "reasons": ["Direct evidence exists (ev:sql_select:abc)."],
            },
            "root_cause": {
                "summary": "A test root cause summary.",
                "component": "marts.test_summary",
                "mechanism": "A test mechanism.",
                "trigger": "deploy",
                "onset_at": "2026-01-01T00:01:00Z",
                "evidence_ids": ["ev:sql_select:abc"],
            },
            "causal_chain": [
                {
                    "step": 1,
                    "claim": "The test change caused the failure.",
                    "component": "marts.test_summary",
                    "mechanism": "Test mechanism",
                    "at": "2026-01-01T00:01:00Z",
                    "evidence_ids": ["ev:sql_select:abc"],
                    "evidence_quote": "abc",
                }
            ],
            "timeline": [],
            "rejected_hypotheses": [
                {
                    "hypothesis_id": "hyp-other",
                    "statement": "Another cause was responsible.",
                    "component": "other.component",
                    "failure_domain": "data_pipeline",
                    "reason_rejected": "The evidence contradicts it.",
                    "contradicting_evidence_ids": ["ev:config:def"],
                    "score_at_rejection": 0.1,
                }
            ],
            "evidence": [
                {
                    "id": "ev:sql_select:abc",
                    "source": "sql_select",
                    "arguments": {"sql": "select 1"},
                    "timestamp": "2026-01-01T00:02:00Z",
                    "sha256": "abc",
                    "injection_flags": [],
                    "masked_content": {"rows": [[1]]},
                },
                {
                    "id": "ev:config:def",
                    "source": "config",
                    "arguments": {},
                    "timestamp": "2026-01-01T00:02:01Z",
                    "sha256": "def",
                    "injection_flags": ["prompt_injection"],
                    "masked_content": {"value": "x"},
                },
            ],
            "recommendations": [],
            "missing_evidence": [],
            "metadata": {"tool_calls": 2, "tokens_used": 100},
        }
        package = {
            "package_id": "pkg-job-test-1",
            "package_version": 1,
            "package_hash": "hash1",
            "package_sha256": "hash1",
            "applied": False,
            "executed": False,
            "rejected_causes": [],
            "options": [
                {
                    "id": "opt-1",
                    "title": "Fix the test setting",
                    "type": "config",
                    "target_file": "config/test.yaml",
                    "target_setting": "quality.test",
                    "why": "Because the test root cause says so.",
                    "diff": "NOT APPLIED\n--- a/config/test.yaml\n+++ b/config/test.yaml\n@@ -1 +1 @@\n-old\n+new\n",
                    "diff_label": "NOT APPLIED",
                    "diff_withheld": False,
                    "risks": ["A test risk."],
                    "validation_steps": ["A test validation."],
                    "rollback_steps": ["A test rollback."],
                    "impacted_components": ["marts.test_summary"],
                    "evidence_ids": ["ev:config:def"],
                    "citations": [
                        {
                            "claim": "A test citation.",
                            "evidence_ids": ["ev:config:def"],
                            "field": "why",
                        }
                    ],
                    "applied": False,
                }
            ],
            "summary": {"what_broke": "A test symptom."},
        }
        (self.job_dir / "incident.json").write_text(json.dumps(incident), encoding="utf-8")
        (self.job_dir / "diagnosis.json").write_text(json.dumps(diagnosis), encoding="utf-8")
        trace_events = [
            {
                "seq": 0,
                "step": "GATHER",
                "state": "GATHER",
                "status": "ok",
                "timestamp": "2026-01-01T00:02:00Z",
                "decision_summary": "Gathered evidence",
                "evidence_id": "ev:sql_select:abc",
                "evidence_ids": ["ev:sql_select:abc"],
                "settings": {"api_key": "should-not-leak"},
                "evidence": {"content": "untrusted raw"},
                "attributes": {
                    "lineage": {
                        "available": True,
                        "nodes": [
                            {"name": "marts.test_summary", "layer": "mart", "depth": 0, "upstream": ["raw.test"]}
                        ],
                        "edges": [{"from": "marts.test_summary", "to": "raw.test"}],
                        "seeds": ["marts.test_summary"],
                        "upstream_order": ["marts.test_summary"],
                    }
                },
            },
            {
                "seq": 1,
                "step": "DIAGNOSE",
                "state": "DIAGNOSE",
                "status": "ok",
                "timestamp": "2026-01-01T00:02:05Z",
                "decision_summary": "Diagnosis complete",
            },
        ]
        (self.job_dir / "trace.jsonl").write_text(
            "\n".join(json.dumps(item) for item in trace_events) + "\n", encoding="utf-8"
        )
        (self.job_dir / "approval_packages" / "v1" / "package.json").write_text(
            json.dumps(package), encoding="utf-8"
        )

    def request(self, method, path, payload=None, headers=None):
        data = None
        request_headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        request_headers.update(headers or {})
        request = urllib.request.Request(
            self.base + path, data=data, headers=request_headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    def json_request(self, method, path, payload=None):
        status, headers, raw = self.request(method, path, payload)
        return status, headers, json.loads(raw.decode("utf-8"))

    def test_static_console_and_tokens_served_safely(self):
        status, headers, raw = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        html = raw.decode("utf-8")
        self.assertIn("Incident Agent", html)
        self.assertIn("incident inbox", html.lower())
        self.assertIn("Content-Security-Policy", headers)
        status, _headers, raw = self.request("GET", "/assets/tokens.css")
        self.assertEqual(status, 200)
        self.assertIn(b"--color-bg", raw)
        self.assertIn(b"--color-accent", raw)
        status, _headers, raw = self.request("GET", "/assets/console.js")
        self.assertEqual(status, 200)
        js = raw.decode("utf-8")
        for dangerous in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(dangerous, js)
        self.assertIn("textContent", js)
        status, _headers, raw = self.request("GET", "/assets/map.js")
        self.assertEqual(status, 200)
        map_js = raw.decode("utf-8")
        for dangerous in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(dangerous, map_js)
        self.assertIn("computeLayout", map_js)
        self.assertIn("incident-rail", html)
        self.assertIn("verdict-card", html)
        self.assertIn("side-sheet", html)
        self.assertIn("timeline-range", html)
        self.assertIn("New signals", html)
        self.assertIn("signals-refresh-btn", html)
        self.assertIn("calm-toggle", html)
        self.assertIn("map-fx", html)
        status, _headers, raw = self.request("GET", "/assets/fonts/ibm-plex-sans-latin.woff2")
        self.assertEqual(status, 200)
        self.assertGreater(len(raw), 1000)
        status, _headers, _raw = self.request("GET", "/assets/fonts/..%2F..%2F.env")
        self.assertEqual(status, 404)

    def test_jobs_list_marks_saved_jobs_as_replay(self):
        status, _headers, data = self.json_request("GET", "/api/jobs")
        self.assertEqual(status, 200)
        self.assertFalse(data["api_reachable"])
        self.assertEqual(len(data["jobs"]), 1)
        job = data["jobs"][0]
        self.assertEqual(job["job_id"], "job-test-1")
        self.assertTrue(job["replay"])
        self.assertEqual(job["source"], "saved")

    def test_replay_snapshot_is_clean_and_has_hypotheses(self):
        status, _headers, snapshot = self.json_request("GET", "/api/jobs/job-test-1")
        self.assertEqual(status, 200)
        self.assertTrue(snapshot["replay"])
        self.assertEqual(snapshot["incident"]["incident_id"], "inc-test-1")
        self.assertEqual(snapshot["diagnosis"]["verdict"], "confirmed")
        self.assertEqual(len(snapshot["evidence"]), 2)
        self.assertNotIn("settings", snapshot["trace_events"][0])
        self.assertNotIn("evidence", snapshot["trace_events"][0])
        self.assertNotIn("should-not-leak", json.dumps(snapshot))
        statuses = {item["status"] for item in snapshot["hypotheses"]}
        self.assertIn("selected", statuses)
        self.assertIn("rejected", statuses)
        self.assertTrue(snapshot["lineage"]["available"])
        self.assertTrue(snapshot["replay_reason"])

    def test_replay_event_stream_emits_trace_status_done(self):
        status, headers, raw = self.request("GET", "/api/jobs/job-test-1/events")
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", headers["Content-Type"])
        stream = raw.decode("utf-8")
        self.assertIn("event: trace", stream)
        self.assertIn('"decision_summary":"Gathered evidence"', stream)
        self.assertIn("event: status", stream)
        self.assertIn('"replay":true', stream)
        self.assertIn("event: done", stream)

    def test_replay_package_view_is_read_only(self):
        status, _headers, package = self.json_request(
            "GET", "/api/jobs/job-test-1/approval-package"
        )
        self.assertEqual(status, 200)
        self.assertTrue(package["replay"])
        self.assertFalse(package["applied"])
        self.assertFalse(package["executed"])
        self.assertEqual(package["decision_status"], "pending_review")
        self.assertEqual(package["options"][0]["title"], "Fix the test setting")
        self.assertIn("applied", package)
        self.assertFalse((self.job_dir / "approval_packages" / "decision_log.jsonl").exists())

    def test_replay_decision_records_only_in_replay_log(self):
        status, _headers, result = self.json_request(
            "POST",
            "/api/jobs/job-test-1/approval-package/decisions",
            {"decision": "approve", "reviewer": "Tester", "comment": "Looks right."},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["decision_status"], "approved")
        self.assertTrue(result["nothing_applied"])
        self.assertFalse(result["applied"])
        self.assertFalse(result["executed"])
        self.assertFalse(result["rerun"])
        replay_log = self.workspace / "runtime" / "console_replay_decisions" / "job-test-1.jsonl"
        self.assertTrue(replay_log.is_file())
        records = [json.loads(line) for line in replay_log.read_text(encoding="utf-8").splitlines() if line]
        self.assertEqual(records[0]["decision"], "approve")
        self.assertFalse(records[0]["applied"])
        self.assertFalse(records[0]["executed"])
        self.assertFalse((self.job_dir / "approval_packages" / "decision_log.jsonl").exists())
        status, _headers, package = self.json_request(
            "GET", "/api/jobs/job-test-1/approval-package"
        )
        self.assertEqual(status, 200)
        self.assertEqual(package["decision_status"], "approved")
        status, _headers, conflict = self.json_request(
            "POST",
            "/api/jobs/job-test-1/approval-package/decisions",
            {"decision": "reject", "reviewer": "Tester"},
        )
        self.assertEqual(status, 409)

    def test_replay_decision_masks_planted_comment_before_log(self):
        comment = (
            "Approved for Alice Johnson at alice.johnson@example.test "
            "with token sk-live-PLANTEDSECRET1234567890"
        )
        status, _headers, result = self.json_request(
            "POST",
            "/api/jobs/job-test-1/approval-package/decisions",
            {"decision": "approve", "reviewer": "Tester", "comment": comment},
        )
        self.assertEqual(status, 200)
        replay_log = self.workspace / "runtime" / "console_replay_decisions" / "job-test-1.jsonl"
        text = replay_log.read_text(encoding="utf-8")
        for raw in (
            "Alice Johnson",
            "alice.johnson@example.test",
            "sk-live-PLANTEDSECRET1234567890",
        ):
            self.assertNotIn(raw, text)
            self.assertNotIn(raw, json.dumps(result))
        self.assertIn("[REDACTED_SECRET]", text)

    def test_send_back_requires_comment_and_replay_does_not_rerun(self):
        status, _headers, error = self.json_request(
            "POST",
            "/api/jobs/job-test-1/approval-package/decisions",
            {"decision": "send_back", "reviewer": "Tester"},
        )
        self.assertEqual(status, 400)
        self.assertIn("requires a comment", error["detail"])
        status, _headers, result = self.json_request(
            "POST",
            "/api/jobs/job-test-1/approval-package/decisions",
            {"decision": "send_back", "reviewer": "Tester", "comment": "Check again."},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["decision_status"], "sent_back")
        self.assertFalse(result["rerun"])
        self.assertEqual(result["package_version"], 1)
        self.assertIn("cannot rerun", result["replay_note"])

    def test_unknown_job_and_traversal_are_rejected(self):
        status, _headers, data = self.json_request("GET", "/api/jobs/job-does-not-exist")
        self.assertEqual(status, 404)
        self.assertIn("detail", data)
        status, _headers, _data = self.request("GET", "/api/jobs/..%2F..%2Fetc%2Fpasswd")
        self.assertIn(status, (400, 404))

    def test_live_api_proxy_and_merged_replay_list(self):
        class FakeApi(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def _json(self, status, payload):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = urllib.parse.urlsplit(self.path).path
                if path == "/health":
                    self._json(200, {"status": "ok"})
                elif path == "/jobs":
                    self._json(200, {"jobs": [{"job_id": "job-live-1", "status": "completed"}]})
                elif path == "/jobs/job-live-1":
                    self._json(
                        200,
                        {
                            "job_id": "job-live-1",
                            "status": "completed",
                            "incident": {"incident_id": "inc-live-1"},
                            "diagnosis": {"verdict": "confirmed"},
                            "trace_events": [],
                        },
                    )
                elif path == "/jobs/job-live-1/events":
                    body = b"event: trace\ndata: {\"seq\":0,\"step\":\"GATHER\"}\n\nevent: done\ndata: {}\n\n"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/jobs/job-live-1/approval-package":
                    self._json(200, {"package_id": "pkg-live-1", "package_version": 1})
                elif path == "/signals":
                    self._json(200, {"signals": [], "samples": []})
                else:
                    self._json(404, {"detail": "not found"})

            def do_POST(self):
                path = urllib.parse.urlsplit(self.path).path
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                if path == "/jobs/job-live-1/approval-package/decisions":
                    self._json(
                        200,
                        {
                            "decision_status": "approved",
                            "applied": False,
                            "executed": False,
                            "received": json.loads(body.decode("utf-8")) if body else {},
                        },
                    )
                elif path == "/signals":
                    self._json(202, {"job_id": "job-live-1", "status": "queued"})
                else:
                    self._json(404, {"detail": "not found"})

        fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeApi)
        fake_thread = threading.Thread(target=fake.serve_forever, daemon=True)
        fake_thread.start()
        live_server = ConsoleServer(
            ("127.0.0.1", 0),
            api_url=f"http://127.0.0.1:{fake.server_address[1]}",
            workspace_root=self.workspace,
            static_dir=ROOT / "ui" / "console",
            tokens_path=ROOT / "tokens.css",
            fonts_dir=ROOT / "fonts",
        )
        live_thread = threading.Thread(target=live_server.serve_forever, daemon=True)
        live_thread.start()
        live_base = f"http://127.0.0.1:{live_server.server_address[1]}"
        try:
            with urllib.request.urlopen(live_base + "/api/health", timeout=5) as response:
                health = json.loads(response.read().decode("utf-8"))
            self.assertTrue(health["api_reachable"])
            with urllib.request.urlopen(live_base + "/api/jobs", timeout=5) as response:
                jobs = json.loads(response.read().decode("utf-8"))
            ids = [item["job_id"] for item in jobs["jobs"]]
            self.assertEqual(ids[0], "job-live-1")
            self.assertFalse(jobs["jobs"][0]["replay"])
            self.assertIn("job-test-1", ids)
            self.assertTrue(jobs["jobs"][-1]["replay"])
            with urllib.request.urlopen(live_base + "/api/jobs/job-live-1", timeout=5) as response:
                snapshot = json.loads(response.read().decode("utf-8"))
            self.assertFalse(snapshot["replay"])
            self.assertEqual(snapshot["source"], "live")
            with urllib.request.urlopen(live_base + "/api/jobs/job-live-1/events", timeout=5) as response:
                stream = response.read().decode("utf-8")
            self.assertIn("event: trace", stream)
            request = urllib.request.Request(
                live_base + "/api/jobs/job-live-1/approval-package/decisions",
                data=json.dumps({"decision": "approve", "reviewer": "Live Tester"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                result = json.loads(response.read().decode("utf-8"))
            self.assertEqual(result["decision_status"], "approved")
            self.assertEqual(result["received"]["reviewer"], "Live Tester")
            request = urllib.request.Request(
                live_base + "/api/signals",
                data=json.dumps({"name": "test.signal"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                submitted = json.loads(response.read().decode("utf-8"))
            self.assertEqual(submitted["job_id"], "job-live-1")
        finally:
            live_server.shutdown()
            live_server.server_close()
            live_thread.join(timeout=2)
            fake.shutdown()
            fake.server_close()
            fake_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
