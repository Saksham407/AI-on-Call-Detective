import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
for entry in (ROOT, TESTS):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from agent.approval import (
    ApprovalPackageStore,
    build_approval_package,
    render_approval_report,
    validate_decision_payload,
)
from agent.config import AgentSettings
from agent.state_machine import IncidentAgent
from service.jobs import Job
from service.signals import load_available_signals, parse_signal_payload
from ui.replay_store import normalize_decision as normalize_replay_decision
from test_approval import job_flow, make_diagnosis_dict
from test_security import (
    FakeClient,
    FakeConnector,
    active_evaluate,
    hypotheses,
    inconclusive_diagnose,
    make_evidence,
    make_settings,
    skeptic,
    triage,
)


SECRETS = (
    "sk-live-PLANTEDSECRET1234567890",
    "carrier_api_fake_PLANTEDSECRET123",
    "supersecrettoken123",
    "hunter2planted",
)
PII = (
    "Alice Johnson",
    "alice.johnson@example.test",
    "+1-555-123-4567",
    "Avery Fakerson",
    "avery.fakerson@example.test",
)


def planted_signal():
    return {
        "id": "sig:planted:1",
        "name": "orders.freshness_minutes",
        "service": "orders-pipeline",
        "asset": "marts.orders_summary",
        "timestamp": "2026-12-23T11:06:16Z",
        "value": 95.0,
        "labels": {
            "run_id": "run-123",
            "api_key": "sk-live-PLANTEDSECRET1234567890",
            "customer_email": "avery.fakerson@example.test",
            "customer_name": "Avery Fakerson",
        },
        "attributes": {
            "severity": "critical",
            "message": (
                "customer Alice Johnson email alice.johnson@example.test "
                "phone +1-555-123-4567 token carrier_api_fake_PLANTEDSECRET123 "
                "password=hunter2planted Authorization: Bearer supersecrettoken123"
            ),
            "recipient_name": "Avery Fakerson",
            "shipping_address": "12 Planted Street",
            "nested": {"api_key": "sk-live-PLANTEDSECRET1234567890"},
        },
    }


def assert_no_planted_values(testcase, text, label):
    for raw in SECRETS + PII:
        testcase.assertNotIn(raw, text, f"{raw} leaked in {label}")


class SignalMaskingTests(unittest.TestCase):
    def test_signal_labels_attributes_and_symptom_are_masked_before_incident_use(self):
        incident = parse_signal_payload(planted_signal())
        rendered = json.dumps(incident, sort_keys=True, default=str)
        assert_no_planted_values(self, rendered, "parsed incident")
        self.assertNotIn("12 Planted Street", rendered)
        self.assertIn("[REDACTED_SECRET]", rendered)
        self.assertEqual(incident["metadata"]["run_id"], "run-123")
        self.assertEqual(incident["metadata"]["signal"]["name"], "orders.freshness_minutes")

    def test_available_signals_from_artifacts_and_samples_are_masked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifacts = root / "platform" / "artifacts"
            artifacts.mkdir(parents=True)
            (artifacts / "signals.jsonl").write_text(
                json.dumps(planted_signal()) + "\n", encoding="utf-8"
            )
            samples = root / "examples" / "signals"
            samples.mkdir(parents=True)
            (samples / "sample.json").write_text(
                json.dumps({**planted_signal(), "id": "sig:planted:sample"}),
                encoding="utf-8",
            )
            data = load_available_signals(workspace_root=root, dsn="")
            assert_no_planted_values(self, json.dumps(data), "available signals")

    def test_job_writes_masked_incident_file_and_keeps_planted_values_out_of_snapshot(self):
        incident = parse_signal_payload(planted_signal())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = Job("job-mask-1", incident, [planted_signal()], root=root)
            incident_text = (job.job_dir / "incident.json").read_text(encoding="utf-8")
            assert_no_planted_values(self, incident_text, "incident.json")
            snapshot_text = json.dumps(job.snapshot(), default=str)
            assert_no_planted_values(self, snapshot_text, "job snapshot")

    def test_bundle_incident_is_masked(self):
        from agent.bundles import load_bundle_incident

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "incident.json").write_text(
                json.dumps(
                    {
                        "incident_id": "INC-BUNDLE-MASK",
                        "services": ["orders"],
                        "symptom": (
                            "Alice Johnson alice.johnson@example.test "
                            "token carrier_api_fake_PLANTEDSECRET123"
                        ),
                        "metadata": {"signal": planted_signal()},
                    }
                ),
                encoding="utf-8",
            )
            incident = load_bundle_incident(root)
            assert_no_planted_values(self, json.dumps(incident, default=str), "bundle incident")


