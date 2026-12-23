import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.playbooks import (
    FALLBACK_ID,
    PLAYBOOKS_DIR,
    MAX_SELECTED_PLAYBOOKS,
    PlaybookLibrary,
    Playbook,
    playbook_context,
    select_playbooks,
)
from agent.state_machine import IncidentAgent
from agent.config import AgentSettings
from agent.schemas import FailureDomain, TokenUsage
from agent.llm import LLMResponse

EXPECTED_FILES = {
    "data_pipeline.yaml",
    "schema_data_contract.yaml",
    "sql_transformation.yaml",
    "gcp_degradation_misconfiguration.yaml",
    "auth_permissions_connectivity.yaml",
    "infrastructure_config_change.yaml",
    "api_rate_limit_dependency.yaml",
    "data_quality_source_data.yaml",
    "framework_application_code.yaml",
    "generic_fallback.yaml",
}

FORBIDDEN_GENERIC_TERMS = (
    "orbit_freight",
    "nova_post",
    "crest_courier",
    "holiday",
    "inc-2026",
    "raw.shipments",
    "marts.daily_delivery_summary",
    "ops.pipeline_runs",
    "permission denied for table",
    "insufficientprivil",
)


class PlaybookLibraryTests(unittest.TestCase):
    def test_failure_domain_enum_covers_required_categories(self):
        self.assertEqual(
            {item.value for item in FailureDomain},
            {
                "data_pipeline",
                "schema_contract",
                "sql_transformation",
                "gcp_service_config",
                "auth_permissions_connectivity",
                "infrastructure_config_change",
                "api_rate_limit_dependency",
                "data_quality",
                "application_code",
                "unknown",
            },
        )
        self.assertEqual(FailureDomain("data"), FailureDomain.data_pipeline)
        self.assertEqual(
            FailureDomain("configuration"), FailureDomain.infrastructure_config_change
        )
        with self.assertRaises(ValueError):
            FailureDomain("not_a_domain")
        library = PlaybookLibrary()
        for playbook in library.load().values():
            with self.subTest(playbook=playbook.id):
                self.assertIsInstance(playbook.failure_domain, FailureDomain)
                for hypothesis in playbook.competing_hypotheses:
                    self.assertIsInstance(hypothesis.failure_domain, FailureDomain)

    def test_all_failure_classes_are_present_and_valid(self):
        library = PlaybookLibrary()
        playbooks = library.load()
        self.assertEqual(
            {f"{name}.yaml" for name in playbooks}, EXPECTED_FILES
        )
        for playbook_id, playbook in playbooks.items():
            with self.subTest(playbook=playbook_id):
                self.assertIsInstance(playbook, Playbook)
                self.assertEqual(playbook.id, playbook_id)
                self.assertGreaterEqual(playbook.version, 1)
                self.assertGreaterEqual(len(playbook.competing_hypotheses), 2)
                self.assertTrue(playbook.symptom_features)
                self.assertTrue(playbook.look_alike_causes)
                self.assertTrue(playbook.severity_hints)
                self.assertTrue(playbook.missing_to_report)
                self.assertTrue(playbook.symptom_vs_cause)
                orders = [step.order for step in playbook.evidence_to_collect]
                self.assertEqual(orders, sorted(orders))
                for hypothesis in playbook.competing_hypotheses:
                    self.assertTrue(hypothesis.confirming_test.connector)
                    self.assertTrue(hypothesis.confirming_test.description)
                    self.assertTrue(hypothesis.confirming_test.expected)
                    self.assertTrue(hypothesis.disproving_test.connector)
                    self.assertTrue(hypothesis.disproving_test.description)
                    self.assertTrue(hypothesis.disproving_test.expected)

    def test_playbooks_are_generic_and_have_no_scenario_names_or_tables(self):
        for path in sorted(PLAYBOOKS_DIR.glob("*.yaml")):
            text = path.read_text(encoding="utf-8").lower()
            for forbidden in FORBIDDEN_GENERIC_TERMS:
                with self.subTest(path=path.name, forbidden=forbidden):
                    self.assertNotIn(forbidden, text)

    def test_adding_a_failure_class_is_one_new_yaml_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path in PLAYBOOKS_DIR.glob("*.yaml"):
                shutil.copy2(path, root / path.name)
            raw = (
                "version: 1\n"
                "id: capacity_exhaustion\n"
                "title: Capacity exhaustion\n"
                "failure_domain: capacity\n"
                "description: Generic playbook for resource exhaustion.\n"
                "symptom_features:\n"
                "  - memory exhausted\n"
                "  - disk full\n"
                "competing_hypotheses:\n"
                "  - id: cap.memory\n"
                "    statement: Memory exhausted the process.\n"
                "    failure_domain: capacity\n"
                "    component_hint: worker\n"
                "    mechanism: allocation exceeds available memory\n"
                "    trigger_hint: load increase\n"
                "    prior: 0.5\n"
                "    confirming_test:\n"
                "      connector: logs\n"
                "      description: Read memory errors.\n"
                "      expected: allocation failure near onset\n"
                "    disproving_test:\n"
                "      connector: metrics\n"
                "      description: Check memory usage.\n"
                "      expected: memory within baseline\n"
                "  - id: cap.disk\n"
                "    statement: Disk filled and blocked writes.\n"
                "    failure_domain: capacity\n"
                "    component_hint: worker\n"
                "    mechanism: storage exhausted\n"
                "    trigger_hint: log growth\n"
                "    prior: 0.5\n"
                "    confirming_test:\n"
                "      connector: logs\n"
                "      description: Read disk errors.\n"
                "      expected: no space left on device\n"
                "    disproving_test:\n"
                "      connector: metrics\n"
                "      description: Check disk usage.\n"
                "      expected: disk usage within baseline\n"
                "evidence_to_collect:\n"
                "  - order: 1\n"
                "    connector: logs\n"
                "    purpose: Find resource errors.\n"
                "    arguments_hint:\n"
                "      limit: 50\n"
                "    expected_observations:\n"
                "      - resource errors\n"
                "    discriminates:\n"
                "      - cap.memory\n"
                "      - cap.disk\n"
                "look_alike_causes:\n"
                "  - Expected batch load\n"
                "symptom_vs_cause: Separate slow performance from an exhausted resource.\n"
                "severity_hints:\n"
                "  - High when workers cannot process data.\n"
                "missing_to_report:\n"
                "  - Resource usage near onset.\n"
            )
            (root / "capacity_exhaustion.yaml").write_text(raw, encoding="utf-8")
            library = PlaybookLibrary(root=root)
            self.assertIn("capacity_exhaustion", library.ids())
            self.assertEqual(library.get("capacity_exhaustion").title, "Capacity exhaustion")

    def test_invalid_playbook_and_id_mismatch_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy2(PLAYBOOKS_DIR / "generic_fallback.yaml", root / "generic_fallback.yaml")
            (root / "broken.yaml").write_text(
                "version: 1\nid: other_name\ntitle: x\n", encoding="utf-8"
            )
            with self.assertRaises((ValidationError, ValueError)):
                PlaybookLibrary(root=root).load()

    def test_selection_caps_at_two_uses_fallback_when_unsure_and_matches_features(self):
        library = PlaybookLibrary()
        selected = library.select(
            requested_ids=[
                "data_pipeline",
                "auth_permissions_connectivity",
                "sql_transformation",
            ]
        )
        self.assertEqual(len(selected), MAX_SELECTED_PLAYBOOKS)
        self.assertEqual(
            [item.id for item in selected],
            ["data_pipeline", "auth_permissions_connectivity"],
        )
        fallback = library.select(requested_ids=["does_not_exist"], symptom="something odd")
        self.assertEqual([item.id for item in fallback], [FALLBACK_ID])
        matched = library.select(symptom="permission denied and connection refused")
        self.assertEqual(
            [item.id for item in matched], ["auth_permissions_connectivity"]
        )
        context = playbook_context(selected, library=library)
        self.assertEqual(len(context["selected_playbooks"]), 2)
        rendered = json.dumps(context)
        self.assertNotIn("sql_transformation", rendered)
        self.assertLess(len(rendered), 6000)
        brief = playbook_context(selected, library=library, detail="brief")
        self.assertLess(len(json.dumps(brief)), 2500)
        self.assertLess(len(json.dumps(library.catalog())), 2200)


