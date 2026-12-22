import shutil
import subprocess
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
PROJECT_ROOT = SOURCE.parent
TARGET = PROJECT_ROOT / "runtime" / "platform-repo"

IGNORED_NAMES = {".git", ".env", "__pycache__", ".pytest_cache"}

COMMIT_BATCHES = [
    (
        "Add project configuration and documentation",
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
        ["common"],
    ),
    (
        "Add carrier tracking API service",
        ["api"],
    ),
    (
        "Add ingestion pipeline and SQL transforms",
        ["ingestion", "warehouse"],
    ),
    (
        "Add monitoring tests and compose runtime",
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
    if not (TARGET / ".git").exists():
        TARGET.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-b", "main", str(TARGET)], check=True)
    git("config", "user.name", "Platform Maintainer")
    git("config", "user.email", "maintainer@platform.invalid")


def sync_files():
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


def main():
    ensure_repo()
    sync_files()
    committed = []
    for message, paths in COMMIT_BATCHES:
        existing = [path for path in paths if (TARGET / path).exists()]
        if not existing:
            continue
        git("add", "--", *existing)
        if commit_if_staged(message):
            committed.append(message)
    git("add", "-A", "--", ".")
    if commit_if_staged("Update platform implementation and documentation"):
        committed.append("Update platform implementation and documentation")
    log = git("log", "--oneline", "-10", capture=True).strip()
    print(f"runtime repo: {TARGET}")
    print(log)
    if not committed:
        print("runtime platform repository already up to date")


if __name__ == "__main__":
    main()
