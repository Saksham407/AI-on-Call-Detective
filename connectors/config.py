from connectors.base import ArgumentError, Connector
from safety.paths import read_text_readonly, safe_list_dir

try:
    import yaml
except ImportError:
    yaml = None


class ConfigConnector(Connector):
    name = "config"
    description = "Read masked platform configuration files under platform/config."
    primary_argument = "name"
    argument_schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "path": {"type": "string"},
            "key": {"type": "string"},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        path_arg = arguments.get("path")
        name_arg = arguments.get("name")
        if path_arg is None and name_arg is None:
            path_arg = "pipeline.yaml"
        elif path_arg is None:
            path_arg = name_arg
        allowed_root = (self.context.platform_root / "config").resolve()
        try:
            target = self._platform_path(path_arg, "config", allow_directory=True)
        except FileNotFoundError:
            files = safe_list_dir(
                allowed_root,
                allowed_root=allowed_root,
                workspace_root=self.context.workspace_root,
                limit=100,
            ) if allowed_root.is_dir() else []
            return {
                "available": False,
                "path": path_arg,
                "files": [item.name for item in files],
            }
        if target.is_dir():
            files = safe_list_dir(
                target,
                allowed_root=allowed_root,
                workspace_root=self.context.workspace_root,
                limit=100,
            )
            return {
                "available": True,
                "directory": True,
                "path": target.relative_to(self.context.platform_root.resolve()).as_posix(),
                "files": [item.name for item in files],
            }
        text, truncated = read_text_readonly(target, max_bytes=262144)
        relative = target.relative_to(self.context.platform_root.resolve()).as_posix()
        payload = {
            "path": relative,
            "format": "yaml",
            "data": None,
            "raw": None,
            "truncated": truncated,
        }
        parsed = None
        if yaml is not None:
            try:
                parsed = yaml.safe_load(text)
            except Exception as exc:
                payload["parse_error"] = type(exc).__name__
        if parsed is not None:
            if arguments.get("key"):
                current = parsed
                for part in arguments["key"].split("."):
                    if isinstance(current, dict) and part in current:
                        current = current[part]
                    else:
                        return {
                            **payload,
                            "key": arguments["key"],
                            "found": False,
                            "data": None,
                        }
                return {
                    **payload,
                    "key": arguments["key"],
                    "found": True,
                    "data": current,
                }
            payload["data"] = parsed
        else:
            if arguments.get("key"):
                raise ArgumentError("key lookup requires YAML parsing support")
            payload["format"] = "text"
            payload["raw"] = text
        return payload
