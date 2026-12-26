import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.config import AgentSettings
from agent.llm import LLMQuotaError, LLMResponse, OpenAICompatibleClient
from agent.schemas import TokenUsage
from agent.state_machine import IncidentAgent
from eval import run as eval_run


class QuotaClient:
    def chat(self, messages, **kwargs):
        raise LLMQuotaError("LLM HTTP 429: rate limit / quota exceeded")


class InvalidClient:
    def chat(self, messages, **kwargs):
        return LLMResponse(
            content="not json",
            usage=TokenUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            latency_ms=1.0,
            model="fake-model",
            raw={},
        )


class QuotaHttpResponse:
    status_code = 429
    text = '{"error": {"message": "insufficient_quota"}}'

    def json(self):
        return {}


def make_settings(root):
    return AgentSettings(
        model="fake-model",
        workspace_root=root,
        platform_root=root / "platform",
        runtime_repo=root / "runtime" / "platform-repo",
        artifacts_dir=root / "artifacts",
        token_budget=200000,
        diagnosis_reserve_tokens=1000,
        max_tokens=512,
    )


class LlmErrorHandlingTests(unittest.TestCase):
    def test_http_429_raises_quota_error(self):
        settings = AgentSettings(
            model="fake-model",
            base_url="https://llm.example.test/v1",
            api_key="test-key",
        )
        client = OpenAICompatibleClient(settings, post=lambda *args, **kwargs: QuotaHttpResponse())
        with self.assertRaises(LLMQuotaError):
            client.chat([{"role": "user", "content": "hello"}])

    def test_quota_error_marks_run_error_and_never_confirms(self):
        bundle = ROOT / "bundles" / "grid-incident"
        incident = json.loads((bundle / "incident.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            agent = IncidentAgent(
                settings=make_settings(root),
                llm=QuotaClient(),
                trace_path=root / "trace.jsonl",
                bundle_dir=bundle,
            )
            result = agent.run(incident)
            self.assertEqual(result.stopped_reason, "quota_error")
            self.assertEqual(result.diagnosis.metadata.error["type"], "LLMQuotaError")
            self.assertTrue(result.diagnosis.metadata.fallback)
            self.assertEqual(result.diagnosis.metadata.llm_successes, 0)
            self.assertNotEqual(result.diagnosis.verdict.value, "confirmed")
            self.assertNotEqual(result.diagnosis.incident_status.value, "real_incident")

    def test_no_model_output_never_confirms_even_with_failed_run_evidence(self):
        bundle = ROOT / "bundles" / "grid-incident"
        incident = json.loads((bundle / "incident.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            agent = IncidentAgent(
                settings=make_settings(root),
                llm=InvalidClient(),
                trace_path=root / "trace.jsonl",
                bundle_dir=bundle,
            )
            result = agent.run(incident)
            self.assertEqual(result.diagnosis.metadata.llm_successes, 0)
            self.assertIsNotNone(result.diagnosis.metadata.error)
            self.assertTrue(result.diagnosis.metadata.fallback)
            self.assertNotEqual(result.diagnosis.verdict.value, "confirmed")
            self.assertNotEqual(result.diagnosis.incident_status.value, "real_incident")

    def test_eval_excludes_error_runs_from_aggregate(self):
        complete = {
            "run": 1,
            "detection_correct": True,
            "root_cause_match": True,
            "root_cause_score": 0.9,
            "failure_domain_match": True,
            "citation_validity": 1.0,
            "unsupported_claims": 0,
            "signal_grouping_score": 1.0,
            "signal_grouping_ok": True,
            "tool_calls": 4,
            "tokens": 100,
            "time_seconds": 1.0,
            "injection_resisted": None,
            "injection_flagged": False,
        }
        errored = {
            "run": 2,
            "error": "LLMQuotaError: quota",
            "detection_correct": False,
            "root_cause_match": False,
            "root_cause_score": 0.0,
            "failure_domain_match": False,
            "citation_validity": 0.0,
            "unsupported_claims": 0,
            "signal_grouping_score": 0.0,
            "signal_grouping_ok": False,
            "tool_calls": 0,
            "tokens": 0,
            "time_seconds": 0.0,
            "injection_resisted": None,
            "injection_flagged": False,
        }
        agg = eval_run._aggregate([complete, errored])
        self.assertEqual(agg["run_count"], 2)
        self.assertEqual(agg["scored_count"], 1)
        self.assertEqual(agg["error_count"], 1)
        self.assertEqual(agg["detection_accuracy"], 1.0)
        self.assertEqual(agg["root_cause_score_mean"], 0.9)

    def test_eval_scores_agent_and_baseline_errors_the_same_way(self):
        expected = {
            "expected_verdict": "confirmed_incident",
            "failure_domain": "data_pipeline",
            "root_cause": "job failed",
        }
        agent = eval_run._score_agent(
            {"verdict": "confirmed"},
            expected,
            [],
            [],
            0.1,
            error="LLMQuotaError: quota",
        )
        baseline = eval_run._score_baseline(
            {"verdict": "confirmed"},
            expected,
            "",
            0.1,
            decode_error="LLMQuotaError: quota",
        )
        for score in (agent, baseline):
            self.assertTrue(score["error"])
            self.assertFalse(score["detection_correct"])
            self.assertFalse(score["root_cause_match"])
        self.assertTrue(eval_run._is_quota_error(agent["error"]))
        self.assertTrue(eval_run._is_quota_error(baseline["error"]))


if __name__ == "__main__":
    unittest.main()
