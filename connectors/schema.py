import re

from connectors.base import Connector, ConnectorUnavailable
from connectors.db import db_is_available, execute_readonly_query, placeholder_for_context
from safety.paths import read_text_readonly


CREATE_TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\s*\((.*?)\)\s*;",
    re.IGNORECASE | re.DOTALL,
)


class SchemaConnector(Connector):
    name = "schema"
    description = "Inspect warehouse tables and columns, or the schema DDL file."
    argument_schema = {
        "type": "object",
        "properties": {
            "schema": {"type": "string"},
            "table": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            "source": {"type": "string", "enum": ["auto", "db", "file"]},
        },
        "additionalProperties": False,
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        schemas = self.profile.schemas()
        self.argument_schema = {
            "type": "object",
            "properties": {
                "schema": {"type": "string", **({"enum": schemas} if schemas else {})},
                "table": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
                "source": {"type": "string", "enum": ["auto", "db", "file"]},
            },
            "additionalProperties": False,
        }

    def _run(self, arguments):
        source = arguments.get("source", "auto")
        limit = int(arguments.get("limit", 200))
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
        return self._read_file(arguments, limit)

    def _read_db(self, arguments, limit):
        ph = placeholder_for_context(self.context)
        schemas = self.profile.schemas()
        clauses = []
        params = []
        if schemas:
            clauses.append(
                "table_schema IN (" + ", ".join(ph for _ in schemas) + ")"
            )
            params.extend(schemas)
        if arguments.get("schema") is not None:
            clauses = [f"table_schema = {ph}"]
            params = [arguments["schema"]]
        if arguments.get("table") is not None:
            clauses.append(f"table_name = {ph}")
            params.append(arguments["table"])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT table_schema, table_name, column_name, data_type, is_nullable, "
            "column_default, ordinal_position "
            f"FROM information_schema.columns {where} "
            "ORDER BY table_schema, table_name, ordinal_position"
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

    def _read_file(self, arguments, limit):
        configured = self.profile.path("schema_file", "warehouse/sql/00_schema.sql")
        relative = configured.replace("\\", "/")
        parent = relative.rsplit("/", 1)[0] if "/" in relative else ""
        filename = relative.rsplit("/", 1)[-1]
        path = self._platform_path(filename, parent)
        text, truncated = read_text_readonly(path, max_bytes=262144)
        tables = []
        for match in CREATE_TABLE_RE.finditer(text):
            schema_name = match.group(1)
            table_name = match.group(2)
            if arguments.get("schema") and schema_name != arguments["schema"]:
                continue
            if arguments.get("table") and table_name != arguments["table"]:
                continue
            columns = []
            for raw_line in re.split(r",\s*(?![^()]*\))", match.group(3)):
                line = raw_line.strip()
                if not line:
                    continue
                upper = line.upper()
                if upper.startswith(
                    ("PRIMARY KEY", "UNIQUE", "CONSTRAINT", "FOREIGN KEY", "CHECK")
                ):
                    continue
                parts = line.split()
                if len(parts) >= 2:
                    columns.append(
                        {
                            "column_name": parts[0].strip('"'),
                            "data_type": " ".join(parts[1:]),
                        }
                    )
            tables.append(
                {
                    "table_schema": schema_name,
                    "table_name": table_name,
                    "columns": columns[:limit],
                }
            )
            if len(tables) >= limit:
                break
        return {
            "source": "file",
            "available": True,
            "records": tables,
            "row_count": len(tables),
            "truncated": truncated,
        }
