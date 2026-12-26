import os
from dataclasses import dataclass, field
from pathlib import Path


DEFAULT_MODEL = "deepseek-v4.1-flash-1214"
DEFAULT_PROMPT_VERSION = "v1"
DEFAULT_MAX_TOOL_CALLS = 25
DEFAULT_TOKEN_BUDGET = 120000
DEFAULT_DIAGNOSIS_RESERVE_TOKENS = 40000
DEFAULT_MAX_WALL_CLOCK_SECONDS = 900
DEFAULT_MAX_TOKENS = 4096
DEFAULT_TRIAGE_MAX_TOKENS = 1536
DEFAULT_HYPOTHESISE_MAX_TOKENS = 3072
DEFAULT_PLAN_MAX_TOKENS = 3072
DEFAULT_EVALUATE_MAX_TOKENS = 8192
DEFAULT_DIAGNOSIS_MAX_TOKENS = 16384
DEFAULT_MAX_ROUNDS = 3
DEFAULT_REASONING_EFFORT = "low"
DEFAULT_TEMPERATURE = 0.0
DEFAULT_SEED = 42
DEFAULT_MAX_RETRIES = 2


def _repo_root():
    return Path(__file__).resolve().parent.parent


def _parse_env_file(path):
    values = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key] = value
    return values


def load_dotenv_if_present(workspace_root=None):
    candidates = []
    if workspace_root is not None:
        candidates.append(Path(workspace_root) / ".env")
    candidates.append(Path.cwd() / ".env")
    candidates.append(_repo_root() / ".env")
    seen = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if not resolved.is_file():
            continue
        for key, value in _parse_env_file(resolved).items():
            if key not in os.environ:
                os.environ[key] = value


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
    triage_max_tokens: int = DEFAULT_TRIAGE_MAX_TOKENS
    hypothesise_max_tokens: int = DEFAULT_HYPOTHESISE_MAX_TOKENS
    plan_max_tokens: int = DEFAULT_PLAN_MAX_TOKENS
    evaluate_max_tokens: int = DEFAULT_EVALUATE_MAX_TOKENS
    diagnosis_max_tokens: int = DEFAULT_DIAGNOSIS_MAX_TOKENS
    token_budget: int = DEFAULT_TOKEN_BUDGET
    diagnosis_reserve_tokens: int = DEFAULT_DIAGNOSIS_RESERVE_TOKENS
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS
    max_rounds: int = DEFAULT_MAX_ROUNDS
    max_wall_clock_seconds: int = DEFAULT_MAX_WALL_CLOCK_SECONDS
    reasoning_effort: str | None = DEFAULT_REASONING_EFFORT
    request_timeout_seconds: float = 60.0
    max_retries: int = DEFAULT_MAX_RETRIES
    workspace_root: Path = field(default_factory=_repo_root)
    platform_root: Path | None = None
    runtime_repo: Path | None = None
    artifacts_dir: Path | None = None
    db_dsn: str | None = field(default=None, repr=False)
    profile_path: Path | None = None
    connector_timeout_ms: int = 5000
    connector_max_rows: int = 100

    @classmethod
    def from_env(cls, **overrides):
        workspace_hint = overrides.get("workspace_root") or os.environ.get("WORKSPACE_ROOT")
        load_dotenv_if_present(workspace_hint)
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
            "triage_max_tokens": overrides.get("triage_max_tokens")
            if overrides.get("triage_max_tokens") is not None
            else _env_int("AGENT_TRIAGE_MAX_TOKENS", DEFAULT_TRIAGE_MAX_TOKENS),
            "hypothesise_max_tokens": overrides.get("hypothesise_max_tokens")
            if overrides.get("hypothesise_max_tokens") is not None
            else _env_int("AGENT_HYPOTHESISE_MAX_TOKENS", DEFAULT_HYPOTHESISE_MAX_TOKENS),
            "plan_max_tokens": overrides.get("plan_max_tokens")
            if overrides.get("plan_max_tokens") is not None
            else _env_int("AGENT_PLAN_MAX_TOKENS", DEFAULT_PLAN_MAX_TOKENS),
            "evaluate_max_tokens": overrides.get("evaluate_max_tokens")
            if overrides.get("evaluate_max_tokens") is not None
            else _env_int("AGENT_EVALUATE_MAX_TOKENS", DEFAULT_EVALUATE_MAX_TOKENS),
            "diagnosis_max_tokens": overrides.get("diagnosis_max_tokens")
            if overrides.get("diagnosis_max_tokens") is not None
            else _env_int("AGENT_DIAGNOSIS_MAX_TOKENS", DEFAULT_DIAGNOSIS_MAX_TOKENS),
            "token_budget": overrides.get("token_budget")
            if overrides.get("token_budget") is not None
            else _env_int("AGENT_TOKEN_BUDGET", DEFAULT_TOKEN_BUDGET),
            "diagnosis_reserve_tokens": overrides.get("diagnosis_reserve_tokens")
            if overrides.get("diagnosis_reserve_tokens") is not None
            else _env_int(
                "AGENT_DIAGNOSIS_RESERVE_TOKENS", DEFAULT_DIAGNOSIS_RESERVE_TOKENS
            ),
            "max_tool_calls": overrides.get("max_tool_calls")
            if overrides.get("max_tool_calls") is not None
            else _env_int("AGENT_MAX_TOOL_CALLS", DEFAULT_MAX_TOOL_CALLS),
            "max_rounds": overrides.get("max_rounds")
            if overrides.get("max_rounds") is not None
            else _env_int("AGENT_MAX_ROUNDS", DEFAULT_MAX_ROUNDS),
            "max_wall_clock_seconds": overrides.get("max_wall_clock_seconds")
            if overrides.get("max_wall_clock_seconds") is not None
            else _env_int(
                "AGENT_MAX_WALL_CLOCK_SECONDS", DEFAULT_MAX_WALL_CLOCK_SECONDS
            ),
            "reasoning_effort": overrides.get("reasoning_effort")
            if overrides.get("reasoning_effort") is not None
            else (
                os.environ.get("LLM_REASONING_EFFORT")
                or os.environ.get("AGENT_REASONING_EFFORT")
                or DEFAULT_REASONING_EFFORT
            ),
            "request_timeout_seconds": overrides.get("request_timeout_seconds")
            if overrides.get("request_timeout_seconds") is not None
            else _env_float("AGENT_REQUEST_TIMEOUT_SECONDS", 60.0),
            "max_retries": overrides.get("max_retries")
            if overrides.get("max_retries") is not None
            else _env_int("AGENT_MAX_RETRIES", DEFAULT_MAX_RETRIES),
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
            "profile_path": Path(
                overrides.get("profile_path") or os.environ.get("PLATFORM_PROFILE")
            ).resolve()
            if (overrides.get("profile_path") or os.environ.get("PLATFORM_PROFILE"))
            else None,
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
            "triage_max_tokens": self.triage_max_tokens,
            "hypothesise_max_tokens": self.hypothesise_max_tokens,
            "plan_max_tokens": self.plan_max_tokens,
            "evaluate_max_tokens": self.evaluate_max_tokens,
            "diagnosis_max_tokens": self.diagnosis_max_tokens,
            "token_budget": self.token_budget,
            "diagnosis_reserve_tokens": self.diagnosis_reserve_tokens,
            "max_tool_calls": self.max_tool_calls,
            "max_rounds": self.max_rounds,
            "max_wall_clock_seconds": self.max_wall_clock_seconds,
            "reasoning_effort": self.reasoning_effort,
            "request_timeout_seconds": self.request_timeout_seconds,
            "max_retries": self.max_retries,
        }
