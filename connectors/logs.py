from connectors.base import ArgumentError, Connector, ConnectorUnavailable
from connectors.db import db_is_available, execute_readonly_query, placeholder_for_context
from safety.paths import read_text_readonly, safe_list_dir


class LogsConnector(Connector):
    name = "logs"
    description = "Read structured pipeline logs from the read-only database or log artifacts."
    primary_argument = "path"
    argument_schema = {
        "type": "object",
        "properties": {
            "run_id": {"type": "string"},
            "level": {"type": "string"},
            "service": {"type": "string"},
            "event": {"type": "string"},
            "contains": {"type": "string"},
            "since": {"type": "string"},
            "until": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            "source": {"type": "string", "enum": ["auto", "db", "file"]},
            "path": {"type": "string"},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        source = arguments.get("source", "auto")
        limit = int(arguments.get("limit", 100))
        if source == "file" or arguments.get("path"):
            return self._read_files(arguments, limit)
        if source in ("auto", "db") and db_is_available(self.context):
            try:
                return self._read_db(arguments, limit)
            except ConnectorUnavailable as exc:
                if source == "db":
                    return {"source": "db", "available": False, "reason": str(exc), "records": []}
            except Exception as exc:
                if source == "db":
                    return {
                        "source": "db",
                        "available": False,
                        "reason": type(exc).__name__,
                        "records": [],
                    }
        return self._read_files(arguments, limit, fallback=True)

    def _read_db(self, arguments, limit):
        table = self.profile.identifier(self.profile.table("logs"))
        columns = self.profile.get("columns.logs")
        if not table or not isinstance(columns, dict) or not columns:
            return {
                "source": "db",
                "available": False,
                "reason": "logs table is not configured in platform profile",
                "records": [],
            }
        ph = placeholder_for_context(self.context)

        def column(name, default=None):
            return self.profile.sql_identifier(columns.get(name), default or name)

        timestamp_col = column("timestamp", "timestamp")
        message_col = column("message", "message")
        id_col = column("id", "id")
        select_columns = [
            column(item, item)
            for item in columns.values()
            if column(item, item)
        ]
        order_sql = f" ORDER BY {timestamp_col} DESC, {id_col} DESC"

        def query(include_service):
            clauses = []
            params = []
            for key in ("run_id", "level", "service", "event"):
                value = arguments.get(key)
                col = column(key, key)
                if value is not None and col:
                    if key == "service" and not include_service:
                        continue
                    clauses.append(f"{col} = {ph}")
                    params.append(value)
            if arguments.get("contains") is not None:
                clauses.append(
                    f"LOWER(COALESCE({message_col}, '')) LIKE LOWER({ph})"
                )
                params.append(f"%{arguments['contains']}%")
            if arguments.get("since") is not None:
                clauses.append(f"{timestamp_col} >= {ph}")
                params.append(arguments["since"])
            if arguments.get("until") is not None:
                clauses.append(f"{timestamp_col} <= {ph}")
                params.append(arguments["until"])
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            sql = (
                f"SELECT {', '.join(select_columns)} FROM {table} {where}{order_sql}"
            )
            return execute_readonly_query(
                self.context, sql, params=params, max_rows=limit
            )

        requested_service = arguments.get("service")
        result = query(include_service=True)
        relaxed = False
        if requested_service is not None and result["row_count"] == 0:
            fallback = query(include_service=False)
            if fallback["row_count"] > 0:
                result = fallback
                relaxed = True
        records = [
            dict(zip(result["columns"], row)) for row in result["rows"]
        ]
        payload = {
            "source": "db",
            "available": True,
            "records": records,
            "row_count": result["row_count"],
            "truncated": result["truncated"],
        }
        if requested_service is not None:
            payload["requested_service"] = requested_service
            payload["service_filter_relaxed"] = relaxed
            service_key = self.profile.sql_identifier(
                (self.profile.get("columns.logs") or {}).get("service"), "service"
            )
            payload["services_returned"] = sorted(
                {str(item.get(service_key)) for item in records if item.get(service_key)}
            )
        return payload

    def _read_files(self, arguments, limit, fallback=False):
        path_arg = arguments.get("path")
        allowed_root = self.context.artifacts_dir.resolve()
        if path_arg is None:
            if not fallback:
                raise ArgumentError("path is required for file source")
            candidate = allowed_root / "raw"
            if not candidate.exists():
                return {"source": "file", "available": False, "files": [], "lines": []}
            target = self._artifacts_path("raw", allow_directory=True)
        else:
            target = self._artifacts_path(path_arg, allow_directory=True)
        files = []
        if target.is_dir():
            files = safe_list_dir(
                target,
                allowed_root=allowed_root,
                workspace_root=self.context.workspace_root,
                limit=20,
            )
        else:
            files = [target]
        contains = arguments.get("contains")
        lines = []
        file_names = []
        for file_path in files:
            if len(lines) >= limit:
                break
            text, truncated = read_text_readonly(file_path, max_bytes=262144)
            file_names.append(file_path.relative_to(allowed_root).as_posix())
            for line in text.splitlines():
                if contains and contains.lower() not in line.lower():
                    continue
                lines.append(line)
                if len(lines) >= limit:
                    break
        return {
            "source": "file",
            "available": True,
            "files": file_names,
            "lines": lines,
            "line_count": len(lines),
            "truncated": len(lines) >= limit,
        }
