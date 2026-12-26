import contextlib
import copy
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
for entry in (ROOT, TESTS):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from agent.approval import (
    APPROVAL_SCHEMA_VERSION,
    DECISION_LOG_NAME,
    ApprovalConflict,
    ApprovalNotFound,
    ApprovalPackageStore,
    ApprovalValidationError,
    build_approval_package,
    compute_package_hash,
    render_approval_report,
    validate_approval_package,
    validate_decision_payload,
)
from agent.config import AgentSettings
from service.jobs import JobManager, _utc_now
from service.signals import parse_signal_payload

SIGNAL = {
    "id": "sig:approval:abc123",
    "name": "orders.freshness_minutes",
    "service": "orders-pipeline",
    "asset": "marts.orders_summary",
    "timestamp": "2026-12-23T11:06:16Z",
    "value": 95.0,
    "labels": {"run_id": "run-123"},
    "attributes": {"severity": "warning", "message": "orders summary is stale"},
}


def sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tree_hashes(root, exclude=None):
    root = Path(root).resolve()
    exclude = Path(exclude).resolve() if exclude else None
    output = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if exclude is not None and (path == exclude or exclude in path.parents):
            continue
        rel = path.relative_to(root).as_posix()
        output[rel] = sha_file(path)
    return output


def make_diagnosis_dict(version=1, include_option=True, config_file="config/pipeline.yaml"):
    evidence = [
        {
            "id": "ev:config:1",
            "source": "config",
            "arguments": {"name": config_file},
            "timestamp": "2026-01-01T00:00:01Z",
            "sha256": "1" * 64,
            "injection_flags": [],
            "masked_content": {
                "path": config_file,
                "format": "yaml",
                "data": {"quality": {"min_summary_rows": 50000}},
            },
        },
        {
            "id": "ev:git_diff:1",
            "source": "git_diff",
            "arguments": {"commit": "abc123", "path": config_file},
            "timestamp": "2026-01-01T00:00:02Z",
            "sha256": "2" * 64,
            "injection_flags": [],
            "masked_content": {
                "commit": "abc123",
                "paths": [config_file],
                "diff": "--- a/config/pipeline.yaml\n+++ b/config/pipeline.yaml\n@@ -1 +1 @@\n-  min_summary_rows: 100\n+  min_summary_rows: 50000\n",
            },
        },
    ]
    options = []
    if include_option:
        options = [
            {
                "id": "opt-1",
                "type": "config",
                "title": f"Revert quality.min_summary_rows (v{version})",
                "target_file": config_file,
                "target_setting": "quality.min_summary_rows",
                "diff": (
                    "NOT APPLIED\n"
                    "--- a/config/pipeline.yaml\n"
                    "+++ b/config/pipeline.yaml\n"
                    "@@ -1 +1 @@\n"
                    "-  min_summary_rows: 50000\n"
                    "+  min_summary_rows: 100\n"
                ),
                "diff_label": "NOT APPLIED",
                "applied": False,
                "why": f"Version {version} diagnosis: revert the raised threshold.",
                "risks": ["Lowering the threshold may hide real data-quality regressions."],
                "impacted_components": ["raw.orders", "marts.orders_summary"],
                "validation_steps": ["Re-run the quality check and confirm it passes."],
                "rollback_steps": ["Restore quality.min_summary_rows to 50000."],
                "if_nothing_done": "The quality check remains failed on every run.",
                "citations": [
                    {
                        "field": "why",
                        "claim": "Revert the raised threshold.",
                        "evidence_ids": ["ev:config:1"],
                        "evidence_quote": "min_summary_rows",
                    },
                    {
                        "field": "risks[0]",
                        "claim": "Lowering threshold risk.",
                        "evidence_ids": ["ev:config:1"],
                        "evidence_quote": "min_summary_rows",
                    },
                ],
                "evidence_ids": ["ev:config:1", "ev:git_diff:1"],
                "safe": True,
                "unsafe_reason": "",
                "diff_withheld": False,
                "temp_copy_check": {
                    "checked": True,
                    "applies": True,
                    "temp_copy_only": True,
                    "real_repo_unchanged": True,
                    "target_file": config_file,
                    "detail": "checked on temporary copy",
                },
            }
        ]
    return {
        "incident_id": parse_signal_payload(SIGNAL)["incident_id"],
        "trace_id": f"trc-run-{version}",
        "generated_at": "2026-01-01T00:01:00Z",
        "verdict": "confirmed",
        "failure_domain": "infrastructure_config_change",
        "severity": "high",
        "root_cause": {
            "summary": f"Version {version}: raised quality threshold failed the check.",
            "component": config_file,
            "mechanism": "quality.min_summary_rows changed from 100 to 50000",
            "trigger": "config commit",
            "onset_at": "2026-01-01T00:00:01Z",
            "evidence_ids": ["ev:config:1", "ev:git_diff:1"],
            "evidence_quote": "min_summary_rows",
        },
        "causal_chain": [],
        "timeline": [
            {
                "timestamp": "2026-01-01T00:00:01Z",
                "phase": "onset",
                "description": "threshold changed in config",
                "service": "orders-pipeline",
                "asset": "marts.orders_summary",
                "evidence_ids": ["ev:git_diff:1"],
                "evidence_quote": "min_summary_rows",
                "confidence": 0.9,
            }
        ],
        "affected_assets": [
            {
                "asset": "marts.orders_summary",
                "service": "orders-pipeline",
                "impact": "quality check failed",
                "first_seen": "2026-01-01T00:00:01Z",
                "evidence_ids": ["ev:config:1"],
                "evidence_quote": "min_summary_rows",
            }
        ],
        "confidence": {
            "level": "high",
            "score": 0.9,
            "reasons": ["Config change and diff show the threshold change."],
        },
        "rejected_hypotheses": [
            {
                "hypothesis_id": "hyp-source",
                "statement": "Upstream source volume dropped.",
                "failure_domain": "data_pipeline",
                "component": "orders-pipeline",
                "reason_rejected": "Source volume did not drop.",
                "contradicting_evidence_ids": ["ev:config:1"],
                "score_at_rejection": 0.1,
                "evidence_quote": "min_summary_rows",
            }
        ],
        "missing_evidence": [],
        "recommendations": options,
        "next_checks": [],
        "evidence": evidence,
        "metadata": {
            "generator": "fake-model",
            "tokens_used": 10,
            "tokens_by_step": {},
        },
    }


