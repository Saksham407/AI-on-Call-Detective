import os
import re
import subprocess
from pathlib import Path

from connectors.base import ConnectorError, ConnectorUnavailable
from safety.paths import (
    PathAccessError,
    PathTraversalError,
    has_traversal,
    is_forbidden_relative_path,
)

COMMIT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/~^@{}-]*$")
MAX_OUTPUT_BYTES = 262144


def resolve_repo(context, repo_arg):
    runtime_repo = Path(context.runtime_repo).resolve()
    if repo_arg is None:
        candidate = runtime_repo
    else:
        text = str(repo_arg)
        if "\x00" in text or has_traversal(text):
            raise PathTraversalError("repository path is not allowed")
        path = Path(text)
        if path.is_absolute():
            candidate = path.resolve()
        else:
            if is_forbidden_relative_path(text):
                raise PathTraversalError("repository path is not allowed")
            candidate = (context.workspace_root / path).resolve()
    try:
        relative = candidate.relative_to(runtime_repo)
    except ValueError as exc:
        raise PathAccessError("only the configured runtime repository is allowed") from exc
    if relative.parts and is_forbidden_relative_path(relative.as_posix()):
        raise PathAccessError("repository path is forbidden")
    if not candidate.exists():
        raise ConnectorUnavailable("runtime repository does not exist")
    return candidate


def validate_git_path(path_arg):
    if path_arg is None:
        return None
    text = str(path_arg)
    if "\x00" in text:
        raise PathTraversalError("path contains NUL byte")
    if has_traversal(text):
        raise PathTraversalError("path traversal is not allowed")
    if text.startswith(("/", "\\", "-", ":")) or Path(text).is_absolute():
        raise PathAccessError("absolute or option-like paths are not allowed")
    if ":" in text or any(char in text for char in "*?[]"):
        raise PathAccessError("pathspec magic and globs are not allowed")
    if is_forbidden_relative_path(text):
        raise PathAccessError("path is forbidden")
    normalized = text.replace("\\", "/")
    if is_forbidden_relative_path(normalized):
        raise PathAccessError("path is forbidden")
    return normalized


def validate_commit(commit):
    text = str(commit or "HEAD")
    if not text or not COMMIT_RE.match(text):
        raise ConnectorError("invalid commit reference")
    if ":" in text or "\n" in text or "\r" in text:
        raise ConnectorError("invalid commit reference")
    return text


def _git_env():
    env = os.environ.copy()
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_PAGER": "cat",
            "PAGER": "cat",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "LC_ALL": "C",
        }
    )
    return env


def run_git(repo, args, timeout_ms=5000, max_bytes=MAX_OUTPUT_BYTES):
    repo = Path(repo).resolve()
    command = [
        "git",
        "-C",
        str(repo),
        "-c",
        "core.pager=cat",
        "-c",
        f"safe.directory={repo}",
        *args,
    ]
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(0.5, timeout_ms / 1000.0),
            env=_git_env(),
        )
    except subprocess.TimeoutExpired as exc:
        raise ConnectorError("git command timed out") from exc
    except OSError as exc:
        raise ConnectorUnavailable("git executable is not available") from exc
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "git command failed").strip()
        raise ConnectorError(message[:500])
    output = result.stdout or ""
    truncated = False
    encoded = output.encode("utf-8", "replace")
    if len(encoded) > max_bytes:
        output = encoded[:max_bytes].decode("utf-8", "replace")
        truncated = True
    return output, truncated


def changed_paths(repo, commit, timeout_ms=5000):
    output, _ = run_git(
        repo,
        ["diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "--no-renames", commit],
        timeout_ms=timeout_ms,
    )
    paths = []
    for line in output.splitlines():
        path = line.strip()
        if not path:
            continue
        if is_forbidden_relative_path(path) or has_traversal(path):
            continue
        paths.append(path)
    return paths
