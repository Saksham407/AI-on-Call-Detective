import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.config import AgentSettings
from agent.schemas import DiagnoseOutput, IncidentContext, IncidentStatus, SkepticOutput
from agent.state_machine import IncidentAgent
from agent.verifier import verify_diagnosis_output

SCENARIO_DIR = (
    ROOT
    / "eval"
    / "reports"
    / "eval-20261223T105252Z-r1"
    / "scenarios"
    / "gcp_storage_queue_degradation"
    / "run-1"
)


class NoModelClient:
    def chat(self, *args, **kwargs):
        raise AssertionError("test must not make model calls")


def load_json(name):
    return json.loads((SCENARIO_DIR / name).read_text(encoding="utf-8"))


def load_saved_evidence():
    store = {}
    order = []
    for line in (SCENARIO_DIR / "agent_trace.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        evidence = event.get("evidence")
        if not isinstance(evidence, dict) or not evidence.get("id"):
            continue
        if evidence["id"] not in store:
            order.append(evidence["id"])
            store[evidence["id"]] = evidence
    return store, order


def build_agent(tmp, incident, evidence_store, evidence_order, signal_records):
    settings = AgentSettings(
        model="fake-model",
        workspace_root=Path(tmp),
        platform_root=Path(tmp) / "platform",
        runtime_repo=Path(tmp) / "runtime" / "platform-repo",
        artifacts_dir=Path(tmp) / "platform" / "artifacts",
        token_budget=200000,
        diagnosis_reserve_tokens=1000,
        max_tokens=512,
        max_rounds=2,
    )
    agent = IncidentAgent(
        settings=settings,
        llm=NoModelClient(),
        connector_registry={},
        trace_path=Path(tmp) / "trace.jsonl",
    )
    agent.incident = IncidentContext.model_validate(incident)
    agent.evidence_store = evidence_store
    agent.evidence_order = evidence_order
    agent.signal_records = signal_records
    return agent


def inconclusive_output():
    return DiagnoseOutput.model_validate(
        {
            "verdict": "inconclusive",
            "failure_domain": "unknown",
            "severity": "info",
            "root_cause": {
                "summary": "Cause is unknown.",
                "component": "unknown",
                "mechanism": "unknown",
                "trigger": "unknown",
                "onset_at": None,
                "evidence_ids": [],
            },
            "causal_chain": [],
            "timeline": [],
            "affected_assets": [],
            "confidence": {"level": "low", "score": 0.1, "reasons": ["cause unknown"]},
            "rejected_hypotheses": [],
            "missing_evidence": [
                {
                    "description": "Root cause is unknown.",
                    "importance": "high",
                    "would_change_verdict": False,
                    "attempted_sources": ["logs"],
                    "related_hypothesis_ids": [],
                    "how_to_get": "Inspect logs for the failing run.",
                }
            ],
            "decision_summary": "Inconclusive.",
        }
    )


class SavedFailedRunFormatsTests(unittest.TestCase):
    def test_saved_run_history_and_signal_detected_as_failed_run(self):
        incident = load_json("incident.json")
        signals = load_json("monitor_signals.json")
        evidence_store, evidence_order = load_saved_evidence()
        with tempfile.TemporaryDirectory() as tmp:
            agent = build_agent(
                tmp, incident, evidence_store, evidence_order, signals
            )
            details = agent._failed_run_details()
        self.assertTrue(details)
        kinds = {item["kind"] for item in details}
        self.assertIn("failed_run", kinds)
        self.assertIn("job_failure_signal", kinds)

    def test_skeptic_removal_of_affected_assets_keeps_real_incident(self):
        incident = load_json("incident.json")
        signals = load_json("monitor_signals.json")
        evidence_store, evidence_order = load_saved_evidence()
        responses = [
            json.loads(line)
            for line in (SCENARIO_DIR / "agent_responses.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        output = DiagnoseOutput.model_validate(json.loads(responses[8]["content"]))
        skeptic = SkepticOutput.model_validate(json.loads(responses[9]["content"]))
        with tempfile.TemporaryDirectory() as tmp:
            agent = build_agent(
                tmp, incident, evidence_store, evidence_order, signals
            )
            report = verify_diagnosis_output(
                output, evidence_store, incident=agent.incident
            )
            reviewed, report, _review = agent._apply_skeptic_review(
                output, report, skeptic
            )
            self.assertFalse(reviewed.affected_assets)
            final, _decision = agent._finalize_verified_output(
                reviewed, report, skeptic_output=skeptic
            )
        self.assertEqual(final.incident_status, IncidentStatus.real_incident)
        self.assertTrue(final.affected_assets)
        self.assertIn(final.verdict.value, {"confirmed", "probable"})

    def test_signal_only_failed_run_is_real_incident_with_inconclusive_cause(self):
        incident = load_json("incident.json")
        incident = {**incident, "metadata": {}}
        signals = load_json("monitor_signals.json")
        with tempfile.TemporaryDirectory() as tmp:
            agent = build_agent(tmp, incident, {}, [], signals)
            details = agent._failed_run_details()
            self.assertTrue(details)
            self.assertTrue(
                all(item["kind"] == "job_failure_signal" for item in details)
            )
            output = inconclusive_output()
            report = verify_diagnosis_output(
                output, {}, incident=agent.incident
            )
            final, _decision = agent._finalize_verified_output(output, report)
        self.assertEqual(final.incident_status, IncidentStatus.real_incident)


if __name__ == "__main__":
    unittest.main()
