from connectors.base import ArgumentError, Connector, ConnectorUnavailable, UnsafeQueryError
from connectors.db import execute_readonly_query
from safety.sql import SqlValidationError, validate_single_select


class SqlSelectConnector(Connector):
    name = "sql_select"
    description = "Run a single bounded read-only SELECT against the warehouse."
    primary_argument = "sql"
    argument_schema = {
        "type": "object",
        "properties": {
            "sql": {"type": "string"},
            "query": {"type": "string"},
            "params": {"type": "array"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            "timeout_ms": {"type": "integer", "minimum": 100, "maximum": 30000},
        },
        "required": ["sql"],
        "additionalProperties": False,
    }

    def normalize_arguments(self, arguments):
        if "query" in arguments and "sql" not in arguments:
            arguments["sql"] = arguments.pop("query")
        if isinstance(arguments.get("params"), tuple):
            arguments["params"] = list(arguments["params"])
        if not arguments.get("sql"):
            raise ArgumentError("missing required argument: sql")
        return arguments

    def validate_sql(self, sql):
        try:
            return validate_single_select(sql)
        except SqlValidationError as exc:
            raise UnsafeQueryError(str(exc)) from exc

    def _run(self, arguments):
        sql = arguments["sql"]
        try:
            self.validate_sql(sql)
            result = execute_readonly_query(
                self.context,
                sql,
                params=arguments.get("params"),
                max_rows=arguments.get("limit"),
                timeout_ms=arguments.get("timeout_ms"),
            )
        except SqlValidationError as exc:
            raise UnsafeQueryError(str(exc)) from exc
        except ConnectorUnavailable as exc:
            return {"available": False, "reason": str(exc), "records": [], "rows": []}
        records = [dict(zip(result["columns"], row)) for row in result["rows"]]
        return {
            "available": True,
            "columns": result["columns"],
            "rows": result["rows"],
            "records": records,
            "row_count": result["row_count"],
            "truncated": result["truncated"],
        }