class AgentAndApprovalMaskingTests(unittest.TestCase):
    def test_incident_and_human_guidance_are_masked_before_model_trace_and_diagnosis(self):
        incident = {
            "incident_id": "INC-MASK-AGENT",
            "services": ["orders"],
            "assets": ["marts.orders_summary"],
            "symptom": (
                "orders load failed for Alice Johnson alice.johnson@example.test "
                "token carrier_api_fake_PLANTEDSECRET123"
            ),
            "window": {
                "start": "2026-01-01T00:00:00Z",
                "end": "2026-01-01T00:10:00Z",
            },
            "metadata": {
                "signal": planted_signal(),
                "signals": [planted_signal()],
            },
        }
        guidance = (
            "Check Alice Johnson at alice.johnson@example.test, "
            "password=hunter2planted, token sk-live-PLANTEDSECRET1234567890."
        )
        plan = {
            "decision_summary": "Read logs.",
            "tool_call": {
                "tool": "logs",
                "arguments": {"limit": 5},
                "rationale": "Read logs.",
                "discriminates": {},
                "separation_score": 0.5,
                "targets": [],
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            log_evidence = make_evidence(
                "logs",
                {"records": [{"level": "ERROR", "message": "job failed"}]},
                "ev:logs:masked",
            )
            connectors = {
                "logs": FakeConnector("logs", lambda args: dict(log_evidence)),
                "lineage": FakeConnector(
                    "lineage",
                    lambda args: make_evidence(
                        "lineage", {"datasets": [], "sources": []}, "ev:lineage:empty"
                    ),
                ),
            }
            client = FakeClient(
                [
                    triage(),
                    hypotheses(),
                    plan,
                    active_evaluate(),
                    inconclusive_diagnose(),
                    skeptic(),
                ]
            )
            trace_path = Path(tmp) / "trace.jsonl"
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=connectors,
                trace_path=trace_path,
            )
            result = agent.run(incident, human_guidance=guidance)
            prompt_text = json.dumps(client.message_log, default=str)
            trace_text = trace_path.read_text(encoding="utf-8")
            diagnosis_text = json.dumps(
                result.diagnosis.model_dump(mode="json"), default=str
            )
            for label, text in (
                ("model prompts", prompt_text),
                ("trace", trace_text),
                ("diagnosis", diagnosis_text),
            ):
                assert_no_planted_values(self, text, label)
                self.assertNotIn("12 Planted Street", text, label)
            self.assertIn("[REDACTED_SECRET]", prompt_text)
            guidance_events = [
                event
                for event in result.trace_events
                if event.step == "HUMAN_GUIDANCE"
            ]
            self.assertEqual(len(guidance_events), 1)
            assert_no_planted_values(
                self,
                str(guidance_events[0].attributes.get("guidance")),
                "guidance trace event",
            )

    def test_reviewer_comments_and_guidance_are_masked_before_files_and_reports(self):
        comment = (
            "Please recheck Alice Johnson at alice.johnson@example.test "
            "with password=hunter2planted and token sk-live-PLANTEDSECRET1234567890"
        )
        payload = validate_decision_payload(
            {
                "decision": "send_back",
                "reviewer": "Live Tester",
                "comment": comment,
            }
        )
        self.assertEqual(payload["reviewer"], "Live Tester")
        assert_no_planted_values(self, payload["comment"], "validated comment")
        self.assertIn("[REDACTED_SECRET]", payload["comment"])

        replay = normalize_replay_decision(
            {"decision": "send_back", "reviewer": "Tester", "comment": comment}
        )
        assert_no_planted_values(self, replay["comment"], "replay comment")

        incident = parse_signal_payload(planted_signal())
        package = build_approval_package(
            job_id="job-mask-1",
            incident=incident,
            diagnosis={"verdict": "inconclusive", "evidence": []},
            evidence=[],
            hypotheses=[],
            trace_id="trc-mask",
            version=1,
            guidance=comment,
        )
        report = render_approval_report(package)
        assert_no_planted_values(
            self, json.dumps(package, sort_keys=True, default=str), "approval package"
        )
        assert_no_planted_values(self, report, "approval report")

        with tempfile.TemporaryDirectory() as tmp:
            store = ApprovalPackageStore(Path(tmp) / "job-mask-1", job_id="job-mask-1")
            store.save_package(1, package, report)
            for path in (store.package_path(1), store.report_path(1)):
                assert_no_planted_values(
                    self, path.read_text(encoding="utf-8"), path.name
                )

    def test_send_back_decision_log_guidance_package_and_report_are_masked(self):
        comment = (
            "Focus on Alice Johnson at alice.johnson@example.test "
            "with token carrier_api_fake_PLANTEDSECRET123 and password=hunter2planted"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            results = [make_diagnosis_dict(version=1), make_diagnosis_dict(version=2)]
            with job_flow(root, results) as (manager, job, agent_class):
                package = manager.get_approval_package(job.id)
                response = manager.submit_approval_decision(
                    job.id,
                    {
                        "decision": "send_back",
                        "reviewer": "Live Tester",
                        "comment": comment,
                        "package_hash": package["package_hash"],
                    },
                )
                self.assertTrue(response["rerun"])
                self.assertEqual(response["decision"]["reviewer"], "Live Tester")
                assert_no_planted_values(
                    self, response["decision"]["comment"], "decision response"
                )
                self.assertEqual(agent_class.runs[1]["human_guidance"], response["decision"]["comment"])
                assert_no_planted_values(
                    self, agent_class.runs[1]["human_guidance"], "rerun human guidance"
                )
                files = [
                    job.job_dir / "approval_packages" / "decision_log.jsonl",
                    job.job_dir / "approval_packages" / "v2" / "package.json",
                    job.job_dir / "approval_packages" / "v2" / "report.md",
                    job.job_dir / "approval_packages" / "v2" / "incident.json",
                ]
                for path in files:
                    self.assertTrue(path.is_file(), path)
                    assert_no_planted_values(
                        self, path.read_text(encoding="utf-8"), path.name
                    )


if __name__ == "__main__":
    unittest.main()