class StubDiagnosis:
    def __init__(self, data):
        self.data = copy.deepcopy(data)
        self.evidence = self.data.get("evidence") or []
        self.verdict = SimpleNamespace(value=self.data.get("verdict"))
        self.failure_domain = SimpleNamespace(value=self.data.get("failure_domain"))
        self.severity = SimpleNamespace(value=self.data.get("severity"))
        confidence = self.data.get("confidence") or {}
        self.confidence = SimpleNamespace(
            level=SimpleNamespace(value=confidence.get("level"))
        )

    def model_dump(self, mode="json"):
        return copy.deepcopy(self.data)


def make_agent_class(results):
    class RecordingAgent:
        runs = []
        instances = []

        def __init__(
            self,
            settings=None,
            trace_path=None,
            record_responses_path=None,
            bundle_dir=None,
            **kwargs,
        ):
            self.settings = settings
            self.trace_path = Path(trace_path) if trace_path else None
            self.record_responses_path = (
                Path(record_responses_path) if record_responses_path else None
            )
            self.bundle_dir = bundle_dir
            self.state = SimpleNamespace(value="DIAGNOSE")
            self.hypotheses = []
            self.evidence_store = {}
            self.evidence_order = []
            self.tool_calls = 0
            self.tokens_used = 0
            self.stopped_reason = "completed"
            self.trace = SimpleNamespace(
                trace_id=f"trc-rec-{len(RecordingAgent.runs) + 1}",
                events=[],
            )
            if self.trace_path is not None:
                self.trace_path.parent.mkdir(parents=True, exist_ok=True)
                self.trace_path.write_text(
                    json.dumps({"type": "trace_start", "trace_id": self.trace.trace_id})
                    + "\n",
                    encoding="utf-8",
                )
            if self.record_responses_path is not None:
                self.record_responses_path.parent.mkdir(parents=True, exist_ok=True)
                self.record_responses_path.write_text("", encoding="utf-8")
            RecordingAgent.instances.append(self)

        def run(self, incident, human_guidance=None):
            RecordingAgent.runs.append(
                {
                    "incident": incident,
                    "human_guidance": human_guidance,
                    "trace_path": str(self.trace_path) if self.trace_path else None,
                }
            )
            index = min(len(RecordingAgent.runs) - 1, len(results) - 1)
            data = copy.deepcopy(results[index])
            diagnosis = StubDiagnosis(data)
            self.evidence_store = {
                item["id"]: item for item in (data.get("evidence") or [])
            }
            self.evidence_order = list(self.evidence_store)
            return SimpleNamespace(
                trace_id=self.trace.trace_id,
                diagnosis=diagnosis,
                trace_events=[],
                hypotheses=[],
                tool_calls=0,
                tokens_used=0,
                tokens_by_step={},
                stopped_reason="completed",
            )

        def _tokens_by_step(self):
            return {}

    return RecordingAgent


