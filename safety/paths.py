import os
import re
from pathlib import Path


class PathAccessError(PermissionError):
    pass


class PathTraversalError(PathAccessError):
    pass


FORBIDDEN_COMPONENTS = {
    "faults",
    "fault",
    "eval",
    "ground_truth",
    "traces",
    "tests",
    "test",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".git",
}

FORBIDDEN_FILES = {
    "conftest.py",
    "pytest.ini",
    "tox.ini",
    "hashes.json",
    "hash_records.json",
    "fault_hashes.json",
    "fault_hash_records.json",
    "fault_state.json",
    ".fault_state.json",
    "fault_manifest.json",
    ".env",
}


def _parts(path_value):
    text = str(path_value).replace("\\", "/")
    return [part for part in text.split("/") if part not in ("", ".")]


def has_traversal(path_value):
    text = str(path_value)
    if "\x00" in text:
        return True
    for part in text.replace("\\", "/").split("/"):
        if part == "..":
            return True
    return False


def is_forbidden_relative_path(path_value):
    for part in _parts(path_value):
        lowered = part.lower()
        if lowered in FORBIDDEN_COMPONENTS:
            return True
        if lowered in FORBIDDEN_FILES:
            return True
        if lowered.startswith(".env"):
            return True
        if lowered.startswith("test_") or lowered.endswith("_test.py"):
            return True
        if re.search(r"(^|[._-])(test|tests)([._-]|$)", lowered):
            return True
        if "fault" in lowered:
            return True
        if "ground_truth" in lowered:
            return True
        if lowered == "eval" or lowered.startswith("eval_") or lowered.startswith("evaluation_"):
            return True
        if re.search(r"(^|[._-])eval([._-]|$)", lowered):
            return True
        if "hash" in lowered and any(
            token in lowered for token in ("fault", "record", "state", "manifest", "harness")
        ):
            return True
        if lowered.endswith((".hash", ".hashes")):
            return True
        if lowered.endswith(".pyc"):
            return True
    return False


