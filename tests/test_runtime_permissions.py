import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from service import prepare_runtime


class RuntimePermissionConfigTests(unittest.TestCase):
    def test_agent_api_keeps_hardening_and_depends_on_runtime_init(self):
        text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        agent_block = text.split("  agent-api:", 1)[1].split("\n  ui:", 1)[0]
        self.assertIn('user: "10001:10001"', agent_block)
        self.assertIn("read_only: true", agent_block)
        self.assertIn("- ALL", agent_block)
        self.assertIn("no-new-privileges:true", agent_block)
        self.assertIn("tmpfs:", agent_block)
        self.assertIn("./runtime/agent_runs:/workspace/runtime/agent_runs:rw", agent_block)
        self.assertIn("runtime-init:\n        condition: service_completed_successfully", agent_block)

        init_block = text.split("  runtime-init:", 1)[1].split("\n  agent-api:", 1)[0]
        self.assertIn('user: "0:0"', init_block)
        self.assertIn("python service/prepare_runtime.py", init_block)
        self.assertIn("./runtime:/workspace/runtime", init_block)

    def test_prepare_runtime_creates_agent_runs_and_chowns_when_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            with patch.object(
                prepare_runtime.os, "geteuid", return_value=0, create=True
            ), patch.object(prepare_runtime.os, "chown", create=True) as chown:
                runtime = prepare_runtime.prepare_runtime(workspace)
            target = workspace / "runtime" / "agent_runs"
            self.assertTrue(target.is_dir())
            self.assertEqual(runtime, workspace / "runtime")
            chown.assert_any_call(target, 10001, 10001)

    def test_prepare_runtime_skips_chown_for_non_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            with patch.object(
                prepare_runtime.os, "geteuid", return_value=1000, create=True
            ), patch.object(prepare_runtime.os, "chown", create=True) as chown:
                prepare_runtime.prepare_runtime(workspace)
            self.assertTrue((workspace / "runtime" / "agent_runs").is_dir())
            chown.assert_not_called()

    def test_prepare_runtime_survives_chown_permission_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            with patch.object(
                prepare_runtime.os, "geteuid", return_value=0, create=True
            ), patch.object(
                prepare_runtime.os,
                "chown",
                side_effect=PermissionError("not permitted"),
                create=True,
            ):
                prepare_runtime.prepare_runtime(workspace)
            self.assertTrue((workspace / "runtime" / "agent_runs").is_dir())


class AgentRuntimeWriteContainerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("docker"):
            raise unittest.SkipTest("docker CLI is not available")
        running = subprocess.run(
            ["docker", "compose", "-f", str(ROOT / "docker-compose.yml"), "ps", "-q", "agent-api"],
            cwd=str(ROOT),
            text=True,
            capture_output=True,
            timeout=60,
        )
        if running.returncode != 0 or not running.stdout.strip():
            raise unittest.SkipTest("agent-api container is not running")

    def test_agent_api_can_write_runtime_agent_runs(self):
        probe = (
            "from pathlib import Path; "
            "p = Path('/workspace/runtime/agent_runs') / 'write-probe.tmp'; "
            "p.write_text('ok', encoding='utf-8'); "
            "assert p.read_text(encoding='utf-8') == 'ok'; "
            "p.unlink(); print('writable')"
        )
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
                probe,
            ],
            cwd=str(ROOT),
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("writable", result.stdout)


if __name__ == "__main__":
    unittest.main()
