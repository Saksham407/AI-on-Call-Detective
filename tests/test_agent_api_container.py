import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


PROBE = """
import json
from connectors import ConnectorContext, GitDiffConnector, GitHistoryConnector

context = ConnectorContext.default()
history = GitHistoryConnector(context=context).run(limit=3)
diff = GitDiffConnector(context=context).run(commit="HEAD")
print(json.dumps({
    "history": history.masked_content,
    "diff": diff.masked_content,
}, default=str))
"""


class AgentApiContainerGitTests(unittest.TestCase):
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

    def test_git_history_and_git_diff_work_inside_agent_api_container(self):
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
                PROBE,
            ],
            cwd=str(ROOT),
            text=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("dubious ownership", result.stderr)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertTrue(payload["history"]["available"], payload["history"])
        self.assertTrue(payload["diff"]["available"], payload["diff"])
        self.assertIsInstance(payload["history"]["records"], list)
        self.assertIn("diff", payload["diff"])


if __name__ == "__main__":
    unittest.main()