def _within(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _relative(path, root):
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return None


def resolve_safe_path(
    user_path,
    allowed_root,
    base_dirs=None,
    workspace_root=None,
    allow_missing=False,
    allow_directory=False,
):
    if user_path is None:
        raise PathAccessError("path is required")
    text = str(user_path)
    if not text.strip():
        raise PathAccessError("path is required")
    if has_traversal(text):
        raise PathTraversalError("path traversal is not allowed")
    if text.startswith("~"):
        raise PathTraversalError("home-relative paths are not allowed")

    root = Path(allowed_root).resolve()
    path = Path(text)
    if not path.is_absolute() and is_forbidden_relative_path(text):
        raise PathAccessError("path is forbidden")
    candidates = []
    if path.is_absolute():
        candidates.append(path)
    else:
        for base in base_dirs or [root]:
            if base is None:
                continue
            candidates.append(Path(base) / path)

    chosen = None
    for candidate in candidates:
        resolved = candidate.resolve()
        if _within(resolved, root):
            if allow_missing or resolved.exists():
                chosen = resolved
                break
            if chosen is None:
                chosen = resolved
        elif resolved.exists():
            raise PathAccessError("path resolves outside allowed root")

    if chosen is None:
        if candidates:
            raise PathAccessError("path resolves outside allowed root")
        raise PathAccessError("path is not allowed")

    rel_root = _relative(chosen, root)
    if rel_root is not None and is_forbidden_relative_path(rel_root):
        raise PathAccessError("path is forbidden")

    if workspace_root is not None:
        ws = Path(workspace_root).resolve()
        if _within(chosen, ws):
            rel_ws = _relative(chosen, ws)
            if rel_ws is not None and is_forbidden_relative_path(rel_ws):
                raise PathAccessError("path is forbidden")

    if not allow_missing and not chosen.exists():
        raise FileNotFoundError(str(chosen))
    if not allow_directory and chosen.exists() and chosen.is_dir():
        raise IsADirectoryError(str(chosen))
    return chosen


BUNDLES_DIRNAME = "bundles"
FORBIDDEN_BUNDLE_COMPONENTS = {
    "faults",
    "fault",
    "eval",
    "ground_truth",
    "traces",
    "tests",
    "test",
}


def _default_repo_root():
    return Path(__file__).resolve().parent.parent


def _is_forbidden_bundle_relative(relative):
    if not relative:
        return False
    for part in relative.split("/"):
        lowered = part.lower()
        if lowered in FORBIDDEN_BUNDLE_COMPONENTS:
            return True
        if lowered == ".env" or lowered.startswith(".env"):
            return True
    return False


def resolve_bundle_dir(bundle_dir, root=None):
    if bundle_dir is None or not str(bundle_dir).strip():
        raise PathAccessError("bundle_dir is required")
    text = str(bundle_dir).strip()
    if has_traversal(text):
        raise PathTraversalError("bundle_dir path traversal is not allowed")
    if text.startswith("~"):
        raise PathTraversalError("bundle_dir home-relative paths are not allowed")

    repo_root = Path(root).resolve() if root is not None else _default_repo_root().resolve()
    candidate = Path(text)
    if not candidate.is_absolute():
        candidate = repo_root / candidate
    resolved = candidate.resolve()

    for check_root in {repo_root, _default_repo_root().resolve()}:
        rel = _relative(resolved, check_root)
        if rel is not None and _is_forbidden_bundle_relative(rel):
            raise PathAccessError("bundle_dir targets a forbidden repository path")

    bundles_root = (repo_root / BUNDLES_DIRNAME).resolve()
    rel_bundle = _relative(resolved, bundles_root)
    if rel_bundle is None:
        raise PathAccessError(
            "bundle_dir must be inside the dedicated bundles directory"
        )
    if _is_forbidden_bundle_relative(rel_bundle):
        raise PathAccessError("bundle_dir targets a forbidden path")
    if not resolved.is_dir():
        raise FileNotFoundError(f"bundle directory not found: {text}")
    return resolved


def safe_list_dir(directory, allowed_root, workspace_root=None, suffix=None, limit=200):
    root = Path(directory).resolve()
    allowed = Path(allowed_root).resolve()
    if not _within(root, allowed):
        raise PathAccessError("directory resolves outside allowed root")
    if workspace_root is not None:
        ws = Path(workspace_root).resolve()
        if _within(root, ws):
            rel = _relative(root, ws)
            if rel and is_forbidden_relative_path(rel):
                raise PathAccessError("directory is forbidden")
    entries = []
    for entry in sorted(root.iterdir(), key=lambda item: item.name):
        resolved = entry.resolve()
        if not _within(resolved, allowed):
            continue
        if workspace_root is not None:
            ws = Path(workspace_root).resolve()
            if _within(resolved, ws):
                rel = _relative(resolved, ws)
                if rel and is_forbidden_relative_path(rel):
                    continue
        if entry.is_dir():
            continue
        if suffix and not entry.name.lower().endswith(suffix.lower()):
            continue
        entries.append(resolved)
        if len(entries) >= limit:
            break
    return entries


def assert_not_forbidden(path_value):
    if has_traversal(path_value) or is_forbidden_relative_path(path_value):
        raise PathAccessError("path is forbidden")
    return True


def read_text_readonly(path, max_bytes=None):
    resolved = Path(path).resolve()
    if max_bytes is not None:
        stat = resolved.stat()
        if stat.st_size > max_bytes:
            with resolved.open("r", encoding="utf-8", errors="replace") as handle:
                data = handle.read(max_bytes)
            return data, True
    with resolved.open("r", encoding="utf-8", errors="replace") as handle:
        return handle.read(), False


def read_bytes_readonly(path, max_bytes=None):
    resolved = Path(path).resolve()
    if max_bytes is not None:
        with resolved.open("rb") as handle:
            data = handle.read(max_bytes + 1)
        if len(data) > max_bytes:
            return data[:max_bytes], True
        return data, False
    with resolved.open("rb") as handle:
        return handle.read(), False


def ensure_no_symlink_escape(path, allowed_root):
    resolved = Path(path).resolve()
    root = Path(allowed_root).resolve()
    if not _within(resolved, root):
        raise PathAccessError("symlink resolves outside allowed root")
    return resolved


def is_readonly_mount_safe(path):
    resolved = Path(path).resolve()
    return os.access(resolved, os.R_OK)
