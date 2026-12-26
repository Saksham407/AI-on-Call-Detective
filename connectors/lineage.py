from connectors.base import Connector
from safety.paths import PathAccessError, read_text_readonly

try:
    import yaml
except ImportError:
    yaml = None


class LineageConnector(Connector):
    name = "lineage"
    description = "Read the masked dataset and field lineage document."
    argument_schema = {
        "type": "object",
        "properties": {
            "dataset": {"type": "string"},
            "entity": {"type": "string"},
            "path": {"type": "string"},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        configured = self.profile.path("lineage", "docs/lineage.yaml").replace("\\", "/")
        parent = configured.rsplit("/", 1)[0] if "/" in configured else ""
        filename = configured.rsplit("/", 1)[-1]
        path_arg = arguments.get("path") or filename
        if path_arg in {"lineage.yaml", configured, filename}:
            path_arg = filename
        target = self._platform_path(path_arg, parent, allow_missing=True)
        expected = (self.context.platform_root / configured).resolve()
        if target != expected:
            raise PathAccessError(f"only configured lineage path {configured} may be read")
        if not target.is_file():
            raise FileNotFoundError(str(target))
        text, truncated = read_text_readonly(target, max_bytes=262144)
        parsed = None
        if yaml is not None:
            try:
                parsed = yaml.safe_load(text)
            except Exception:
                parsed = None
        payload = {
            "path": target.relative_to(self.context.platform_root.resolve()).as_posix(),
            "truncated": truncated,
        }
        if parsed is not None:
            data = parsed
            selector = arguments.get("dataset") or arguments.get("entity")
            if selector and isinstance(data, dict):
                datasets = data.get("datasets")
                if isinstance(datasets, list):
                    filtered = [
                        item
                        for item in datasets
                        if isinstance(item, dict) and item.get("name") == selector
                    ]
                    data = {**data, "datasets": filtered}
            payload["format"] = "yaml"
            payload["data"] = data
        else:
            payload["format"] = "text"
            payload["raw"] = text
        return payload
