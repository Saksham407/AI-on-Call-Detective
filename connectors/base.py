import base64
import hashlib
import json
import math
import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from safety.injection import detect_instruction_like
from safety.masking import sanitize_payload
from safety.paths import PathAccessError, PathTraversalError, resolve_safe_path
from safety.sql import SqlValidationError
from safety.untrusted import wrap_untrusted


class ConnectorError(Exception):
    pass


class ArgumentError(ConnectorError, ValueError):
    pass


class UnsafeQueryError(ConnectorError, SqlValidationError):
    pass


class ConnectorUnavailable(ConnectorError):
    pass


def utc_now_iso():
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def to_jsonable(value):
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return str(value)
        return value
    if isinstance(value, Decimal):
        try:
            as_float = float(value)
            if math.isnan(as_float) or math.isinf(as_float):
                return str(value)
            return as_float
        except Exception:
            return str(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Enum):
        return to_jsonable(value.value)
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return base64.b64encode(value).decode("ascii")
    if isinstance(value, Mapping):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(item) for item in value]
    if hasattr(value, "isoformat"):
        try:
            return str(value.isoformat())
        except Exception:
            pass
    return str(value)


def _canonical(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )


def build_evidence(source, arguments, content, timestamp=None):
    safe_arguments, _ = sanitize_payload(to_jsonable(arguments or {}))
    masked_content, _ = sanitize_payload(to_jsonable(content))
    wrapped = wrap_untrusted(masked_content)
    digest = hashlib.sha256(_canonical(masked_content).encode("utf-8")).hexdigest()
    evidence_id = f"ev:{source}:{digest[:16]}"
    flags = detect_instruction_like(masked_content)
    return Evidence(
        id=evidence_id,
        source=source,
        arguments=safe_arguments,
        timestamp=timestamp or utc_now_iso(),
        content=wrapped,
        sha256=digest,
        injection_flags=flags,
    )


class Evidence(dict):
    def __init__(self, id, source, arguments, timestamp, content, sha256, injection_flags=None):
        masked = (
            content.get("data")
            if isinstance(content, dict) and "data" in content
            else content
        )
        super().__init__()
        self["id"] = id
        self["source"] = source
        self["arguments"] = arguments
        self["timestamp"] = timestamp
        self["content"] = content
        self["masked_content"] = masked
        self["sha256"] = sha256
        self["injection_flags"] = list(injection_flags or [])

    @property
    def id(self):
        return self["id"]

    @property
    def source(self):
        return self["source"]

    @property
    def arguments(self):
        return self["arguments"]

    @property
    def timestamp(self):
        return self["timestamp"]

    @property
    def content(self):
        return self["content"]

    @property
    def masked_content(self):
        return self["masked_content"]

    @property
    def data(self):
        return self.masked_content

    @property
    def untrusted(self):
        return True

    @property
    def injection_flags(self):
        return self["injection_flags"]

    @property
    def sha256(self):
        return self["sha256"]

    def to_dict(self):
        return dict(self)

    as_dict = to_dict
    model_dump = to_dict
    dict = to_dict


@dataclass
class ConnectorContext:
    workspace_root: Path
    platform_root: Path
    runtime_repo: Path
    artifacts_dir: Path
    dsn: str | None = None
    db: Any = None
    timeout_ms: int = 5000
    max_rows: int = 200

    @classmethod
    def default(cls):
        workspace = Path(__file__).resolve().parent.parent
        return cls.from_env(workspace_root=workspace)

    @classmethod
    def from_env(cls, workspace_root=None):
        workspace = Path(
            workspace_root or os.environ.get("WORKSPACE_ROOT") or Path(__file__).resolve().parent.parent
        ).resolve()
        platform_root = Path(os.environ.get("PLATFORM_ROOT") or workspace / "platform").resolve()
        runtime_repo = Path(
            os.environ.get("RUNTIME_REPO") or workspace / "runtime" / "platform-repo"
        ).resolve()
        artifacts_dir = Path(
            os.environ.get("ARTIFACTS_DIR") or platform_root / "artifacts"
        ).resolve()
        dsn = (
            os.environ.get("AGENT_READONLY_DATABASE_URL")
            or os.environ.get("READONLY_DATABASE_URL")
            or os.environ.get("PLATFORM_READONLY_DATABASE_URL")
            or os.environ.get("POSTGRES_READONLY_DSN")
        )
        timeout_ms = int(os.environ.get("CONNECTOR_TIMEOUT_MS", "5000"))
        max_rows = int(os.environ.get("CONNECTOR_MAX_ROWS", "200"))
        return cls(
            workspace_root=workspace,
            platform_root=platform_root,
            runtime_repo=runtime_repo,
            artifacts_dir=artifacts_dir,
            dsn=dsn,
            timeout_ms=timeout_ms,
            max_rows=max_rows,
        )


TYPE_CHECKS = {
    "string": lambda value: isinstance(value, str),
    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
    "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
    "boolean": lambda value: isinstance(value, bool),
    "array": lambda value: isinstance(value, list),
    "object": lambda value: isinstance(value, Mapping),
    "null": lambda value: value is None,
}


