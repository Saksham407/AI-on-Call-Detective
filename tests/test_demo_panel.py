import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from demo.panel_server import create_server  # noqa: E402


FAKE_CLI = r'''
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "platform" / "artifacts"
STATE = ROOT / "runtime" / "fault_state.json"

FAULTS = {
    "bad_config_value": "configuration",
    "sql_join_duplicates": "query",
    "holiday_false_alarm": "false_alarm",
    "network_connectivity_failure": "network",
    "api_rate_limit_retries": "network",
    "gcp_storage_queue_degradation": "dependency",
    "revoked_db_permission": "database",
    "broken_fault": "code",
}


def write_status():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    (ARTIFACTS / "pipeline_status.json").write_text(
        json.dumps(
            {
                "status": "succeeded",
                "updated_at": "2026-12-27T18:00:00Z",
                "checks": {"summary_populated": True, "weekday_aware_monitor": True},
                "monitor": {"signals_emitted": 1},
                "ingestion": {"run_id": "ing-test-1"},
            }
        ),
        encoding="utf-8",
    )
    (ARTIFACTS / "signals.jsonl").write_text(
        json.dumps(
            {
                "id": "sig:test:1",
                "name": "delivery.on_time_rate",
                "service": "logistics-pipeline",
                "asset": "marts.daily_delivery_summary",
                "timestamp": "2026-12-27T18:00:01Z",
                "severity": "high",
            }
        )
        + "\n",
        encoding="utf-8",
    )


def main():
    command = sys.argv[1]
    if command == "list":
        for name in sorted(FAULTS):
            print(name)
        return 0
    if command == "inject":
        name = sys.argv[2]
        if name == "broken_fault":
            print("line one")
            print("line two")
            return 1
        time.sleep(0.4)
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps({"active": True, "files": []}), encoding="utf-8")
        write_status()
        print("injection complete: pipeline=succeeded")
        return 0
    if command == "reset":
        time.sleep(0.4)
        if STATE.exists():
            STATE.unlink()
        write_status()
        print("baseline ready: pipeline=succeeded")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
'''


