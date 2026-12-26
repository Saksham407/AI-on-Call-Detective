import json
import os
import re
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None


PROFILE_FILENAMES = (
    "platform_profile.yaml",
    "platform_profile.yml",
    "platform_profile.json",
)
SAFE_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
SAFE_SQL_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def default_profile_path():
    return Path(__file__).resolve().parent.parent / "config" / "platform_profile.yaml"


def _read_profile_file(path):
    text = Path(path).read_text(encoding="utf-8")
    if Path(path).suffix.lower() == ".json":
        data = json.loads(text)
    else:
        if yaml is None:
            raise RuntimeError(
                "PyYAML is required to read YAML platform profiles; use JSON or install PyYAML"
            )
        data = yaml.safe_load(text)
    return data if isinstance(data, dict) else {}


class PlatformProfile:
    def __init__(self, data=None, path=None):
        self.data = data if isinstance(data, dict) else {}
        self.source_path = Path(path) if path else None

    def get(self, dotted, default=None):
        node = self.data
        for part in str(dotted or "").split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def section(self, name):
        value = self.get(name)
        return value if isinstance(value, dict) else {}

    def _list(self, dotted):
        value = self.get(dotted)
        if isinstance(value, (list, tuple)):
            return [str(item) for item in value if item is not None]
        return []

    @property
    def name(self):
        return str(self.get("name") or self.pipeline_name or "platform")

    @property
    def pipeline_name(self):
        return str(self.get("pipeline.name") or self.get("pipeline.service") or "")

    @property
    def pipeline_service(self):
        return str(self.get("pipeline.service") or self.get("pipeline.name") or "")

    @property
    def pipeline_job_name(self):
        return str(self.get("pipeline.job_name") or self.pipeline_service or "pipeline")

    def table(self, key):
        return str(self.get(f"tables.{key}") or "")

    def tables(self):
        value = self.get("tables")
        return dict(value) if isinstance(value, dict) else {}

    def schemas(self):
        return self._list("schemas")

    @property
    def dimensions(self):
        return self._list("dimensions")

    @property
    def quantity(self):
        return str(self.get("metric_standard.quantity") or "")

    @property
    def metric_standard(self):
        return self.section("metric_standard")

    def metric_signal_names(self):
        return self._list("metric_standard.signal_names")

    def metric_signal_terms(self):
        return self._list("metric_standard.signal_name_terms")

    def metric_date_labels(self):
        return self._list("metric_standard.date_labels")

    def metric_layer_aliases(self):
        value = self.get("metric_standard.layer_aliases")
        if not isinstance(value, dict):
            return {}
        aliases = {}
        for layer, names in value.items():
            aliases[str(layer)] = [str(name) for name in (names or [])]
        return aliases

    def metric_layers(self):
        value = self.get("metric_standard.layers")
        return [dict(item) for item in value if isinstance(item, dict)] if isinstance(value, list) else []

    def source_range_queries(self):
        return self._list("metric_standard.date_range_queries")

    @property
    def quality_checks_query(self):
        return str(self.get("quality.quality_checks_query") or "").strip()

    @property
    def failed_checks_query(self):
        return str(self.get("quality.failed_checks_query") or "").strip()

    @property
    def config_primary(self):
        return str(self.get("config.primary") or "config.yaml")

    @property
    def config_directory_listing_name(self):
        return str(self.get("config.directory_listing_name") or ".")

    def expected_change_sources(self):
        return self._list("config.expected_change.sources")

    def expected_change_file_hints(self):
        return self._list("config.expected_change.file_hints")

    def expected_change_files(self):
        return self._list("config.expected_change.files")

    def expected_change_terms(self):
        return self._list("config.expected_change.terms")

    @property
    def run_history_metrics(self):
        value = self.get("run_history_metrics")
        if not isinstance(value, dict):
            return {}
        volume = value.get("volume")
        return {
            "duration": str(value.get("duration") or ""),
            "volume": [str(item) for item in volume] if isinstance(volume, list) else [],
        }

    @property
    def signal_priorities(self):
        value = self.get("signal_priorities")
        if not isinstance(value, dict):
            return {}
        priorities = {}
        for key, item in value.items():
            try:
                priorities[str(key)] = int(item)
            except (TypeError, ValueError):
                continue
        return priorities

    def job_failure_signals(self):
        return self._list("job_failure_signals")

    def path(self, key, default=""):
        value = self.get(f"paths.{key}")
        return str(value) if value else default

    def identifier(self, value, default=""):
        text = str(value or default).strip()
        if text and SAFE_IDENTIFIER_RE.match(text):
            return text
        return ""

    def sql_identifier(self, value, default=""):
        text = str(value or default).strip()
        if text and SAFE_SQL_IDENTIFIER_RE.match(text):
            return text
        return ""


def load_platform_profile(
    workspace_root=None,
    platform_root=None,
    bundle_dir=None,
    explicit=None,
):
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    env_path = os.environ.get("PLATFORM_PROFILE")
    if env_path:
        candidates.append(Path(env_path))
    if bundle_dir:
        root = Path(bundle_dir)
        for filename in PROFILE_FILENAMES:
            candidates.append(root / filename)
            candidates.append(root / "config" / filename)
    if workspace_root:
        root = Path(workspace_root)
        for filename in PROFILE_FILENAMES:
            candidates.append(root / "config" / filename)
            candidates.append(root / filename)
    if platform_root:
        root = Path(platform_root)
        for filename in PROFILE_FILENAMES:
            candidates.append(root / "config" / filename)
            candidates.append(root / filename)
    candidates.append(default_profile_path())
    for candidate in candidates:
        try:
            if candidate.is_file():
                return PlatformProfile(_read_profile_file(candidate), candidate)
        except (OSError, ValueError, RuntimeError):
            continue
    return PlatformProfile({}, None)
