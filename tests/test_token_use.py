import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS = ROOT / "tests"
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

from agent.config import AgentSettings
from agent.llm import LLMResponse, estimate_tokens
from agent.schemas import TokenUsage
from agent.state_machine import IncidentAgent
from test_platform_portability import ScriptedGridClient


class RealisticUsageClient:
    def __init__(self):
        self.inner = ScriptedGridClient()
        self.calls = 0
        self.prompt_tokens = []
        self.completion_tokens = []

    def chat(self, messages, **kwargs):
        self.calls += 1
        response = self.inner.chat(messages, **kwargs)
        prompt = estimate_tokens(json.dumps(messages, sort_keys=True, default=str))
        completion = estimate_tokens(response.content)
        self.prompt_tokens.append(prompt)
        self.completion_tokens.append(completion)
        return LLMResponse(
            content=response.content,
            usage=TokenUsage(
                prompt_tokens=prompt,
                completion_tokens=completion,
                total_tokens=prompt + completion,
            ),
            latency_ms=response.latency_ms,
            model=response.model,
            raw=response.raw,
        )


class TokenUseTests(unittest.TestCase):
    def test_second_bundle_run_stays_under_80000_tokens(self):
        bundle = ROOT / "bundles" / "grid-incident"
        incident = json.loads((bundle / "incident.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = AgentSettings(
                model="fake-model",
                workspace_root=root,
                platform_root=root / "platform",
                runtime_repo=root / "runtime" / "platform-repo",
                artifacts_dir=root / "artifacts",
                token_budget=120000,
                diagnosis_reserve_tokens=40000,
                max_tokens=512,
                max_rounds=3,
                max_tool_calls=25,
            )
            client = RealisticUsageClient()
            agent = IncidentAgent(
                settings=settings,
                llm=client,
                trace_path=root / "trace.jsonl",
                bundle_dir=bundle,
            )
            result = agent.run(incident)
            self.assertEqual(result.diagnosis.verdict.value, "confirmed")
            self.assertLess(result.tokens_used, 80000)
            self.assertGreater(result.tokens_used, 0)
            self.assertTrue(all(tokens > 0 for tokens in client.prompt_tokens))
            # Evidence is retained in the final diagnosis even when context is compact.
            self.assertGreaterEqual(len(result.diagnosis.evidence), 5)
            self.assertTrue(
                any(
                    item.get("source") == "schema"
                    for item in result.diagnosis.evidence
                )
            )
            self.assertTrue(
                any(
                    item.get("source") == "lineage"
                    for item in result.diagnosis.evidence
                )
            )

    def test_plan_prompt_uses_brief_playbooks_but_keeps_selected_ids(self):
        bundle = ROOT / "bundles" / "grid-incident"
        incident = json.loads((bundle / "incident.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = AgentSettings(
                model="fake-model",
                workspace_root=root,
                platform_root=root / "platform",
                runtime_repo=root / "runtime" / "platform-repo",
                artifacts_dir=root / "artifacts",
                token_budget=120000,
                diagnosis_reserve_tokens=40000,
                max_tokens=512,
                max_rounds=3,
                max_tool_calls=25,
            )
            client = RealisticUsageClient()
            agent = IncidentAgent(
                settings=settings,
                llm=client,
                trace_path=root / "trace.jsonl",
                bundle_dir=bundle,
            )
            agent.run(incident)
            plan_messages = [
                messages
                for messages in client.inner.message_log
                if "Choose the single next tool call" in messages[-1]["content"]
            ]
            self.assertTrue(plan_messages)
            self.assertIn("selected_playbooks", plan_messages[0][-1]["content"])


if __name__ == "__main__":
    unittest.main()