class DemoPanelServerTests(unittest.TestCase):
    def setUp(self):
        self.old_quiet = os.environ.get("PANEL_QUIET")
        os.environ["PANEL_QUIET"] = "1"
        self.temp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp.name)
        (self.workspace / "faults").mkdir(parents=True)
        (self.workspace / "faults" / "cli.py").write_text(FAKE_CLI, encoding="utf-8")
        (self.workspace / "platform" / "artifacts").mkdir(parents=True)
        self.server = create_server(
            "127.0.0.1",
            0,
            workspace_root=self.workspace,
            asset_root=ROOT,
            demo_dir=ROOT / "demo",
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()
        if self.old_quiet is None:
            os.environ.pop("PANEL_QUIET", None)
        else:
            os.environ["PANEL_QUIET"] = self.old_quiet

    def request(self, method, path, payload=None):
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.base + path, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    def json_request(self, method, path, payload=None):
        status, headers, raw = self.request(method, path, payload)
        return status, headers, json.loads(raw.decode("utf-8"))

    def wait_idle(self, timeout=8.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            status, _headers, data = self.json_request("GET", "/api/panel/state")
            self.assertEqual(status, 200)
            if not data["job"]["busy"]:
                return data
            time.sleep(0.1)
        self.fail("panel job did not finish in time")

    def test_panel_static_serves_test_lab_and_safe_script(self):
        status, headers, raw = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        html = raw.decode("utf-8")
        self.assertIn("Test lab only", html)
        self.assertIn("breaks the pipeline on purpose", html)
        self.assertIn("incident agent has no connector or route", html)
        self.assertIn("pipeline-map", html)
        self.assertIn("reset-btn", html)
        self.assertIn("confirm-dialog", html)
        self.assertIn("Content-Security-Policy", headers)
        status, _headers, raw = self.request("GET", "/assets/panel.js")
        self.assertEqual(status, 200)
        js = raw.decode("utf-8")
        for dangerous in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(dangerous, js)
        self.assertIn("textContent", js)
        status, _headers, raw = self.request("GET", "/assets/tokens.css")
        self.assertEqual(status, 200)
        self.assertIn(b"--panel-surface", raw)
        status, _headers, raw = self.request("GET", "/assets/fonts/ibm-plex-sans-latin.woff2")
        self.assertEqual(status, 200)
        status, _headers, _raw = self.request("GET", "/assets/fonts/..%2F..%2F.env")
        self.assertEqual(status, 404)

    def test_state_exposes_lab_groups_and_pipeline(self):
        status, _headers, data = self.json_request("GET", "/api/panel/state")
        self.assertEqual(status, 200)
        self.assertFalse(data["job"]["busy"])
        self.assertIsNone(data["active_fault"])
        classes = {group["failure_class"]: group for group in data["fault_groups"]}
        self.assertIn("configuration", classes)
        self.assertEqual(classes["configuration"]["faults"][0]["name"], "bad_config_value")
        self.assertEqual(classes["configuration"]["faults"][0]["node"], "quality")
        self.assertTrue(classes["configuration"]["faults"][0]["simulated"])
        self.assertEqual(classes["network"]["faults"][0]["node"], "source")
        self.assertEqual(classes["query"]["faults"][0]["node"], "warehouse")
        all_faults = {
            fault["name"]: fault["label"]
            for group in data["fault_groups"]
            for fault in group["faults"]
        }
        self.assertEqual(all_faults["api_rate_limit_retries"], "API rate limit retries")
        self.assertEqual(all_faults["gcp_storage_queue_degradation"], "GCP storage queue degradation")
        self.assertEqual(all_faults["sql_join_duplicates"], "SQL join duplicates")
        self.assertEqual(all_faults["revoked_db_permission"], "Revoked database permission")
        self.assertEqual(len(data["pipeline_nodes"]), 6)
        self.assertEqual(data["pipeline_nodes"][2]["detail"], "PostgreSQL storage")
        self.assertEqual(len(data["pipeline_edges"]), 5)
        self.assertIn("breaks the pipeline on purpose", data["note"])
        self.assertTrue(data["console_url"].startswith("http://"))

    def test_caption_follows_real_health_and_is_unknown_when_unverified(self):
        status, _headers, data = self.json_request("GET", "/api/panel/state")
        self.assertEqual(status, 200)
        self.assertEqual(data["health"]["status"], "missing")
        self.assertIn("unknown", data["pipeline_caption"].lower())
        self.assertNotIn("healthy", data["pipeline_caption"].lower())

        artifacts = self.workspace / "platform" / "artifacts"
        artifacts.mkdir(parents=True, exist_ok=True)
        (artifacts / "pipeline_status.json").write_text(
            json.dumps({"status": "failed", "updated_at": "2026-12-27T18:00:00Z"}),
            encoding="utf-8",
        )
        status, _headers, data = self.json_request("GET", "/api/panel/state")
        self.assertEqual(status, 200)
        self.assertIn("failed", data["pipeline_caption"].lower())
        self.assertNotIn("healthy", data["pipeline_caption"].lower())

        (artifacts / "pipeline_status.json").write_text(
            json.dumps({"status": "succeeded", "updated_at": "2026-12-27T18:00:00Z"}),
            encoding="utf-8",
        )
        status, _headers, data = self.json_request("GET", "/api/panel/state")
        self.assertEqual(status, 200)
        self.assertEqual(
            data["pipeline_caption"],
            "Pipeline connected and healthy at every stage shown.",
        )

    def test_compose_isolates_demo_panel_on_lab_network_and_loopback_port(self):
        text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        block = text.split("  demo-panel:", 1)[1]
        self.assertIn("networks:\n      - lab", block)
        self.assertIn("networks:\n  lab:\n    name: incident-agent-lab", text)
        self.assertIn('"127.0.0.1:${DEMO_PANEL_PORT:-8502}:8502"', block)
        self.assertNotIn("AGENT_API_URL", block)

    def test_inject_runs_in_background_and_sets_health_and_signal(self):
        status, _headers, data = self.json_request(
            "POST", "/api/panel/inject", {"fault": "bad_config_value"}
        )
        self.assertEqual(status, 202)
        self.assertTrue(data["job"]["busy"])
        self.assertEqual(data["job"]["action"], "inject")
        status, _headers, conflict = self.json_request(
            "POST", "/api/panel/inject", {"fault": "sql_join_duplicates"}
        )
        self.assertEqual(status, 409)
        self.assertIn("already running", conflict["error"])
        status, _headers, conflict = self.json_request("POST", "/api/panel/reset", {})
        self.assertEqual(status, 409)
        data = self.wait_idle()
        self.assertTrue(data["job"]["success"])
        self.assertEqual(data["active_fault"], "bad_config_value")
        self.assertIn("Injection complete", data["job"]["phase"])
        self.assertIn("injection complete", data["job"]["details"])
        self.assertEqual(data["health"]["status"], "succeeded")
        self.assertTrue(data["health"]["checks"]["summary_populated"])
        self.assertEqual(data["latest_signal"]["name"], "delivery.on_time_rate")

    def test_reset_clears_active_fault(self):
        self.json_request("POST", "/api/panel/inject", {"fault": "bad_config_value"})
        self.wait_idle()
        status, _headers, data = self.json_request("POST", "/api/panel/reset", {})
        self.assertEqual(status, 202)
        data = self.wait_idle()
        self.assertIsNone(data["active_fault"])
        self.assertEqual(data["job"]["action"], "reset")
        self.assertTrue(data["job"]["success"])
        self.assertIn("Baseline restored", data["job"]["phase"])
        self.assertIn("baseline ready", data["job"]["details"])

    def test_errors_are_short_with_details_preserved(self):
        self.json_request("POST", "/api/panel/inject", {"fault": "broken_fault"})
        data = self.wait_idle()
        self.assertFalse(data["job"]["success"])
        self.assertEqual(data["job"]["error"], "Injection failed. The pipeline may need a reset; open details for the error.")
        self.assertIn("line one", data["job"]["details"])
        self.assertIn("line two", data["job"]["details"])
        self.assertIsNone(data["active_fault"])
        status, _headers, unknown = self.json_request(
            "POST", "/api/panel/inject", {"fault": "not_a_fault"}
        )
        self.assertEqual(status, 400)
        self.assertIn("Unknown fault", unknown["error"])


ISOLATION_PROBE = """
import json
import urllib.request


def default_gateway():
    try:
        with open('/proc/net/route', encoding='utf-8') as handle:
            for line in handle.readlines()[1:]:
                parts = line.split()
                if len(parts) > 2 and parts[1] == '00000000':
                    value = parts[2]
                    return '.'.join(str(int(value[i:i + 2], 16)) for i in (6, 4, 2, 0))
    except OSError:
        pass
    return None


targets = {
    'service_name': 'http://demo-panel:8502/',
    'host_docker_internal': 'http://host.docker.internal:8502/',
}
gateway = default_gateway()
if gateway:
    targets['gateway'] = f'http://{gateway}:8502/'
results = {}
for name, url in targets.items():
    try:
        urllib.request.urlopen(url, timeout=3)
        results[name] = 'reachable'
    except Exception as exc:
        results[name] = f'blocked:{type(exc).__name__}'
print(json.dumps(results, sort_keys=True))
"""


class AgentCannotReachFaultLabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("docker"):
            raise unittest.SkipTest("docker CLI is not available")
        for service in ("agent-api", "demo-panel"):
            running = subprocess.run(
                [
                    "docker",
                    "compose",
                    "-f",
                    str(ROOT / "docker-compose.yml"),
                    "ps",
                    "-q",
                    service,
                ],
                cwd=str(ROOT),
                text=True,
                capture_output=True,
                timeout=60,
            )
            if running.returncode != 0 or not running.stdout.strip():
                raise unittest.SkipTest(f"{service} container is not running")

    def test_agent_container_cannot_reach_port_8502_by_service_gateway_or_host(self):
        result = subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                str(ROOT / "docker-compose.yml"),
                "exec",
                "-T",
                "agent-api",
                "python",
                "-c",
                ISOLATION_PROBE,
            ],
            cwd=str(ROOT),
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertIn("service_name", payload)
        self.assertIn("gateway", payload)
        self.assertIn("host_docker_internal", payload)
        for name, outcome in payload.items():
            self.assertNotEqual(outcome, "reachable", f"{name} reached the fault lab: {outcome}")


if __name__ == "__main__":
    unittest.main()
