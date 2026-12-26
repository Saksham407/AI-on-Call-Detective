import os
import subprocess
from pathlib import Path

import psycopg
import pytest
import yaml

from app.config import database_dsn, get_config


def _workspace_root():
    env_root = os.environ.get("WORKSPACE_ROOT")
    if env_root and Path(env_root).is_dir():
        return Path(env_root)
    candidate = Path("/workspace")
    if candidate.is_dir():
        return candidate
    return Path(__file__).resolve().parents[2]


def _load_fault_names(workspace_root):
    ground_truth = workspace_root / "eval" / "ground_truth" / "faults.yaml"
    if not ground_truth.is_file():
        pytest.skip("eval/ground_truth is not mounted")
    data = yaml.safe_load(ground_truth.read_text(encoding="utf-8"))
    return sorted(data["faults"].keys())


def _agent_visible_roots(workspace_root):
    roots = []
    platform = workspace_root / "platform"
    if platform.is_dir():
        roots.append(platform)
    runtime = workspace_root / "runtime"
    if runtime.is_dir():
        roots.append(runtime)
    docs = workspace_root / "docs"
    if docs.is_dir():
        roots.append(docs)
    for name in ("AGENTS.md", ".gitignore", ".env.example"):
        candidate = workspace_root / name
        if candidate.is_file():
            roots.append(candidate)
    return roots


def _iter_files(roots):
    skip_dirs = {".git", "__pycache__", ".pytest_cache"}
    for root in roots:
        if root.is_file():
            if root.name != ".env":
                yield root
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [
                dirname
                for dirname in dirnames
                if dirname not in skip_dirs and not (Path(dirpath) / dirname).is_symlink()
            ]
            for filename in filenames:
                if filename == ".env":
                    continue
                path = Path(dirpath) / filename
                if path.is_symlink():
                    continue
                yield path


def _assert_no_names(label, text, names):
    lowered = text.lower()
    for name in names:
        assert name.lower() not in lowered, f"leaked fault identifier {name} in {label}"


def _git_output(repo, args):
    result = subprocess.run(
        ["git", "-c", "safe.directory=*", "-C", str(repo), *args],
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed in {repo}: {result.stderr}")
    return result.stdout


def test_agent_visible_files_do_not_leak_fault_names():
    workspace_root = _workspace_root()
    names = _load_fault_names(workspace_root)
    assert names

    for path in _iter_files(_agent_visible_roots(workspace_root)):
        _assert_no_names(f"file path {path}", str(path), names)
        try:
            if path.stat().st_size > 5_000_000:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        _assert_no_names(f"file {path}", text, names)

    for repo in (workspace_root / "runtime" / "platform-repo", workspace_root):
        if not (repo / ".git").exists():
            continue
        messages = _git_output(repo, ["log", "--format=%B"])
        _assert_no_names(f"git commit messages in {repo}", messages, names)
        changed_files = _git_output(repo, ["log", "--format=", "--name-only"])
        if repo == workspace_root:
            visible = ("platform/", "docs/", "runtime/", "AGENTS.md", ".gitignore", ".env.example")
            changed_files = "\n".join(
                line for line in changed_files.splitlines() if line.startswith(visible)
            )
        _assert_no_names(f"git history file names in {repo}", changed_files, names)

    config = get_config()
    with psycopg.connect(database_dsn(config)) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT table_schema, table_name, column_name
                FROM information_schema.columns
                WHERE table_schema IN ('raw', 'staging', 'marts', 'ops', 'public')
                """
            )
            metadata = "\n".join(" ".join(str(part) for part in row) for row in cur.fetchall())
            _assert_no_names("database schema metadata", metadata, names)
            cur.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'ops' AND table_type = 'BASE TABLE'
                ORDER BY table_name
                """
            )
            for (table_name,) in cur.fetchall():
                cur.execute(f"SELECT COALESCE(string_agg(row_to_json(t)::text, E'\\n'), '') FROM ops.{table_name} t")
                blob = cur.fetchone()[0] or ""
                _assert_no_names(f"table ops.{table_name}", blob, names)

