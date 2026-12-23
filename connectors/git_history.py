from datetime import datetime, timezone

from connectors.base import Connector, ConnectorUnavailable
from connectors.git_common import resolve_repo, run_git, validate_git_path


def _normalize_utc(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class GitHistoryConnector(Connector):
    name = "git_history"
    description = "Read bounded commit history from the runtime platform repository."
    argument_schema = {
        "type": "object",
        "properties": {
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            "path": {"type": "string"},
            "author": {"type": "string"},
            "since": {"type": "string"},
            "until": {"type": "string"},
            "grep": {"type": "string"},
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
                "records": [],
                "row_count": 0,
                "truncated": False,
            }
        limit = int(arguments.get("limit", 10))
        path = validate_git_path(arguments.get("path"))
        args = [
            "log",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--date=iso-strict",
            "--format=%H%x1f%an%x1f%ae%x1f%aI%x1f%s%x1e",
            f"-n{limit}",
        ]
        if arguments.get("author"):
            args.append(f"--author={arguments['author']}")
        if arguments.get("since"):
            args.append(f"--since={arguments['since']}")
        if arguments.get("until"):
            args.append(f"--until={arguments['until']}")
        if arguments.get("grep"):
            args.append(f"--grep={arguments['grep']}")
        if path:
            args.extend(["--", path])
        try:
            output, truncated = run_git(
                repo, args, timeout_ms=self.context.timeout_ms
            )
        except ConnectorUnavailable as exc:
            return {
                "available": False,
                "reason": str(exc),
                "records": [],
                "row_count": 0,
                "truncated": False,
            }
        records = []
        for chunk in output.split("\x1e"):
            chunk = chunk.strip("\n")
            if not chunk.strip():
                continue
            parts = chunk.split("\x1f")
            if len(parts) < 5:
                continue
            records.append(
                {
                    "hash": parts[0],
                    "author": parts[1],
                    "email": parts[2],
                    "date": _normalize_utc(parts[3]),
                    "date_original": parts[3],
                    "subject": parts[4],
                }
            )
        return {
            "available": True,
            "repo": repo.name,
            "records": records[:limit],
            "row_count": len(records[:limit]),
            "truncated": truncated or len(records) > limit,
        }
