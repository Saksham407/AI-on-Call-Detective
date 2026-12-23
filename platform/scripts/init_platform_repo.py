import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
PROJECT_ROOT = SOURCE.parent
TARGET = PROJECT_ROOT / "runtime" / "platform-repo"
LOCK = PROJECT_ROOT / "runtime" / ".init_platform_repo.lock"

IGNORED_NAMES = {".git", ".env", "__pycache__", ".pytest_cache"}
TIPS_RELATIVE = Path("docs") / "operations_tips.md"

COMMIT_BATCHES = [
    (
        "Add project configuration and documentation",
        "Update project configuration and documentation",
        [
            "README.md",
            ".gitignore",
            ".dockerignore",
            ".env.example",
            "Makefile",
            "config",
            "docs",
            "scripts",
        ],
    ),
    (
        "Add shared synthetic data and masking utilities",
        "Update shared synthetic data and masking utilities",
        ["common"],
    ),
    (
        "Add carrier tracking API service",
        "Update carrier tracking API service",
        ["api"],
    ),
    (
        "Add ingestion pipeline and SQL transforms",
        "Update ingestion pipeline and SQL transforms",
        ["ingestion", "warehouse"],
    ),
    (
        "Add monitoring tests and compose runtime",
        "Update monitoring tests and compose runtime",
        ["tests", "docker-compose.yml", "artifacts/.gitkeep"],
    ),
]


def git(*args, capture=False):
    command = ["git", "-C", str(TARGET), *args]
    result = subprocess.run(command, check=False, text=True, capture_output=capture)
    if result.returncode != 0:
        if capture:
            raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr or result.stdout}")
        raise RuntimeError(f"git {' '.join(args)} failed")
    return result.stdout if capture else ""


def ensure_repo():
    fresh = not (TARGET / ".git").exists()
    if fresh:
        TARGET.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-b", "main", str(TARGET)], check=True)
    git("config", "user.name", "Platform Maintainer")
    git("config", "user.email", "maintainer@platform.invalid")
    return fresh


def sync_files(skip_tips=False):
    TARGET.mkdir(parents=True, exist_ok=True)
    for entry in TARGET.iterdir():
        if entry.name == ".git":
            continue
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    for entry in SOURCE.iterdir():
        if entry.name in IGNORED_NAMES:
            continue
        if entry.name == "artifacts":
            artifacts_target = TARGET / "artifacts"
            artifacts_target.mkdir(parents=True, exist_ok=True)
            keep = SOURCE / "artifacts" / ".gitkeep"
            if keep.exists():
                shutil.copy2(keep, artifacts_target / ".gitkeep")
            continue
        destination = TARGET / entry.name
        if entry.is_dir():
            shutil.copytree(
                entry,
                destination,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", ".env"),
            )
        else:
            shutil.copy2(entry, destination)
    if skip_tips:
        tips = TARGET / TIPS_RELATIVE
        if tips.exists():
            tips.unlink()


def staged_has_changes():
    result = subprocess.run(
        ["git", "-C", str(TARGET), "diff", "--cached", "--quiet"],
        check=False,
    )
    return result.returncode != 0


def commit_if_staged(message):
    if staged_has_changes():
        git("commit", "-m", message)
        return True
    return False


def acquire_lock(timeout=120, stale_after=30):
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + timeout
    while True:
        try:
            handle = os.open(str(LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(handle, f"{os.getpid()} {socket.gethostname()}".encode("utf-8"))
            os.close(handle)
            return
        except FileExistsError:
            try:
                age = time.time() - LOCK.stat().st_mtime
                if age > stale_after:
                    LOCK.unlink()
                    continue
            except OSError:
                pass
            if time.time() > deadline:
                raise RuntimeError(f"timed out waiting for lock {LOCK}")
            time.sleep(0.1)


def release_lock():
    try:
        LOCK.unlink()
    except OSError:
        pass


def sync_and_commit():
    fresh = ensure_repo()
    sync_files(skip_tips=fresh)
    committed = []
    for add_message, update_message, paths in COMMIT_BATCHES:
        existing = [path for path in paths if (TARGET / path).exists()]
        if not existing:
            continue
        git("add", "--", *existing)
        message = add_message if fresh else update_message
        if commit_if_staged(message):
            committed.append(message)
    if fresh:
        source_tips = SOURCE / TIPS_RELATIVE
        target_tips = TARGET / TIPS_RELATIVE
        if source_tips.exists():
            target_tips.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_tips, target_tips)
            git("add", "--", str(TIPS_RELATIVE))
            if commit_if_staged("Add routine operations notes"):
                committed.append("Add routine operations notes")
    git("add", "-A", "--", ".")
    if commit_if_staged("Update platform implementation and documentation"):
        committed.append("Update platform implementation and documentation")
    log = git("log", "--oneline", "-10", capture=True).strip()
    print(f"runtime repo: {TARGET}")
    print(log)
    if not committed:
        print("runtime platform repository already up to date")


def main():
    acquire_lock()
    try:
        sync_and_commit()
    finally:
        release_lock()


if __name__ == "__main__":
    main()