@contextlib.contextmanager
def job_flow(root, results):
    root = Path(root)
    (root / "platform" / "docs").mkdir(parents=True, exist_ok=True)
    (root / "platform" / "docs" / "lineage.yaml").write_text(
        "sources: []\ndatasets:\n  - name: marts.orders_summary\n    layer: mart\n    upstream: []\n",
        encoding="utf-8",
    )
    agent_class = make_agent_class(results)
    with patch.dict(os.environ, {"WORKSPACE_ROOT": str(root)}, clear=False):
        with patch(
            "service.jobs.AgentSettings.from_env",
            side_effect=lambda **kwargs: AgentSettings(
                model="fake-model", workspace_root=root
            ),
        ):
            with patch("service.jobs.IncidentAgent", agent_class):
                manager = JobManager()
                job = manager.submit(SIGNAL)
                deadline = time.time() + 5
                while job.status in ("queued", "running") and time.time() < deadline:
                    time.sleep(0.01)
                yield manager, job, agent_class


class ApprovalPackageFormatTests(unittest.TestCase):
    def test_package_json_schema_and_report_structure(self):
        incident = parse_signal_payload(SIGNAL)
        diagnosis = make_diagnosis_dict(version=1)
        package = build_approval_package(
            job_id="job-test-1",
            incident=incident,
            diagnosis=diagnosis,
            evidence=diagnosis["evidence"],
            hypotheses=[],
            trace_id="trc-test-1",
            trace_link="/jobs/job-test-1/trace?version=1",
            trace_path="runtime/agent_runs/job-test-1/approval_packages/v1/trace.jsonl",
            report_path="runtime/agent_runs/job-test-1/approval_packages/v1/report.md",
            version=1,
        )
        self.assertEqual(package["schema_version"], APPROVAL_SCHEMA_VERSION)
        self.assertEqual(package["package_version"], 1)
        self.assertEqual(len(package["package_hash"]), 64)
        self.assertEqual(package["package_hash"], compute_package_hash(package))
        for key in (
            "summary",
            "incident",
            "timeline",
            "evidence",
            "rejected_causes",
            "options",
            "risks",
            "trace_link",
        ):
            self.assertIn(key, package)
        self.assertEqual(package["summary"]["what_broke"], diagnosis["root_cause"]["summary"])
        self.assertIn("quality.min_summary_rows", package["summary"]["why"])
        self.assertTrue(package["summary"]["what_to_change"])
        self.assertEqual(package["summary"]["confidence"]["level"], "high")
        self.assertEqual(package["options"][0]["applied"], False)
        self.assertEqual(package["risks"][0]["option_id"], "opt-1")
        self.assertEqual(package["rejected_causes"][0]["hypothesis_id"], "hyp-source")
        self.assertTrue(validate_approval_package(package))

        report = render_approval_report(package)
        summary_index = report.index("## One-screen summary")
        for section in (
            "## Incident",
            "## Timeline",
            "## Evidence",
            "## Rejected causes",
            "## Options",
            "## Risks",
            "## Trace link",
        ):
            self.assertGreater(report.index(section), summary_index, section)
        for phrase in ("What broke", "Why", "What to change", "Confidence"):
            self.assertIn(phrase, report[:summary_index + 1200])
        self.assertIn("NOT APPLIED", report)
        self.assertIn("min_summary_rows", report)
        self.assertIn("/jobs/job-test-1/trace?version=1", report)
        self.assertIn("applied=False", report)

    def test_tampered_or_applied_package_is_rejected(self):
        diagnosis = make_diagnosis_dict()
        package = build_approval_package(
            job_id="job-test-2",
            incident=parse_signal_payload(SIGNAL),
            diagnosis=diagnosis,
            version=1,
        )
        tampered = copy.deepcopy(package)
        tampered["summary"]["why"] = "changed"
        with self.assertRaises(ApprovalConflict):
            validate_approval_package(tampered)
        bad_option = copy.deepcopy(package)
        bad_option["options"][0]["applied"] = True
        bad_option["package_hash"] = compute_package_hash(bad_option)
        with self.assertRaises(ApprovalValidationError):
            validate_approval_package(bad_option)
        with self.assertRaises(ApprovalValidationError):
            validate_decision_payload({"decision": "approve"})
        with self.assertRaises(ApprovalValidationError):
            validate_decision_payload(
                {"decision": "send_back", "reviewer": "alice", "comment": " "}
            )