class FakeTriageClient:
    def __init__(self, triage_payload):
        self.triage_payload = triage_payload
        self.calls = 0
        self.message_log = []

    def chat(self, messages, **kwargs):
        self.calls += 1
        self.message_log.append(messages)
        if self.calls == 1:
            content = json.dumps(self.triage_payload)
        else:
            content = "not json"
        return LLMResponse(
            content=content,
            usage=TokenUsage(prompt_tokens=5, completion_tokens=5, total_tokens=10),
            latency_ms=1.0,
            model="fake-model",
            raw={},
        )


class PlaybookAgentIntegrationTests(unittest.TestCase):
    def test_triage_selects_at_most_two_and_only_selected_are_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeTriageClient(
                {
                    "incident_summary": "Access errors observed.",
                    "primary_symptom": "permission denied",
                    "affected_components": ["orders"],
                    "initial_hypothesis_areas": ["security", "configuration"],
                    "recommended_connectors": ["logs"],
                    "playbook_ids": [
                        "auth_permissions_connectivity",
                        "data_pipeline",
                        "sql_transformation",
                    ],
                }
            )
            settings = AgentSettings(
                model="fake-model",
                workspace_root=Path(tmp),
                platform_root=Path(tmp) / "platform",
                runtime_repo=Path(tmp) / "runtime" / "platform-repo",
                artifacts_dir=Path(tmp) / "platform" / "artifacts",
                token_budget=200000,
                diagnosis_reserve_tokens=1000,
                max_tokens=512,
            )
            agent = IncidentAgent(
                settings=settings,
                llm=client,
                connector_registry={},
                trace_path=Path(tmp) / "trace.jsonl",
            )
            result = agent.run(
                {
                    "incident_id": "INC-PLAYBOOK-1",
                    "services": ["orders"],
                    "symptom": "permission denied",
                    "window": {
                        "start": "2026-01-01T00:00:00Z",
                        "end": "2026-01-01T00:10:00Z",
                    },
                }
            )
            triage_event = next(event for event in result.trace_events if event.step == "TRIAGE")
            self.assertEqual(
                triage_event.attributes["playbooks_selected"],
                ["auth_permissions_connectivity", "data_pipeline"],
            )
            self.assertFalse(triage_event.attributes["playbook_fallback_used"])
            self.assertEqual(len(agent.selected_playbooks), 2)
            hypothesis_prompt = client.message_log[1][-1]["content"]
            self.assertIn("auth_permissions_connectivity", hypothesis_prompt)
            self.assertIn("data_pipeline", hypothesis_prompt)
            self.assertNotIn("sql_transformation", hypothesis_prompt)


if __name__ == "__main__":
    unittest.main()
