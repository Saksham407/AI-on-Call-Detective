import json

from connectors.base import Connector, ConnectorUnavailable
from connectors.db import db_is_available, execute_readonly_query, placeholder_for_context
from safety.paths import read_text_readonly


class MetricsConnector(Connector):
    name = "metrics"
    description = "Inspect monitor signals and configured summary metrics."
    argument_schema = {
        "type": "object",
        "properties": {
            "metric": {"type": "string"},
            "signal_name": {"type": "string"},
            "since": {"type": "string"},
            "until": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            "source": {
                "type": "string",
                "enum": ["auto", "signals", "summary", "file"],
            },
            "path": {"type": "string"},
        },
        "additionalProperties": False,
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        dimensions = self.profile.dimensions
        date_field = self._date_field()
        properties = {
            "metric": {"type": "string"},
            "signal_name": {"type": "string"},
            "since": {"type": "string"},
            "until": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            "source": {
                "type": "string",
                "enum": ["auto", "signals", "summary", "file"],
            },
            "path": {"type": "string"},
        }
        for dimension in dimensions:
            properties[dimension] = {"type": "string"}
        if date_field and date_field not in properties:
            properties[date_field] = {"type": "string"}
        self.argument_schema = {
            "type": "object",
            "properties": properties,
            "additionalProperties": False,
        }

    def _date_field(self):
        labels = self.profile.metric_date_labels()
        if labels:
            return labels[0]
        columns = self.profile.get("columns.monitor_signals")
        if isinstance(columns, dict):
            for key in columns:
                if "date" in str(key).lower():
                    return str(key)
        return "date"

    def normalize_arguments(self, arguments):
        if "metric" in arguments and "signal_name" not in arguments:
            arguments["signal_name"] = arguments.pop("metric")
        return arguments

    def _run(self, arguments):
        source = arguments.get("source", "auto")
        limit = int(arguments.get("limit", 100))
        if arguments.get("path"):
            return self._read_file(arguments, limit)
        if source in ("auto", "signals") and db_is_available(self.context):
            try:
                return self._read_signals_db(arguments, limit)
            except ConnectorUnavailable as exc:
                if source == "signals":
                    return {"source": "signals", "available": False, "reason": str(exc), "records": []}
            except Exception as exc:
                if source == "signals":
                    return {
                        "source": "signals",
                        "available": False,
                        "reason": type(exc).__name__,
                        "records": [],
                    }
        if source == "summary" and db_is_available(self.context):
            try:
                return self._read_summary_db(arguments, limit)
            except ConnectorUnavailable as exc:
                return {"source": "summary", "available": False, "reason": str(exc), "records": []}
            except Exception as exc:
                return {
                    "source": "summary",
                    "available": False,
                    "reason": type(exc).__name__,
                    "records": [],
                }
        return self._read_file(arguments, limit)

    def _read_signals_db(self, arguments, limit):
        table = self.profile.identifier(self.profile.table("monitor_signals"))
        columns = self.profile.get("columns.monitor_signals")
        if not table or not isinstance(columns, dict) or not columns:
            return {
                "source": "signals",
                "available": False,
                "reason": "monitor signal table is not configured in platform profile",
                "records": [],
            }
        ph = placeholder_for_context(self.context)
        date_field = self._date_field()
        metric_col = self.profile.sql_identifier(columns.get("metric_name"), "metric_name")
        date_col = self.profile.sql_identifier(
            columns.get(date_field) or columns.get("date"), date_field
        )
        emitted_col = self.profile.sql_identifier(columns.get("emitted_at"), "emitted_at")
        id_col = self.profile.sql_identifier(columns.get("signal_id"), "signal_id")
        clauses = []
        params = []
        if arguments.get("signal_name") is not None and metric_col:
            clauses.append(f"{metric_col} = {ph}")
            params.append(arguments["signal_name"])
        for dimension in self.profile.dimensions:
            value = arguments.get(dimension)
            col = self.profile.sql_identifier(dimension)
            if value is not None and col:
                clauses.append(f"{col} = {ph}")
                params.append(value)
        if arguments.get(date_field) is not None and date_col:
            clauses.append(f"{date_col} = {ph}")
            params.append(arguments[date_field])
        if arguments.get("since") is not None and emitted_col:
            clauses.append(f"{emitted_col} >= {ph}")
            params.append(arguments["since"])
        if arguments.get("until") is not None and emitted_col:
            clauses.append(f"{emitted_col} <= {ph}")
            params.append(arguments["until"])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        requested = [
            ("signal_id", "signal_id"),
            ("run_id", "run_id"),
            ("emitted_at", "emitted_at"),
            ("metric_name", "metric_name"),
            ("service", "service"),
            (date_field, date_col),
            *[(dimension, dimension) for dimension in self.profile.dimensions],
            ("value", "value"),
            ("baseline_median", "baseline_median"),
            ("z_score", "z_score"),
            ("threshold", "threshold"),
            ("severity", "severity"),
            ("signal", "signal"),
        ]
        select_columns = []
        for key, default in requested:
            col = self.profile.sql_identifier(columns.get(key), default)
            if col and col not in select_columns:
                select_columns.append(col)
        order_sql = ""
        if emitted_col:
            order_sql = f" ORDER BY {emitted_col} DESC" + (
                f", {id_col} DESC" if id_col else ""
            )
        sql = f"SELECT {', '.join(select_columns)} FROM {table} {where}{order_sql}"
        result = execute_readonly_query(
            self.context, sql, params=params, max_rows=limit
        )
        records = [dict(zip(result["columns"], row)) for row in result["rows"]]
        return {
            "source": "signals",
            "available": True,
            "records": records,
            "row_count": result["row_count"],
            "truncated": result["truncated"],
        }

    def _read_summary_db(self, arguments, limit):
        table = self.profile.identifier(self.profile.table("mart_data"))
        date_col = self.profile.sql_identifier(
            self.profile.get("columns.summary.date"),
            self._date_field(),
        )
        values = self.profile.get("columns.summary.values")
        if not table or not date_col or not isinstance(values, list):
            return {
                "source": "summary",
                "available": False,
                "reason": "summary table is not configured in platform profile",
                "records": [],
            }
        ph = placeholder_for_context(self.context)
        clauses = []
        params = []
        for dimension in self.profile.dimensions:
            if arguments.get(dimension) is not None:
                col = self.profile.sql_identifier(dimension)
                clauses.append(f"{col} = {ph}")
                params.append(arguments[dimension])
        date_field = self._date_field()
        if arguments.get(date_field) is not None:
            clauses.append(f"{date_col} = {ph}")
            params.append(arguments[date_field])
        if arguments.get("since") is not None:
            clauses.append(f"{date_col} >= {ph}")
            params.append(arguments["since"])
        if arguments.get("until") is not None:
            clauses.append(f"{date_col} <= {ph}")
            params.append(arguments["until"])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        dim_cols = [
            self.profile.sql_identifier(dimension)
            for dimension in self.profile.dimensions
            if self.profile.sql_identifier(dimension)
        ]
        value_cols = [
            self.profile.sql_identifier(item)
            for item in values
            if self.profile.sql_identifier(item)
        ]
        select_columns = [date_col, *dim_cols, *value_cols]
        order_dims = ", ".join(dim_cols)
        order_sql = f" ORDER BY {date_col} DESC" + (
            f", {order_dims}" if order_dims else ""
        )
        sql = (
            f"SELECT {', '.join(select_columns)} FROM {table} {where}{order_sql}"
        )
        result = execute_readonly_query(
            self.context, sql, params=params, max_rows=limit
        )
        records = [dict(zip(result["columns"], row)) for row in result["rows"]]
        return {
            "source": "summary",
            "available": True,
            "records": records,
            "row_count": result["row_count"],
            "truncated": result["truncated"],
        }

    def _read_file(self, arguments, limit):
        if arguments.get("path"):
            target = self._artifacts_path(arguments["path"])
        else:
            target = self._artifacts_path("signals.jsonl", allow_missing=True)
        if not target.is_file():
            return {"source": "file", "available": False, "records": []}
        text, truncated = read_text_readonly(target, max_bytes=262144)
        date_field = self._date_field()
        records = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                record = {"raw": line}
            if arguments.get("signal_name") and record.get("name") != arguments["signal_name"]:
                continue
            labels = record.get("labels") or {}
            skip = False
            for dimension in self.profile.dimensions:
                if arguments.get(dimension) and labels.get(dimension) != arguments[dimension]:
                    skip = True
                    break
            if skip:
                continue
            if arguments.get(date_field) and labels.get(date_field) != arguments[date_field]:
                continue
            records.append(record)
            if len(records) >= limit:
                break
        return {
            "source": "file",
            "available": True,
            "records": records,
            "row_count": len(records),
            "truncated": truncated or len(records) >= limit,
        }
