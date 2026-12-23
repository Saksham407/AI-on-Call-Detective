import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class LicenseTests(unittest.TestCase):
    def test_project_has_license_and_third_party_list(self):
        license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT License", license_text)
        self.assertIn("Permission is hereby granted", license_text)
        third_party = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
        requirements = [
            ROOT / "agent" / "requirements.txt",
            ROOT / "platform" / "agent" / "requirements.txt",
            ROOT / "platform" / "api" / "requirements.txt",
            ROOT / "platform" / "ingestion" / "requirements.txt",
        ]
        packages = set()
        for path in requirements:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                match = re.match(r"([A-Za-z0-9_.\-]+)(?:\[[^\]]+\])?", line)
                if match:
                    packages.add(match.group(1).lower())
        rendered = third_party.lower()
        for package in sorted(packages):
            with self.subTest(package=package):
                self.assertIn(package, rendered)
        for licence in ("MIT", "Apache-2.0", "LGPL-3.0-only", "BSD-3-Clause"):
            self.assertIn(licence, third_party)


if __name__ == "__main__":
    unittest.main()