class ApprovalGateTests(unittest.TestCase):
    def test_approve_records_decision_only_and_changes_no_file_or_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with job_flow(root, [make_diagnosis_dict(version=1)]) as (manager, job, _agent):
                config_path = root / "platform" / "config" / "pipeline.yaml"
                config_path.parent.mkdir(parents=True, exist_ok=True)
                config_path.write_text(
                    "quality:\n  min_summary_rows: 50000\n", encoding="utf-8"
                )
                notes_path = root / "platform" / "docs" / "investigated.md"
                notes_path.write_text("investigated evidence file\n", encoding="utf-8")
                db_path = root / "platform" / "data" / "warehouse.db"
                db_path.parent.mkdir(parents=True, exist_ok=True)
                connection = sqlite3.connect(db_path)
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS quality_checks (name TEXT, passed INTEGER)"
                )
                connection.execute(
                    "DELETE FROM quality_checks WHERE name = 'summary_populated'"
                )
                connection.execute(
                    "INSERT INTO quality_checks VALUES ('summary_populated', 0)"
                )
                connection.commit()
                connection.close()

                self.assertEqual(job.status, "completed")
                package = manager.get_approval_package(job.id)
                self.assertEqual(package["package_version"], 1)
                package_path = job.job_dir / "approval_packages" / "v1" / "package.json"
                report_path = job.job_dir / "approval_packages" / "v1" / "report.md"
                self.assertTrue(package_path.is_file())
                self.assertTrue(report_path.is_file())
                package_hash_before = sha_file(package_path)
                report_before = sha_file(report_path)
                outside_before = tree_hashes(root, exclude=job.job_dir)
                config_before = sha_file(config_path)
                notes_before = sha_file(notes_path)
                db_before = sha_file(db_path)
                connection = sqlite3.connect(db_path)
                rows_before = connection.execute(
                    "SELECT name, passed FROM quality_checks ORDER BY name"
                ).fetchall()
                connection.close()

                response = manager.submit_approval_decision(
                    job.id,
                    {
                        "decision": "approve",
                        "reviewer": "alice",
                        "comment": "Approved for manual application later.",
                        "package_hash": package["package_hash"],
                    },
                )
                self.assertEqual(response["decision_status"], "approved")
                self.assertEqual(response["decision"]["decision"], "approve")
                self.assertEqual(response["decision"]["reviewer"], "alice")
                self.assertEqual(
                    response["decision"]["package_hash"], package["package_hash"]
                )
                self.assertTrue(response["decision"]["time"])
                self.assertFalse(response["applied"])
                self.assertFalse(response["executed"])
                self.assertFalse(response["rerun"])
                self.assertTrue(response["nothing_applied"])
                self.assertEqual(response["files_modified"], [])
                self.assertEqual(response["tables_modified"], [])
                self.assertEqual(response["executed_actions"], [])

                self.assertEqual(sha_file(package_path), package_hash_before)
                self.assertEqual(sha_file(report_path), report_before)
                self.assertEqual(tree_hashes(root, exclude=job.job_dir), outside_before)
                self.assertEqual(sha_file(config_path), config_before)
                self.assertEqual(sha_file(notes_path), notes_before)
                self.assertEqual(sha_file(db_path), db_before)
                connection = sqlite3.connect(db_path)
                rows_after = connection.execute(
                    "SELECT name, passed FROM quality_checks ORDER BY name"
                ).fetchall()
                connection.close()
                self.assertEqual(rows_after, rows_before)

                log_path = (
                    job.job_dir / "approval_packages" / DECISION_LOG_NAME
                )
                self.assertTrue(log_path.is_file())
                self.assertEqual(
                    log_path.resolve().is_relative_to(job.job_dir.resolve()), True
                )
                lines = [
                    json.loads(line)
                    for line in log_path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                self.assertEqual(len(lines), 1)
                self.assertEqual(lines[0]["reviewer"], "alice")
                self.assertEqual(lines[0]["package_hash"], package["package_hash"])
                self.assertEqual(lines[0]["decision"], "approve")
                self.assertTrue(lines[0]["time"])

                view = manager.get_approval_package(job.id)
                self.assertEqual(view["decision_status"], "approved")
                self.assertTrue(all(option["applied"] is False for option in view["options"]))
                self.assertFalse(view["applied"])
                self.assertFalse(view["executed"])
                self.assertEqual(view["package_hash"], compute_package_hash(view))

                with self.assertRaises(ApprovalConflict):
                    manager.submit_approval_decision(
                        job.id, {"decision": "reject", "reviewer": "bob"}
                    )
                with self.assertRaises(ApprovalNotFound):
                    manager.get_approval_package("missing-job")

    def test_reject_and_hash_mismatch_are_recorded_without_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with job_flow(root, [make_diagnosis_dict(version=1)]) as (manager, job, _agent):
                package = manager.get_approval_package(job.id)
                with self.assertRaises(ApprovalConflict):
                    manager.submit_approval_decision(
                        job.id,
                        {
                            "decision": "approve",
                            "reviewer": "alice",
                            "package_hash": "0" * 64,
                        },
                    )
                self.assertEqual(manager.list_approval_decisions(job.id), [])
                response = manager.submit_approval_decision(
                    job.id,
                    {"decision": "reject", "reviewer": "bob", "comment": "Not the right fix."},
                )
                self.assertEqual(response["decision_status"], "rejected")
                self.assertFalse(response["applied"])
                self.assertFalse(response["executed"])
                decisions = manager.list_approval_decisions(job.id)
                self.assertEqual(len(decisions), 1)
                self.assertEqual(decisions[0]["decision"], "reject")
                self.assertEqual(decisions[0]["reviewer"], "bob")
                self.assertEqual(decisions[0]["package_hash"], package["package_hash"])

    def test_send_back_reruns_with_guidance_and_creates_new_package_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            results = [make_diagnosis_dict(version=1), make_diagnosis_dict(version=2)]
            with job_flow(root, results) as (manager, job, agent_class):
                v1 = manager.get_approval_package(job.id)
                v1_path = job.job_dir / "approval_packages" / "v1" / "package.json"
                v1_bytes_before = v1_path.read_bytes()
                report_v1_path = job.job_dir / "approval_packages" / "v1" / "report.md"
                report_v1_before = report_v1_path.read_bytes()

                with self.assertRaises(ApprovalValidationError):
                    manager.submit_approval_decision(
                        job.id,
                        {"decision": "send_back", "reviewer": "carol", "comment": ""},
                    )
                self.assertEqual(manager.list_approval_decisions(job.id), [])

                comment = "Focus on the upstream extractor before changing the threshold."
                response = manager.submit_approval_decision(
                    job.id,
                    {
                        "decision": "send_back",
                        "reviewer": "carol",
                        "comment": comment,
                        "package_hash": v1["package_hash"],
                    },
                )
                self.assertTrue(response["rerun"])
                self.assertEqual(response["package_version"], 2)
                self.assertEqual(response["previous_package_version"], 1)
                self.assertEqual(response["previous_package_hash"], v1["package_hash"])
                self.assertNotEqual(response["package_hash"], v1["package_hash"])
                self.assertEqual(response["guidance"], comment)
                self.assertFalse(response["applied"])
                self.assertFalse(response["executed"])
                self.assertTrue(response["nothing_applied"])
                self.assertEqual(len(agent_class.runs), 2)
                self.assertIsNone(agent_class.runs[0]["human_guidance"])
                self.assertEqual(agent_class.runs[1]["human_guidance"], comment)
                self.assertIn("v2", agent_class.runs[1]["trace_path"])

                v1_after = manager.get_approval_package(job.id, version=1)
                self.assertEqual(v1_after["decision_status"], "sent_back")
                self.assertEqual(v1_path.read_bytes(), v1_bytes_before)
                self.assertEqual(report_v1_path.read_bytes(), report_v1_before)

                v2 = manager.get_approval_package(job.id)
                self.assertEqual(v2["package_version"], 2)
                self.assertEqual(v2["guidance"], comment)
                self.assertEqual(v2["previous_package_version"], 1)
                self.assertEqual(v2["previous_package_hash"], v1["package_hash"])
                self.assertIn("Version 2", v2["summary"]["what_broke"])
                self.assertEqual(v2["decision_status"], "pending_review")
                self.assertTrue(v2["options"][0]["applied"] is False)
                self.assertEqual(v2["package_hash"], compute_package_hash(v2))
                v2_path = job.job_dir / "approval_packages" / "v2" / "package.json"
                self.assertTrue(v2_path.is_file())
                v2_report = manager.get_approval_report(job.id)
                resolved, report_text, report_package = v2_report
                self.assertEqual(resolved, 2)
                self.assertIn(comment, report_text)
                self.assertEqual(report_package["package_hash"], v2["package_hash"])

                decisions = manager.list_approval_decisions(job.id)
                self.assertEqual(len(decisions), 1)
                self.assertEqual(decisions[0]["decision"], "send_back")
                self.assertEqual(decisions[0]["reviewer"], "carol")
                self.assertEqual(decisions[0]["comment"], comment)
                self.assertEqual(decisions[0]["package_hash"], v1["package_hash"])
                self.assertFalse(decisions[0]["applied"])
                self.assertFalse(decisions[0]["executed"])
                log_path = job.job_dir / "approval_packages" / DECISION_LOG_NAME
                log_entries = [
                    json.loads(line)
                    for line in log_path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                self.assertEqual(len(log_entries), 1)
                self.assertEqual(log_entries[0]["package_version"], 1)

                approved_v2 = manager.submit_approval_decision(
                    job.id,
                    {"decision": "approve", "reviewer": "dave"},
                )
                self.assertEqual(approved_v2["package_version"], 2)
                self.assertEqual(approved_v2["decision_status"], "approved")
                log_entries = [
                    json.loads(line)
                    for line in log_path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                self.assertEqual(len(log_entries), 2)
                self.assertEqual(log_entries[0]["decision_id"], decisions[0]["decision_id"])
                self.assertEqual(log_entries[1]["package_version"], 2)
                self.assertEqual(log_entries[1]["package_hash"], v2["package_hash"])

    def test_decision_log_is_append_only_under_agent_job_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with job_flow(root, [make_diagnosis_dict(version=1)]) as (manager, job, _agent):
                store = ApprovalPackageStore(job.job_dir, job_id=job.id)
                self.assertIn("approval_packages", store.decision_log_path.parts)
                self.assertTrue(
                    store.decision_log_path.resolve().is_relative_to(job.job_dir.resolve())
                )
                manager.submit_approval_decision(
                    job.id, {"decision": "approve", "reviewer": "alice"}
                )
                first_bytes = store.decision_log_path.read_bytes()
                first_line = first_bytes.decode("utf-8")
                with self.assertRaises(ApprovalConflict):
                    manager.submit_approval_decision(
                        job.id, {"decision": "reject", "reviewer": "bob"}
                    )
                self.assertEqual(store.decision_log_path.read_bytes(), first_bytes)
                self.assertEqual(
                    store.decision_log_path.read_text(encoding="utf-8"), first_line
                )


class HumanGuidanceTests(unittest.TestCase):
    def test_human_guidance_is_passed_to_the_investigation_prompts(self):
        from agent.state_machine import IncidentAgent
        from test_agent import (
            FakeClient,
            fake_connectors,
            incident_context,
            make_settings,
            success_responses,
        )

        guidance = "Prioritize checking the recent configuration change before blaming the source."
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient(success_responses())
            agent = IncidentAgent(
                settings=make_settings(tmp),
                llm=client,
                connector_registry=fake_connectors(),
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(incident_context(), human_guidance=guidance)
            self.assertEqual(result.diagnosis.verdict.value, "probable")
            self.assertIn(guidance, client.message_log[0][-1]["content"])
            self.assertIn(guidance, client.message_log[1][-1]["content"])
            guidance_events = [
                event for event in result.trace_events if event.step == "HUMAN_GUIDANCE"
            ]
            self.assertEqual(len(guidance_events), 1)
            self.assertEqual(guidance_events[0].attributes["guidance"], guidance)
            self.assertEqual(guidance_events[0].attributes["source"], "send_back_comment")


try:
    from fastapi.testclient import TestClient
    from service import api as api_module
    import service.jobs as jobs_module

    HAS_FASTAPI = True
except Exception:
    TestClient = None
    api_module = None
    jobs_module = None
    HAS_FASTAPI = False


class ApprovalApiTests(unittest.TestCase):
    @unittest.skipUnless(
        HAS_FASTAPI,
        "fastapi/httpx are not installed; endpoint logic is covered by manager tests",
    )
    def test_api_endpoints_read_package_report_and_record_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with job_flow(root, [make_diagnosis_dict(version=1)]) as (manager, job, _agent):
                previous_manager = jobs_module._manager
                jobs_module._manager = manager
                try:
                    client = TestClient(api_module.app)
                    package_response = client.get(f"/jobs/{job.id}/approval-package")
                    self.assertEqual(package_response.status_code, 200)
                    package = package_response.json()
                    self.assertEqual(package["schema_version"], APPROVAL_SCHEMA_VERSION)
                    self.assertEqual(package["package_version"], 1)
                    self.assertEqual(package["decision_status"], "pending_review")

                    report_response = client.get(f"/jobs/{job.id}/approval-package/report")
                    self.assertEqual(report_response.status_code, 200)
                    self.assertIn("## One-screen summary", report_response.text)
                    self.assertIn("NOT APPLIED", report_response.text)

                    decision_response = client.post(
                        f"/jobs/{job.id}/approval-package/decisions",
                        json={
                            "decision": "approve",
                            "reviewer": "alice",
                            "comment": "ok",
                        },
                    )
                    self.assertEqual(decision_response.status_code, 200)
                    decision = decision_response.json()
                    self.assertEqual(decision["decision_status"], "approved")
                    self.assertFalse(decision["applied"])
                    self.assertFalse(decision["executed"])

                    after = client.get(f"/approval-packages/pkg-{job.id}")
                    self.assertEqual(after.status_code, 200)
                    self.assertEqual(after.json()["decision_status"], "approved")
                    self.assertTrue(
                        all(item["applied"] is False for item in after.json()["options"])
                    )
                    log_response = client.get(
                        f"/jobs/{job.id}/approval-package/decisions"
                    )
                    self.assertEqual(log_response.status_code, 200)
                    self.assertEqual(len(log_response.json()["decisions"]), 1)
                finally:
                    jobs_module._manager = previous_manager


if __name__ == "__main__":
    unittest.main()