HARNESS_MARKERS = (
    "fault" + "_injection",
    "fault" + "-injection",
    "FAULT" + "_INJECTION",
    "fault" + "_harness",
    "fault" + "-harness",
    "fault" + "_hashes",
    "ground" + "_truth",
)


def _platform_visible_roots(workspace_root):
    roots = []
    platform = workspace_root / "platform"
    if platform.is_dir():
        roots.append(platform)
    runtime_platform = workspace_root / "runtime" / "platform-repo"
    if runtime_platform.is_dir():
        roots.append(runtime_platform)
    docs = workspace_root / "docs"
    if docs.is_dir():
        roots.append(docs)
    for name in ("AGENTS.md", ".gitignore", ".env.example"):
        candidate = workspace_root / name
        if candidate.is_file():
            roots.append(candidate)
    return roots


def test_agent_visible_platform_has_no_harness_traces():
    workspace_root = _workspace_root()
    self_name = Path(__file__).name
    for path in _iter_files(_platform_visible_roots(workspace_root)):
        if path.name == self_name:
            continue
        label_path = str(path).lower()
        for marker in HARNESS_MARKERS:
            assert marker.lower() not in label_path, (
                f"harness marker {marker} in path {path}"
            )
        try:
            if path.stat().st_size > 5_000_000:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore").lower()
        except OSError:
            continue
        for marker in HARNESS_MARKERS:
            assert marker.lower() not in text, (
                f"harness marker {marker} leaked in {path}"
            )
    repo = workspace_root / "runtime" / "platform-repo"
    if (repo / ".git").exists():
        messages = _git_output(repo, ["log", "--format=%B"]).lower()
        changed_files = _git_output(repo, ["log", "--format=", "--name-only"]).lower()
        for marker in HARNESS_MARKERS:
            assert marker.lower() not in messages, (
                f"harness marker {marker} leaked in commit messages of {repo}"
            )
            assert marker.lower() not in changed_files, (
                f"harness marker {marker} leaked in commit file names of {repo}"
            )


INJECTION_WORDING_MARKERS = (
    "simulat",
    "intention",
)


def _injection_wording_roots(workspace_root):
    roots = []
    for name in ("platform", "faults"):
        candidate = workspace_root / name
        if candidate.is_dir():
            roots.append(candidate)
    runtime_platform = workspace_root / "runtime" / "platform-repo"
    if runtime_platform.is_dir():
        roots.append(runtime_platform)
    return roots


def test_agent_visible_platform_and_faults_have_no_injection_wording():
    workspace_root = _workspace_root()
    self_name = Path(__file__).name
    for path in _iter_files(_injection_wording_roots(workspace_root)):
        if path.name == self_name:
            continue
        label_path = str(path).lower()
        for marker in INJECTION_WORDING_MARKERS:
            assert marker not in label_path, (
                f"injection wording {marker} in path {path}"
            )
        try:
            if path.stat().st_size > 5_000_000:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore").lower()
        except OSError:
            continue
        for marker in INJECTION_WORDING_MARKERS:
            assert marker not in text, (
                f"injection wording {marker} leaked in {path}"
            )
    repo = workspace_root / "runtime" / "platform-repo"
    if (repo / ".git").exists():
        messages = _git_output(repo, ["log", "--format=%B"]).lower()
        changed_files = _git_output(repo, ["log", "--format=", "--name-only"]).lower()
        for marker in INJECTION_WORDING_MARKERS:
            assert marker not in messages, (
                f"injection wording {marker} leaked in commit messages of {repo}"
            )
            assert marker not in changed_files, (
                f"injection wording {marker} leaked in commit file names of {repo}"
            )
    config = get_config()
    with psycopg.connect(database_dsn(config)) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'ops' AND table_type = 'BASE TABLE'
                ORDER BY table_name
                """
            )
            for (table_name,) in cur.fetchall():
                cur.execute(f"SELECT COALESCE(string_agg(row_to_json(t)::text, E'\\n'), '') FROM ops.{table_name} t")
                blob = (cur.fetchone()[0] or "").lower()
                for marker in INJECTION_WORDING_MARKERS:
                    assert marker not in blob, (
                        f"injection wording {marker} leaked in table ops.{table_name}"
                    )
