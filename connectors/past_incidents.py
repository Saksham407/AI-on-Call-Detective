from pathlib import Path

from connectors.base import ArgumentError, Connector
from safety.paths import (
    PathAccessError,
    PathTraversalError,
    has_traversal,
    is_forbidden_relative_path,
    read_text_readonly,
    safe_list_dir,
)


class PastIncidentsConnector(Connector):
    name = "past_incidents"
    description = "Read masked past incident notes from platform/docs/incidents."
    primary_argument = "incident_id"
    argument_schema = {
        "type": "object",
        "properties": {
            "incident_id": {"type": "string"},
            "service": {"type": "string"},
            "query": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            "path": {"type": "string"},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        limit = int(arguments.get("limit", 5))
        configured = self.profile.path("incidents", "docs/incidents").replace("\\", "/")
        allowed_root = (self.context.platform_root / configured).resolve()
        if arguments.get("incident_id") or arguments.get("path"):
            if arguments.get("path"):
                target = self._platform_path(arguments["path"], configured)
            else:
                incident_id = str(arguments["incident_id"])
                if has_traversal(incident_id) or "/" in incident_id or "\\" in incident_id:
                    raise PathTraversalError("incident_id must be a file name")
                if is_forbidden_relative_path(incident_id):
                    raise PathAccessError("incident_id is forbidden")
                filename = incident_id if incident_id.lower().endswith(".md") else f"{incident_id}.md"
                target = self._platform_path(filename, configured)
            files = [target]
        else:
            if not allowed_root.is_dir():
                return {"available": False, "records": []}
            files = safe_list_dir(
                allowed_root,
                allowed_root=allowed_root,
                workspace_root=self.context.workspace_root,
                suffix=".md",
                limit=50,
            )
        records = []
        service_filter = (arguments.get("service") or "").lower()
        query_filter = (arguments.get("query") or "").lower()
        for file_path in files:
            text, truncated = read_text_readonly(file_path, max_bytes=131072)
            lowered = text.lower()
            if service_filter and service_filter not in lowered:
                continue
            if query_filter and query_filter not in lowered:
                continue
            title = ""
            for line in text.splitlines():
                if line.startswith("# "):
                    title = line[2:].strip()
                    break
            records.append(
                {
                    "incident_id": Path(file_path).stem,
                    "title": title,
                    "content": text,
                    "truncated": truncated,
                }
            )
            if len(records) >= limit:
                break
        if not records and arguments.get("path") and not files:
            raise ArgumentError("incident not found")
        return {
            "available": True,
            "records": records,
            "row_count": len(records),
            "truncated": len(records) >= limit,
        }
