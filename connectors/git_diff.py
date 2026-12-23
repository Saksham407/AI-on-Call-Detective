import re
from datetime import datetime, timezone

from connectors.base import Connector, ConnectorUnavailable
from connectors.git_common import (
    changed_paths,
    resolve_repo,
    run_git,
    validate_commit,
    validate_git_path,
)


def _author_date_utc(diff_text):
    match = re.search(r"AuthorDate:\s*(.+)", str(diff_text or ""))
    if not match:
        return None
    try:
        parsed = datetime.strptime(match.group(1).strip(), "%a %b %d %H:%M:%S %Y %z")
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class GitDiffConnector(Connector):
    name = "git_diff"
    description = "Read a bounded diff for a commit from the runtime platform repository."
    argument_schema = {
        "type": "object",
        "properties": {
            "commit": {"type": "string"},
            "path": {"type": "string"},
            "repo": {"type": "string"},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        try:
            repo = resolve_repo(self.context, arguments.get("repo"))
        except ConnectorUnavailable as exc:
            return {
                "available": False,
                "reason": str(exc),
                "commit": arguments.get("commit", "HEAD"),
                "paths": [],
                "diff": "",
                "truncated": False,
            }
        commit = validate_commit(arguments.get("commit", "HEAD"))
        explicit_path = validate_git_path(arguments.get("path"))
        try:
            if explicit_path:
                paths = [explicit_path]
            else:
                paths = changed_paths(repo, commit, timeout_ms=self.context.timeout_ms)
        except ConnectorUnavailable as exc:
            return {
                "available": False,
                "reason": str(exc),
                "commit": commit,
                "paths": [],
                "diff": "",
                "truncated": False,
            }
        if not paths:
            return {
                "available": True,
                "repo": repo.name,
                "commit": commit,
                "paths": [],
                "diff": "",
                "truncated": False,
                "note": "no allowed changed paths in commit",
            }
        args = [
            "show",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--format=fuller",
            commit,
            "--",
            *paths[:200],
        ]
        try:
            output, truncated = run_git(
                repo, args, timeout_ms=self.context.timeout_ms
            )
        except ConnectorUnavailable as exc:
            return {
                "available": False,
                "reason": str(exc),
                "commit": commit,
                "paths": paths[:200],
                "diff": "",
                "truncated": False,
            }
        return {
            "available": True,
            "repo": repo.name,
            "commit": commit,
            "commit_date_utc": _author_date_utc(output),
            "paths": paths[:200],
            "diff": output,
            "truncated": truncated or len(paths) > 200,
        }
