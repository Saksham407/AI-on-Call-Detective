import json
from pathlib import Path

from connectors.base import ArgumentError, Connector
from safety.paths import (
    PathAccessError,
    PathTraversalError,
    has_traversal,
    read_text_readonly,
    resolve_safe_path,
    safe_list_dir,
)

try:
    import yaml
except ImportError:
    yaml = None

BUNDLE_PARTS = ("alerts", "logs", "metrics", "config", "history", "past_incidents")


def _read_records(path, max_bytes=262144):
    if not path.is_file():
        return []
    text, _ = read_text_readonly(path, max_bytes=max_bytes)
    if path.suffix.lower() == ".jsonl":
        records = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                item = {"raw": line}
            if isinstance(item, dict):
                records.append(item)
        return records
    try:
        payload = json.loads(text)
    except ValueError:
        return [{"raw": text}]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("records", "items", "rows", "tables"):
            if isinstance(payload.get(key), list):
                return [item for item in payload[key] if isinstance(item, dict)]
        return [payload]
    return []


def _filter_records(records, arguments, fields=("service", "level", "status", "severity", "run_id")):
    result = []
    for record in records:
        if not isinstance(record, dict):
            continue
        skip = False
        for field in fields:
            wanted = arguments.get(field)
            if wanted is not None and str(record.get(field)) != str(wanted):
                skip = True
                break
        if skip:
            continue
        contains = arguments.get("contains")
        if contains and str(contains).lower() not in json.dumps(record, default=str).lower():
            continue
        since = arguments.get("since")
        until = arguments.get("until")
        stamp = None
        for key in ("timestamp", "ts", "time", "emitted_at", "recorded_at", "started_at", "checked_at", "date"):
            if record.get(key):
                stamp = str(record[key])
                break
        if since and (not stamp or stamp < str(since)):
            continue
        if until and (not stamp or stamp > str(until)):
            continue
        result.append(record)
    return result


class BundleConnector(Connector):
    bundle_kind = "generic"
    files = ()
    directories = ()

    def __init__(self, bundle_dir, context=None, **kwargs):
        base = context or self.context_default()
        super().__init__(context=base, **kwargs)
        self.bundle_root = Path(bundle_dir).resolve()
        if not self.bundle_root.is_dir():
            raise ArgumentError("bundle directory does not exist")

    @staticmethod
    def context_default():
        from connectors.base import ConnectorContext

        return ConnectorContext.default()

    def _safe_path(self, relative):
        if relative is None:
            return None
        text = str(relative)
        if has_traversal(text):
            raise PathTraversalError("path traversal is not allowed")
        return resolve_safe_path(
            text,
            allowed_root=self.bundle_root,
            base_dirs=[self.bundle_root],
            allow_missing=True,
            allow_directory=True,
        )

    def _first_file(self, candidates):
        for name in candidates:
            path = self._safe_path(name)
            if path is not None and path.is_file():
                return path
        return None

    def _records(self):
        path = self._first_file(self.files)
        if path is None:
            for directory in self.directories:
                folder = self._safe_path(directory)
                if folder is None or not folder.is_dir():
                    continue
                files = safe_list_dir(
                    folder,
                    allowed_root=self.bundle_root,
                    suffix=None,
                    limit=50,
                )
                records = []
                for item in files:
                    if item.suffix.lower() in (".json", ".jsonl"):
                        records.extend(_read_records(item))
                    elif item.suffix.lower() in (".log", ".txt"):
                        text, _ = read_text_readonly(item, max_bytes=131072)
                        for line in text.splitlines():
                            line = line.strip()
                            if line:
                                try:
                                    parsed = json.loads(line)
                                except ValueError:
                                    parsed = {"message": line}
                                if isinstance(parsed, dict):
                                    parsed.setdefault("source_file", item.name)
                                    records.append(parsed)
                if records:
                    return records
        if path is None:
            return []
        return _read_records(path)

    def _missing(self):
        return {"available": False, "missing": True, "records": [], "row_count": 0, "truncated": False}

    def _bounded(self, records, arguments):
        limit = int(arguments.get("limit", 100))
        limit = max(1, min(limit, 500))
        truncated = len(records) > limit
        return records[:limit], truncated, limit


