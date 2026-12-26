from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

from agent.schemas import FailureDomain


FAILURE_DOMAINS_PATH = Path(__file__).resolve().parent / "playbooks" / "failure_domains.yaml"


class FailureDomainCatalog:
    def __init__(self, path=None, data=None):
        self.path = Path(path) if path else FAILURE_DOMAINS_PATH
        if data is None:
            if yaml is None:
                raise RuntimeError("PyYAML is required to load failure domain definitions")
            data = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("failure domain file must be a mapping")
        version = data.get("version")
        if not isinstance(version, int) or version < 1:
            raise ValueError("failure domain file requires a positive integer version")
        domains = data.get("domains")
        if not isinstance(domains, dict):
            raise ValueError("failure domain file requires a domains mapping")
        self.version = version
        self.description = str(data.get("description") or "")
        self.domains = {}
        for name, item in domains.items():
            if not isinstance(item, dict):
                raise ValueError(f"failure domain {name!r} must be a mapping")
            mechanism = str(item.get("mechanism") or "").strip()
            if not mechanism:
                raise ValueError(f"failure domain {name!r} requires a mechanism")
            indicators = item.get("indicators")
            self.domains[str(name)] = {
                "name": str(name),
                "title": str(item.get("title") or name),
                "mechanism": mechanism,
                "indicators": [
                    str(term).strip().lower()
                    for term in (indicators if isinstance(indicators, list) else [])
                    if str(term).strip()
                ],
            }
        missing = [item.value for item in FailureDomain if item.value not in self.domains]
        if missing:
            raise ValueError(
                "failure domain file is missing definitions: " + ", ".join(sorted(missing))
            )
        self.order = [str(name) for name in domains.keys()]

    def get(self, name):
        return self.domains.get(str(name))

    def mechanism(self, name):
        item = self.get(name)
        return item["mechanism"] if item else ""

    def prompt_summary(self):
        lines = []
        for name in self.order:
            item = self.domains[name]
            if name == "unknown":
                continue
            lines.append(f"- {name}: {item['mechanism']}")
        return "\n".join(lines)

    def infer_from_text(self, text):
        lowered = str(text or "").lower()
        for name in self.order:
            item = self.domains[name]
            if name == "unknown":
                continue
            if any(term and term in lowered for term in item["indicators"]):
                return name
        return "unknown"


def load_failure_domains(path=None):
    return FailureDomainCatalog(path=path)


def infer_failure_domain_from_text(text, catalog=None):
    catalog = catalog or load_failure_domains()
    return catalog.infer_from_text(text)
