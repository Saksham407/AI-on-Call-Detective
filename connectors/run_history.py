import json

from connectors.base import Connector, ConnectorUnavailable
from connectors.db import db_is_available, execute_readonly_query, placeholder_for_context
from safety.paths import read_text_readonly


class RunHistoryConnector(Connector):
    name = "run_history"
    description = "Inspect pipeline and monitor run history from ops.pipeline_runs."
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
        ph = placeholder_for_context(self.context)
        clauses = []
        params = []
        for column in ("run_id", "pipeline_name", "status"):
            value = arguments.get(column)
            if value is not None:
                clauses.append(f"{column} = {ph}")
                params.append(value)
        if arguments.get("since") is not None:
            clauses.append(f"started_at >= {ph}")
            params.append(arguments["since"])
        if arguments.get("until") is not None:
            clauses.append(f"started_at <= {ph}")
            params.append(arguments["until"])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT run_id, pipeline_name, status, started_at, finished_at, duration_ms, "
            "config_version, seed, rows_loaded_shipments, rows_loaded_scans, summary_rows, "
            "signals_emitted, error_message, details "
            f"FROM ops.pipeline_runs {where} ORDER BY started_at DESC"
        )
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
