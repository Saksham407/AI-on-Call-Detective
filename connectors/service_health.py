import json

from connectors.base import Connector, ConnectorUnavailable
from connectors.db import db_is_available, execute_readonly_query, placeholder_for_context
from safety.paths import read_text_readonly


class ServiceHealthConnector(Connector):
    name = "service_health"
    description = "Read latest service health records from the database or pipeline status artifact."
    argument_schema = {
        "type": "object",
        "properties": {
            "service": {"type": "string"},
            "status": {"type": "string"},
            "since": {"type": "string"},
            "until": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            "source": {"type": "string", "enum": ["auto", "db", "file"]},
        },
        "additionalProperties": False,
    }

    def _run(self, arguments):
        source = arguments.get("source", "auto")
        limit = int(arguments.get("limit", 50))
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
        table = self.profile.identifier(self.profile.table("service_health"))
        columns = self.profile.get("columns.service_health")
        if not table or not isinstance(columns, dict) or not columns:
            return {
                "source": "db",
                "available": False,
                "reason": "service health table is not configured in platform profile",
                "records": [],
            }
        ph = placeholder_for_context(self.context)
        clauses = []
        params = []
        for key in ("service", "status"):
            column = self.profile.sql_identifier(columns.get(key), key)
            if arguments.get(key) is not None and column:
                clauses.append(f"{column} = {ph}")
                params.append(arguments[key])
        checked_col = self.profile.sql_identifier(columns.get("checked_at"), "checked_at")
        id_col = self.profile.sql_identifier(columns.get("id"), "id")
        if arguments.get("since") is not None and checked_col:
            clauses.append(f"{checked_col} >= {ph}")
            params.append(arguments["since"])
        if arguments.get("until") is not None and checked_col:
            clauses.append(f"{checked_col} <= {ph}")
            params.append(arguments["until"])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        select_columns = [
            self.profile.sql_identifier(item, item)
            for item in columns.values()
            if self.profile.sql_identifier(item, item)
        ]
        order_sql = f" ORDER BY {checked_col} DESC, {id_col} DESC" if checked_col else ""
        sql = f"SELECT {', '.join(select_columns)} FROM {table} {where}{order_sql}"
        result = execute_readonly_query(
            self.context, sql, params=params, max_rows=min(500, limit * 10)
        )
        records = []
        seen = set()
        service_key = self.profile.sql_identifier(columns.get("service"), "service")
        for row in result["rows"]:
            record = dict(zip(result["columns"], row))
            service = record.get(service_key)
            if service in seen:
                continue
            seen.add(service)
            records.append(record)
            if len(records) >= limit:
                break
        return {
            "source": "db",
            "available": True,
            "records": records,
            "row_count": len(records),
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
            "row_count": 1,
            "truncated": truncated,
        }
