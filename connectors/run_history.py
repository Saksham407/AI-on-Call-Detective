import json

from connectors.base import Connector, ConnectorUnavailable
from connectors.db import db_is_available, execute_readonly_query, placeholder_for_context
from safety.paths import read_text_readonly


class RunHistoryConnector(Connector):
    name = "run_history"
    description = "Inspect pipeline and monitor run history from the configured run table."
    argument_schema = {
        "type": "object",
        "properties": {
            "run_id": {"type": "string"},
            "pipeline_name": {"type": "string"},
            "status": {"type": "string"},
            "since": {"type": "string"},
            "until": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            "source": {"type": "string", "enum": ["auto", "db", "file"]},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        source = arguments.get("source", "auto")
        limit = int(arguments.get("limit", 20))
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
        return self._read_status()

    def _read_db(self, arguments, limit):
        table = self.profile.identifier(self.profile.table("run_history"))
        columns = self.profile.get("columns.run_history")
        if not table or not isinstance(columns, dict) or not columns:
            return {
                "source": "db",
                "available": False,
                "reason": "run history table is not configured in platform profile",
                "records": [],
            }
        ph = placeholder_for_context(self.context)
        clauses = []
        params = []
        for key in ("run_id", "pipeline_name", "status"):
            value = arguments.get(key)
            column = self.profile.sql_identifier(columns.get(key), key)
            if value is not None and column:
                clauses.append(f"{column} = {ph}")
                params.append(value)
        started = self.profile.sql_identifier(columns.get("started_at"), "started_at")
        if arguments.get("since") is not None and started:
            clauses.append(f"{started} >= {ph}")
            params.append(arguments["since"])
        if arguments.get("until") is not None and started:
            clauses.append(f"{started} <= {ph}")
            params.append(arguments["until"])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        select_columns = [
            self.profile.sql_identifier(item, item)
            for item in columns.values()
            if self.profile.sql_identifier(item, item)
        ]
        order_sql = f" ORDER BY {started} DESC" if started else ""
        sql = f"SELECT {', '.join(select_columns)} FROM {table} {where}{order_sql}"
        result = execute_readonly_query(
            self.context, sql, params=params, max_rows=limit
        )
        records = [dict(zip(result["columns"], row)) for row in result["rows"]]
        return {
            "source": "db",
            "available": True,
            "records": records,
            "row_count": result["row_count"],
            "truncated": result["truncated"],
        }

    def _read_status(self):
        path = self._artifacts_path("pipeline_status.json", allow_missing=True)
        if not path.is_file():
            return {"source": "file", "available": False, "records": []}
        text, truncated = read_text_readonly(path, max_bytes=131072)
        try:
            payload = json.loads(text)
        except ValueError:
            payload = {"raw": text}
        return {
            "source": "file",
            "available": True,
            "records": [payload],
            "truncated": truncated,
        }