class BundleAlertsConnector(BundleConnector):
    name = "alerts"
    description = "Read alerts from an offline incident bundle."
    bundle_kind = "alerts"
    files = ("alerts.jsonl", "alerts.json")
    argument_schema = {
        "type": "object",
        "properties": {
            "service": {"type": "string"},
            "severity": {"type": "string"},
            "since": {"type": "string"},
            "until": {"type": "string"},
            "contains": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        if self._first_file(self.files) is None:
            return self._missing()
        records = _filter_records(self._records(), arguments, fields=("service", "severity"))
        records, truncated, _ = self._bounded(records, arguments)
        return {
            "available": True,
            "source": "bundle",
            "records": records,
            "row_count": len(records),
            "truncated": truncated,
        }


class BundleLogsConnector(BundleConnector):
    name = "logs"
    description = "Read structured logs from an offline incident bundle."
    bundle_kind = "logs"
    files = ("logs.jsonl", "logs.json", "logs/logs.jsonl")
    directories = ("logs",)
    argument_schema = {
        "type": "object",
        "properties": {
            "run_id": {"type": "string"},
            "level": {"type": "string"},
            "service": {"type": "string"},
            "event": {"type": "string"},
            "contains": {"type": "string"},
            "since": {"type": "string"},
            "until": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        records = self._records()
        if not records:
            return self._missing()
        records = _filter_records(records, arguments, fields=("run_id", "level", "service", "event"))
        records, truncated, _ = self._bounded(records, arguments)
        return {
            "available": True,
            "source": "bundle",
            "records": records,
            "row_count": len(records),
            "truncated": truncated,
        }


class BundleMetricsConnector(BundleConnector):
    name = "metrics"
    description = "Read metric observations from an offline incident bundle."
    bundle_kind = "metrics"
    files = ("metrics.jsonl", "metrics.json", "metrics/metrics.jsonl")
    directories = ("metrics",)
    argument_schema = {
        "type": "object",
        "properties": {
            "metric": {"type": "string"},
            "signal_name": {"type": "string"},
            "service": {"type": "string"},
            "asset": {"type": "string"},
            "since": {"type": "string"},
            "until": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
        },
        "additionalProperties": False,
    }

    def normalize_arguments(self, arguments):
        if "metric" in arguments and "signal_name" not in arguments:
            arguments["signal_name"] = arguments.pop("metric")
        return arguments

    def _run(self, arguments):
        records = self._records()
        if not records:
            return self._missing()
        wanted_name = arguments.get("signal_name")
        if wanted_name:
            records = [
                item
                for item in records
                if str(item.get("name") or item.get("metric") or item.get("metric_name")) == str(wanted_name)
            ]
        records = _filter_records(records, arguments, fields=("service", "asset"))
        records, truncated, _ = self._bounded(records, arguments)
        return {
            "available": True,
            "source": "bundle",
            "records": records,
            "row_count": len(records),
            "truncated": truncated,
        }


class BundleConfigConnector(BundleConnector):
    name = "config"
    description = "Read configuration files from an offline incident bundle."
    bundle_kind = "config"
    files = ("config.yaml", "config.yml", "config.json")
    directories = ("config",)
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

    def _config_dir(self):
        return self._safe_path("config")

    def _run(self, arguments):
        name = arguments.get("name") or arguments.get("path")
        directory = self._config_dir()
        if name is None:
            candidates = []
            for candidate in self.files:
                path = self._safe_path(candidate)
                if path is not None and path.is_file():
                    candidates.append(path)
            if not candidates and directory.is_dir():
                candidates = safe_list_dir(
                    directory,
                    allowed_root=self.bundle_root,
                    limit=100,
                )
            if not candidates:
                return self._missing()
            name = candidates[0].relative_to(self.bundle_root).as_posix()
        relative = str(name).replace("\\", "/")
        if directory.is_dir() and not (self.bundle_root / relative).exists():
            relative = f"config/{relative}"
        target = self._safe_path(relative)
        if target is None or not target.is_file():
            files = []
            if directory.is_dir():
                files = [
                    item.name
                    for item in safe_list_dir(directory, allowed_root=self.bundle_root, limit=100)
                ]
            return {"available": False, "path": relative, "files": files, "data": None}
        text, truncated = read_text_readonly(target, max_bytes=262144)
        payload = {
            "available": True,
            "path": target.relative_to(self.bundle_root).as_posix(),
            "format": "text",
            "data": None,
            "raw": None,
            "truncated": truncated,
        }
        parsed = None
        if target.suffix.lower() in (".yaml", ".yml") and yaml is not None:
            try:
                parsed = yaml.safe_load(text)
            except Exception as exc:
                payload["parse_error"] = type(exc).__name__
        elif target.suffix.lower() == ".json":
            try:
                parsed = json.loads(text)
            except ValueError as exc:
                payload["parse_error"] = type(exc).__name__
        if parsed is not None:
            payload["format"] = "yaml" if target.suffix.lower() in (".yaml", ".yml") else "json"
            if arguments.get("key"):
                current = parsed
                for part in str(arguments["key"]).split("."):
                    if isinstance(current, dict) and part in current:
                        current = current[part]
                    else:
                        return {
                            **payload,
                            "key": arguments["key"],
                            "found": False,
                            "data": None,
                        }
                return {**payload, "key": arguments["key"], "found": True, "data": current}
            payload["data"] = parsed
        else:
            payload["raw"] = text
        return payload


class BundleRunHistoryConnector(BundleConnector):
    name = "run_history"
    description = "Read run history records from an offline incident bundle."
    bundle_kind = "history"
    files = (
        "history/run_history.jsonl",
        "history/run_history.json",
        "history/runs.jsonl",
        "history/runs.json",
        "history.json",
    )
    argument_schema = {
        "type": "object",
        "properties": {
            "run_id": {"type": "string"},
            "pipeline_name": {"type": "string"},
            "status": {"type": "string"},
            "since": {"type": "string"},
            "until": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        records = self._records()
        if not records:
            return self._missing()
        records = _filter_records(
            records, arguments, fields=("run_id", "pipeline_name", "status")
        )
        records, truncated, _ = self._bounded(records, arguments)
        return {
            "available": True,
            "source": "bundle",
            "records": records,
            "row_count": len(records),
            "truncated": truncated,
        }


class BundleGitHistoryConnector(BundleConnector):
    name = "git_history"
    description = "Read change history records from an offline incident bundle."
    bundle_kind = "history"
    files = (
        "history/git_history.jsonl",
        "history/git_history.json",
        "history/commits.jsonl",
        "history/commits.json",
    )
    argument_schema = {
        "type": "object",
        "properties": {
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            "path": {"type": "string"},
            "grep": {"type": "string"},
            "since": {"type": "string"},
            "until": {"type": "string"},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        records = self._records()
        if not records:
            return self._missing()
        path_filter = arguments.get("path")
        if path_filter:
            records = [
                item
                for item in records
                if path_filter in json.dumps(item.get("paths") or item.get("path") or "", default=str)
                or path_filter in str(item.get("subject") or "")
            ]
        grep = arguments.get("grep")
        if grep:
            records = [
                item
                for item in records
                if str(grep).lower() in json.dumps(item, default=str).lower()
            ]
        records = _filter_records(records, arguments, fields=())
        limit = int(arguments.get("limit", 10))
        limit = max(1, min(limit, 100))
        truncated = len(records) > limit
        return {
            "available": True,
            "source": "bundle",
            "records": records[:limit],
            "row_count": len(records[:limit]),
            "truncated": truncated,
        }


class BundleGitDiffConnector(BundleConnector):
    name = "git_diff"
    description = "Read change diffs from an offline incident bundle."
    bundle_kind = "history"
    files = ("history/git_diff.json", "history/diffs.json", "history/git_diff.jsonl")
    argument_schema = {
        "type": "object",
        "properties": {
            "commit": {"type": "string"},
            "path": {"type": "string"},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        path = self._first_file(self.files)
        if path is None:
            return self._missing()
        records = _read_records(path)
        if not records:
            return self._missing()
        commit = str(arguments.get("commit") or "HEAD")
        wanted_path = arguments.get("path")
        chosen = None
        for record in records:
            keys = {str(record.get("commit")), str(record.get("hash"))}
            if commit in keys or (commit == "HEAD" and record.get("head")):
                chosen = record
                break
        if chosen is None:
            chosen = records[0] if commit == "HEAD" else None
        if chosen is None:
            return {
                "available": False,
                "commit": commit,
                "paths": [],
                "diff": "",
                "truncated": False,
            }
        diff_text = str(chosen.get("diff") or chosen.get("patch") or "")
        paths = chosen.get("paths") or []
        if wanted_path:
            paths = [item for item in paths if item == wanted_path] or [wanted_path]
        return {
            "available": True,
            "source": "bundle",
            "commit": chosen.get("commit") or chosen.get("hash") or commit,
            "paths": paths,
            "diff": diff_text,
            "truncated": bool(chosen.get("truncated")),
        }


class BundlePastIncidentsConnector(BundleConnector):
    name = "past_incidents"
    description = "Read past incident notes from an offline incident bundle as hints."
    bundle_kind = "past_incidents"
    directories = ("past_incidents",)
    primary_argument = "incident_id"
    argument_schema = {
        "type": "object",
        "properties": {
            "incident_id": {"type": "string"},
            "service": {"type": "string"},
            "query": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        folder = self._safe_path("past_incidents")
        records = []
        if folder is not None and folder.is_dir():
            files = safe_list_dir(folder, allowed_root=self.bundle_root, limit=50)
            for path in files:
                if path.suffix.lower() in (".md", ".txt"):
                    text, truncated = read_text_readonly(path, max_bytes=131072)
                    title = ""
                    for line in text.splitlines():
                        if line.startswith("# "):
                            title = line[2:].strip()
                            break
                    records.append(
                        {
                            "incident_id": path.stem,
                            "title": title,
                            "content": text,
                            "truncated": truncated,
                        }
                    )
                elif path.suffix.lower() in (".json", ".jsonl"):
                    for item in _read_records(path):
                        item.setdefault("incident_id", path.stem)
                        records.append(item)
        if not records:
            return self._missing()
        wanted_id = arguments.get("incident_id")
        if wanted_id:
            records = [
                item for item in records if str(item.get("incident_id")) == str(wanted_id)
            ]
        service_filter = str(arguments.get("service") or "").lower()
        query_filter = str(arguments.get("query") or "").lower()
        filtered = []
        for item in records:
            text = json.dumps(item, default=str).lower()
            if service_filter and service_filter not in text:
                continue
            if query_filter and query_filter not in text:
                continue
            filtered.append(item)
        limit = max(1, min(int(arguments.get("limit", 5)), 50))
        return {
            "available": True,
            "source": "bundle",
            "records": filtered[:limit],
            "row_count": len(filtered[:limit]),
            "truncated": len(filtered) > limit,
            "hint_only": True,
        }


class BundleServiceHealthConnector(BundleConnector):
    name = "service_health"
    description = "Read service health records from an offline incident bundle."
    bundle_kind = "history"
    files = (
        "service_health.jsonl",
        "service_health.json",
        "history/service_health.jsonl",
        "history/service_health.json",
    )
    argument_schema = {
        "type": "object",
        "properties": {
            "service": {"type": "string"},
            "status": {"type": "string"},
            "since": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        records = self._records()
        if not records:
            return self._missing()
        records = _filter_records(records, arguments, fields=("service", "status"))
        records, truncated, _ = self._bounded(records, arguments)
        return {
            "available": True,
            "source": "bundle",
            "records": records,
            "row_count": len(records),
            "truncated": truncated,
        }


class BundleSchemaConnector(BundleConnector):
    name = "schema"
    description = "Read schema definitions from an offline incident bundle."
    bundle_kind = "config"
    files = ("schema.json", "schema.yaml", "schema.yml", "config/schema.yaml", "config/schema.json")
    argument_schema = {
        "type": "object",
        "properties": {
            "schema": {"type": "string"},
            "table": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        path = self._first_file(self.files)
        if path is None:
            return self._missing()
        records = _read_records(path) if path.suffix.lower() == ".json" else []
        if not records:
            text, truncated = read_text_readonly(path, max_bytes=262144)
            parsed = None
            if yaml is not None:
                try:
                    parsed = yaml.safe_load(text)
                except Exception:
                    parsed = None
            if isinstance(parsed, dict):
                parsed = parsed.get("tables") or parsed.get("records") or [parsed]
            if isinstance(parsed, list):
                records = [item for item in parsed if isinstance(item, dict)]
            else:
                records = [{"raw": text, "truncated": truncated}]
        table_filter = arguments.get("table")
        schema_filter = arguments.get("schema")
        if table_filter:
            records = [
                item
                for item in records
                if str(item.get("table_name") or item.get("table") or item.get("name")) == str(table_filter)
            ]
        if schema_filter:
            records = [
                item
                for item in records
                if str(item.get("table_schema") or item.get("schema") or "") == str(schema_filter)
            ]
        records, truncated, _ = self._bounded(records, arguments)
        return {
            "available": True,
            "source": "bundle",
            "records": records,
            "row_count": len(records),
            "truncated": truncated,
        }


class BundleLineageConnector(BundleConnector):
    name = "lineage"
    description = "Read lineage metadata from an offline incident bundle."
    bundle_kind = "config"
    files = ("lineage.yaml", "lineage.yml", "lineage.json", "config/lineage.yaml")
    argument_schema = {
        "type": "object",
        "properties": {
            "dataset": {"type": "string"},
            "entity": {"type": "string"},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        path = self._first_file(self.files)
        if path is None:
            return self._missing()
        text, truncated = read_text_readonly(path, max_bytes=262144)
        parsed = None
        if path.suffix.lower() in (".yaml", ".yml") and yaml is not None:
            try:
                parsed = yaml.safe_load(text)
            except Exception:
                parsed = None
        elif path.suffix.lower() == ".json":
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
        if parsed is None:
            return {"available": True, "source": "bundle", "format": "text", "raw": text, "truncated": truncated}
        selector = arguments.get("dataset") or arguments.get("entity")
        if selector and isinstance(parsed, dict) and isinstance(parsed.get("datasets"), list):
            parsed = {
                **parsed,
                "datasets": [
                    item
                    for item in parsed["datasets"]
                    if isinstance(item, dict) and item.get("name") == selector
                ],
            }
        return {"available": True, "source": "bundle", "format": "yaml", "data": parsed, "truncated": truncated}


class BundlePermissionsConnector(BundleConnector):
    name = "permissions"
    description = "Read role privilege records from an offline incident bundle."
    bundle_kind = "config"
    files = ("permissions.jsonl", "permissions.json", "config/permissions.json")
    argument_schema = {
        "type": "object",
        "properties": {
            "tables": {"type": "array"},
            "roles": {"type": "array"},
            "role": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        records = self._records()
        if not records:
            return self._missing()
        roles = list(arguments.get("roles") or [])
        if arguments.get("role"):
            roles.append(arguments["role"])
        if roles:
            records = [item for item in records if str(item.get("role")) in set(roles)]
        tables = list(arguments.get("tables") or [])
        if tables:
            records = [item for item in records if str(item.get("table")) in set(tables)]
        records, truncated, _ = self._bounded(records, arguments)
        return {
            "available": True,
            "source": "bundle",
            "records": records,
            "row_count": len(records),
            "truncated": truncated,
            "tables": sorted({str(item.get("table")) for item in records if item.get("table")}),
            "roles": sorted({str(item.get("role")) for item in records if item.get("role")}),
        }


BUNDLE_CONNECTOR_CLASSES = {
    "alerts": BundleAlertsConnector,
    "logs": BundleLogsConnector,
    "metrics": BundleMetricsConnector,
    "config": BundleConfigConnector,
    "run_history": BundleRunHistoryConnector,
    "git_history": BundleGitHistoryConnector,
    "git_diff": BundleGitDiffConnector,
    "past_incidents": BundlePastIncidentsConnector,
    "service_health": BundleServiceHealthConnector,
    "schema": BundleSchemaConnector,
    "lineage": BundleLineageConnector,
    "permissions": BundlePermissionsConnector,
}


def load_bundle_connectors(bundle_dir, context=None):
    root = Path(bundle_dir).resolve()
    if not root.is_dir():
        raise ArgumentError("bundle directory does not exist")
    connectors = {}
    for name, connector_class in BUNDLE_CONNECTOR_CLASSES.items():
        connectors[name] = connector_class(root, context=context)
    return connectors


def bundle_inventory(bundle_dir):
    root = Path(bundle_dir).resolve()
    available = {}
    for part in BUNDLE_PARTS:
        if part == "alerts":
            present = any((root / name).is_file() for name in ("alerts.jsonl", "alerts.json"))
        elif part == "logs":
            present = (root / "logs.jsonl").is_file() or (root / "logs").is_dir()
        elif part == "metrics":
            present = (root / "metrics.jsonl").is_file() or (root / "metrics.json").is_file() or (root / "metrics").is_dir()
        elif part == "config":
            present = (root / "config").is_dir() or any(
                (root / name).is_file() for name in ("config.yaml", "config.yml", "config.json")
            )
        elif part == "history":
            present = (root / "history").is_dir()
        elif part == "past_incidents":
            present = (root / "past_incidents").is_dir()
        else:
            present = False
        available[part] = present
    return {
        "bundle_dir": str(root),
        "available": available,
        "missing": [part for part, present in available.items() if not present],
    }
