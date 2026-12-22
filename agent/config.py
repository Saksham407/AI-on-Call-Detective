import os
from dataclasses import dataclass, field
from pathlib import Path


DEFAULT_MODEL = "deepseek-v4.1-flash-1214"
DEFAULT_PROMPT_VERSION = "v1"
DEFAULT_MAX_TOOL_CALLS = 25
DEFAULT_TOKEN_BUDGET = 60000
DEFAULT_MAX_TOKENS = 2048
DEFAULT_TEMPERATURE = 0.0
DEFAULT_SEED = 42


def _repo_root():
    return Path(__file__).resolve().parent.parent


def _env_int(name, default):
    value = os.environ.get(name)
    if value is None or str(value).strip() == "":
        return default
    return int(value)


def _env_float(name, default):
    value = os.environ.get(name)
    if value is None or str(value).strip() == "":
        return default
    return float(value)


@dataclass(frozen=True)
class AgentSettings:
    model: str = DEFAULT_MODEL
    base_url: str = ""
    api_key: str | None = field(default=None, repr=False)
    prompt_version: str = DEFAULT_PROMPT_VERSION
    temperature: float = DEFAULT_TEMPERATURE
    seed: int = DEFAULT_SEED
    max_tokens: int = DEFAULT_MAX_TOKENS
    token_budget: int = DEFAULT_TOKEN_BUDGET
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS
    request_timeout_seconds: float = 60.0
    max_retries: int = 1
    workspace_root: Path = field(default_factory=_repo_root)
    platform_root: Path | None = None
    runtime_repo: Path | None = None
    artifacts_dir: Path | None = None
    db_dsn: str | None = field(default=None, repr=False)
    connector_timeout_ms: int = 5000
    connector_max_rows: int = 100

    @classmethod
    def from_env(cls, **overrides):
        workspace = Path(
            overrides.get("workspace_root")
            or os.environ.get("WORKSPACE_ROOT")
            or _repo_root()
        ).resolve()
        platform = overrides.get("platform_root") or os.environ.get("PLATFORM_ROOT")
        runtime = overrides.get("runtime_repo") or os.environ.get("RUNTIME_REPO")
        artifacts = overrides.get("artifacts_dir") or os.environ.get("ARTIFACTS_DIR")
        dsn = overrides.get("db_dsn")
        if dsn is None:
            dsn = (
                os.environ.get("AGENT_READONLY_DATABASE_URL")
                or os.environ.get("READONLY_DATABASE_URL")
                or os.environ.get("PLATFORM_READONLY_DATABASE_URL")
                or os.environ.get("POSTGRES_READONLY_DSN")
            )
        values = {
            "model": overrides.get("model")
            or os.environ.get("LLM_MODEL")
            or DEFAULT_MODEL,
            "base_url": overrides.get("base_url")
            if overrides.get("base_url") is not None
            else os.environ.get("LLM_BASE_URL", ""),
            "api_key": overrides.get("api_key")
            if overrides.get("api_key") is not None
            else os.environ.get("LLM_API_KEY"),
            "prompt_version": overrides.get("prompt_version")
            or os.environ.get("AGENT_PROMPT_VERSION")
            or DEFAULT_PROMPT_VERSION,
            "temperature": overrides.get("temperature")
            if overrides.get("temperature") is not None
            else _env_float("AGENT_TEMPERATURE", DEFAULT_TEMPERATURE),
            "seed": overrides.get("seed")
            if overrides.get("seed") is not None
            else _env_int("AGENT_SEED", DEFAULT_SEED),
            "max_tokens": overrides.get("max_tokens")
            if overrides.get("max_tokens") is not None
            else _env_int("AGENT_MAX_TOKENS", DEFAULT_MAX_TOKENS),
            "token_budget": overrides.get("token_budget")
            if overrides.get("token_budget") is not None
            else _env_int("AGENT_TOKEN_BUDGET", DEFAULT_TOKEN_BUDGET),
            "max_tool_calls": overrides.get("max_tool_calls")
            if overrides.get("max_tool_calls") is not None
            else _env_int("AGENT_MAX_TOOL_CALLS", DEFAULT_MAX_TOOL_CALLS),
            "request_timeout_seconds": overrides.get("request_timeout_seconds")
            if overrides.get("request_timeout_seconds") is not None
            else _env_float("AGENT_REQUEST_TIMEOUT_SECONDS", 60.0),
            "max_retries": overrides.get("max_retries")
            if overrides.get("max_retries") is not None
            else _env_int("AGENT_MAX_RETRIES", 1),
            "workspace_root": workspace,
            "platform_root": Path(platform).resolve()
            if platform
            else workspace / "platform",
            "runtime_repo": Path(runtime).resolve()
            if runtime
            else workspace / "runtime" / "platform-repo",
            "artifacts_dir": Path(artifacts).resolve()
            if artifacts
            else workspace / "platform" / "artifacts",
            "db_dsn": dsn,
            "connector_timeout_ms": overrides.get("connector_timeout_ms")
            if overrides.get("connector_timeout_ms") is not None
            else _env_int("CONNECTOR_TIMEOUT_MS", 5000),
            "connector_max_rows": overrides.get("connector_max_rows")
            if overrides.get("connector_max_rows") is not None
            else _env_int("CONNECTOR_MAX_ROWS", 100),
        }
        return cls(**values)

    @property
    def chat_completions_url(self):
        base = (self.base_url or "").rstrip("/")
        if not base:
            raise ValueError("LLM_BASE_URL is not configured")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def public_dict(self):
        return {
            "model": self.model,
            "base_url": self.base_url,
            "prompt_version": self.prompt_version,
            "temperature": self.temperature,
            "seed": self.seed,
            "max_tokens": self.max_tokens,
            "token_budget": self.token_budget,
            "max_tool_calls": self.max_tool_calls,
            "request_timeout_seconds": self.request_timeout_seconds,
            "max_retries": self.max_retries,
        }