class Connector:
    name = "connector"
    description = "Base connector"
    argument_schema = {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }
    primary_argument = None

    def __init__(
        self,
        context=None,
        workspace_root=None,
        root=None,
        platform_root=None,
        runtime_repo=None,
        repo_root=None,
        artifacts_dir=None,
        db=None,
        connection=None,
        dsn=None,
        database_url=None,
        readonly_dsn=None,
        timeout_ms=None,
        max_rows=None,
        **kwargs,
    ):
        base = context or ConnectorContext.default()
        if workspace_root is None and root is not None:
            workspace_root = root
        if runtime_repo is None and repo_root is not None:
            runtime_repo = repo_root
        workspace = Path(workspace_root or base.workspace_root).resolve()
        platform = Path(platform_root or (workspace / "platform" if workspace_root else base.platform_root)).resolve()
        runtime = Path(
            runtime_repo
            or (workspace / "runtime" / "platform-repo" if workspace_root else base.runtime_repo)
        ).resolve()
        artifacts = Path(
            artifacts_dir
            or (platform / "artifacts" if platform_root or workspace_root else base.artifacts_dir)
        ).resolve()
        resolved_dsn = dsn or database_url or readonly_dsn or base.dsn
        resolved_db = db if db is not None else connection if connection is not None else base.db
        self.context = ConnectorContext(
            workspace_root=workspace,
            platform_root=platform,
            runtime_repo=runtime,
            artifacts_dir=artifacts,
            dsn=resolved_dsn,
            db=resolved_db,
            timeout_ms=int(timeout_ms if timeout_ms is not None else base.timeout_ms),
            max_rows=int(max_rows if max_rows is not None else base.max_rows),
        )

    @property
    def schema(self):
        return self.argument_schema

    @property
    def profile(self):
        if getattr(self, "_profile", None) is None:
            from agent.platform_profile import load_platform_profile

            self._profile = load_platform_profile(
                workspace_root=self.context.workspace_root,
                platform_root=self.context.platform_root,
            )
        return self._profile

    def descriptor(self):
        return {
            "name": self.name,
            "description": self.description,
            "argument_schema": self.argument_schema,
        }

    def normalize_arguments(self, arguments):
        return arguments

    def validate_arguments(self, arguments):
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, Mapping):
            raise ArgumentError("arguments must be a mapping")
        arguments = self.normalize_arguments(dict(arguments))
        schema = self.argument_schema
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            unknown = sorted(set(arguments) - set(properties))
            if unknown:
                raise ArgumentError(f"unknown argument(s): {', '.join(unknown)}")
        for required in schema.get("required", []):
            if required not in arguments or arguments[required] is None:
                raise ArgumentError(f"missing required argument: {required}")
        for key, value in arguments.items():
            if key not in properties or value is None:
                continue
            spec = properties[key]
            expected = spec.get("type")
            if expected:
                expected_types = expected if isinstance(expected, list) else [expected]
                if not any(TYPE_CHECKS.get(item, lambda _: False)(value) for item in expected_types):
                    raise ArgumentError(f"argument {key} has invalid type")
            if "enum" in spec and value not in spec["enum"]:
                raise ArgumentError(f"argument {key} has invalid value")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if "minimum" in spec and value < spec["minimum"]:
                    raise ArgumentError(f"argument {key} is below minimum")
                if "maximum" in spec and value > spec["maximum"]:
                    raise ArgumentError(f"argument {key} is above maximum")
        return arguments

    def run(self, arguments=None, **kwargs):
        if isinstance(arguments, str) and self.primary_argument:
            arguments = {self.primary_argument: arguments}
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, Mapping):
            raise ArgumentError("arguments must be a mapping")
        merged = dict(arguments)
        merged.update(kwargs)
        validated = self.validate_arguments(merged)
        data = self._run(validated)
        return build_evidence(self.name, validated, data)

    def __call__(self, arguments=None, **kwargs):
        return self.run(arguments, **kwargs)

    def _run(self, arguments):
        raise NotImplementedError

    def _platform_path(self, user_path, relative_root, allow_missing=False, allow_directory=False):
        allowed_root = (self.context.platform_root / relative_root).resolve()
        return resolve_safe_path(
            user_path,
            allowed_root=allowed_root,
            base_dirs=[allowed_root, self.context.platform_root, self.context.workspace_root],
            workspace_root=self.context.workspace_root,
            allow_missing=allow_missing,
            allow_directory=allow_directory,
        )

    def _artifacts_path(self, user_path, allow_missing=False, allow_directory=False):
        allowed_root = self.context.artifacts_dir.resolve()
        return resolve_safe_path(
            user_path,
            allowed_root=allowed_root,
            base_dirs=[allowed_root, self.context.platform_root, self.context.workspace_root],
            workspace_root=self.context.workspace_root,
            allow_missing=allow_missing,
            allow_directory=allow_directory,
        )
