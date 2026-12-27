"""Prepare runtime directories for the non-root agent container."""

from __future__ import annotations

import os
from pathlib import Path

AGENT_UID = 10001
AGENT_GID = 10001
RUNTIME_DIR_NAMES = ("agent_runs",)


def prepare_runtime(workspace_root: str | os.PathLike[str] | None = None) -> Path:
    root = Path(workspace_root or os.environ.get("WORKSPACE_ROOT") or "/workspace")
    runtime = root / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    for name in RUNTIME_DIR_NAMES:
        path = runtime / name
        path.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            try:
                os.chown(path, AGENT_UID, AGENT_GID)
            except OSError:
                pass
    return runtime


if __name__ == "__main__":
    prepare_runtime()
