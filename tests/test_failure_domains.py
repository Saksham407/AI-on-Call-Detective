import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.failure_domains import (
    FAILURE_DOMAINS_PATH,
    FailureDomainCatalog,
    infer_failure_domain_from_text,
)
from agent.incident_status import infer_failure_domain_from_text as status_infer
from agent.schemas import FailureDomain


class FailureDomainDefinitionTests(unittest.TestCase):
    def test_versioned_file_defines_every_failure_domain_by_mechanism(self):
        self.assertTrue(FAILURE_DOMAINS_PATH.is_file())
        self.assertEqual(FAILURE_DOMAINS_PATH.name, "failure_domains.yaml")
        catalog = FailureDomainCatalog()
        self.assertGreaterEqual(catalog.version, 1)
        for domain in FailureDomain:
            item = catalog.get(domain.value)
            self.assertIsNotNone(item, domain.value)
            self.assertTrue(item["title"])
            self.assertTrue(item["mechanism"])
            self.assertGreater(len(item["mechanism"]), 20)
        for name, item in catalog.domains.items():
            if name != "unknown":
                self.assertTrue(item["indicators"], name)
        self.assertIn("mechanism", catalog.description.lower())

    def test_status_inference_uses_the_versioned_catalog(self):
        catalog = FailureDomainCatalog()
        for domain in (
            "auth_permissions_connectivity",
            "schema_contract",
            "sql_transformation",
            "application_code",
            "data_quality",
        ):
            indicator = catalog.get(domain)["indicators"][0]
            self.assertEqual(catalog.infer_from_text(f"observed {indicator} event"), domain)
            self.assertEqual(
                infer_failure_domain_from_text(f"observed {indicator} event"), domain
            )
            self.assertEqual(
                status_infer(f"observed {indicator} event"), domain
            )
        self.assertEqual(catalog.infer_from_text("nothing matches here"), "unknown")

    def test_invalid_or_incomplete_domain_file_is_rejected(self):
        with self.assertRaises(ValueError):
            FailureDomainCatalog(
                data={"version": 0, "domains": {}}
            )
        with self.assertRaises(ValueError):
            FailureDomainCatalog(
                data={
                    "version": 1,
                    "domains": {
                        "data_pipeline": {
                            "title": "x",
                            "mechanism": "",
                            "indicators": [],
                        }
                    },
                }
            )
        with self.assertRaises(ValueError):
            FailureDomainCatalog(
                data={
                    "version": 1,
                    "domains": {
                        "data_pipeline": {
                            "title": "x",
                            "mechanism": "pipeline execution failed",
                            "indicators": [],
                        }
                    },
                }
            )


if __name__ == "__main__":
    unittest.main()
