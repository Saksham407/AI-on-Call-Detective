import re

from connectors.base import ArgumentError, Connector, ConnectorUnavailable
from connectors.db import db_is_available, execute_readonly_query, placeholder_for_context


PRIVILEGES = (
    "SELECT",
    "INSERT",
    "UPDATE",
    "DELETE",
    "TRUNCATE",
    "REFERENCES",
    "TRIGGER",
)
PRIVILEGE_COLUMNS = (
    "can_select",
    "can_insert",
    "can_update",
    "can_delete",
    "can_truncate",
    "can_references",
    "can_trigger",
)
TABLE_REF_RE = re.compile(
    r"\b(?:table|relation)\s+\"?([A-Za-z_][A-Za-z0-9_.]*)\"?",
    re.IGNORECASE,
)
QUALIFIED_RE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\b"
)


def _normalize_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise ArgumentError("argument must be a string or a list of strings")
    cleaned = []
    for item in value:
        if not isinstance(item, str):
            raise ArgumentError("list arguments must contain strings")
        text = item.strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned


class PermissionsConnector(Connector):
    name = "permissions"
    description = (
        "Inspect effective read-only privileges of database roles on warehouse tables."
    )
    argument_schema = {
        "type": "object",
        "properties": {
            "tables": {"type": "array"},
            "table": {"type": "string"},
            "roles": {"type": "array"},
            "role": {"type": "string"},
            "schemas": {"type": "array"},
            "error": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            "timeout_ms": {"type": "integer", "minimum": 100, "maximum": 30000},
        },
        "additionalProperties": False,
    }

    def normalize_arguments(self, arguments):
        tables = _normalize_list(arguments.get("tables"))
        if arguments.get("table"):
            for item in _normalize_list(arguments.get("table")):
                if item not in tables:
                    tables.append(item)
        roles = _normalize_list(arguments.get("roles"))
        if arguments.get("role"):
            for item in _normalize_list(arguments.get("role")):
                if item not in roles:
                    roles.append(item)
        schemas = _normalize_list(arguments.get("schemas"))
        arguments["tables"] = tables
        arguments["roles"] = roles
        arguments["schemas"] = schemas
        arguments.pop("table", None)
        arguments.pop("role", None)
        return arguments

    @staticmethod
    def _extract_tables_from_error(text):
        if not text:
            return []
        found = []
        for match in QUALIFIED_RE.finditer(str(text)):
            schema, table = match.group(1), match.group(2)
            if schema.lower() in {"pg_catalog", "information_schema"}:
                continue
            candidate = f"{schema}.{table}"
            if candidate not in found:
                found.append(candidate)
        for match in TABLE_REF_RE.finditer(str(text)):
            candidate = match.group(1).strip("\"'.")
            if candidate and candidate not in found:
                found.append(candidate)
        return found

    @staticmethod
    def _is_sqlite(context):
        if context.db is None:
            return False
        return "sqlite" in type(context.db).__module__.lower()

    def _run(self, arguments):
        if not db_is_available(self.context):
            return {
                "available": False,
                "reason": "read-only database connection is not configured",
                "records": [],
                "row_count": 0,
                "tables": [],
                "roles": [],
            }
        if self._is_sqlite(self.context):
            return {
                "available": False,
                "reason": "role privilege inspection requires PostgreSQL",
                "records": [],
                "row_count": 0,
                "tables": [],
                "roles": [],
            }
        requested_tables = list(arguments.get("tables") or [])
        extracted_tables = self._extract_tables_from_error(arguments.get("error"))
        target_tables = list(requested_tables)
        for item in extracted_tables:
            if item not in target_tables:
                target_tables.append(item)
        schemas = list(arguments.get("schemas") or [])
        if not schemas:
            schemas = list(self.profile.schemas())
            if "public" not in schemas:
                schemas.append("public")
        roles = list(arguments.get("roles") or [])
        ph = placeholder_for_context(self.context)
        clauses = [
            "c.relkind IN ('r', 'p', 'v', 'm', 'f')",
            "LEFT(r.rolname, 3) <> 'pg_'",
            "n.nspname IN (" + ", ".join(ph for _ in schemas) + ")",
        ]
        params = list(schemas)
        if target_tables:
            table_clauses = []
            for item in target_tables:
                parts = item.split(".")
                if len(parts) == 2 and all(parts):
                    table_clauses.append(f"(n.nspname = {ph} AND c.relname = {ph})")
                    params.extend(parts)
                else:
                    table_clauses.append(f"c.relname = {ph}")
                    params.append(item)
            clauses.append("(" + " OR ".join(table_clauses) + ")")
        if roles:
            clauses.append("r.rolname IN (" + ", ".join(ph for _ in roles) + ")")
            params.extend(roles)
        sql = (
            "SELECT r.rolname AS role_name, n.nspname AS table_schema, "
            "c.relname AS table_name, "
            "has_table_privilege(r.rolname, c.oid, 'SELECT') AS can_select, "
            "has_table_privilege(r.rolname, c.oid, 'INSERT') AS can_insert, "
            "has_table_privilege(r.rolname, c.oid, 'UPDATE') AS can_update, "
            "has_table_privilege(r.rolname, c.oid, 'DELETE') AS can_delete, "
            "has_table_privilege(r.rolname, c.oid, 'TRUNCATE') AS can_truncate, "
            "has_table_privilege(r.rolname, c.oid, 'REFERENCES') AS can_references, "
            "has_table_privilege(r.rolname, c.oid, 'TRIGGER') AS can_trigger "
            "FROM pg_roles r "
            "CROSS JOIN pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY n.nspname, c.relname, r.rolname"
        )
        try:
            result = execute_readonly_query(
                self.context,
                sql,
                params=params,
                max_rows=int(arguments.get("limit", 200)),
                timeout_ms=arguments.get("timeout_ms"),
            )
        except ConnectorUnavailable as exc:
            return {
                "available": False,
                "reason": str(exc),
                "records": [],
                "row_count": 0,
                "tables": [],
                "roles": [],
            }
        records = []
        missing_privileges = []
        for row in result["rows"]:
            record = dict(zip(result["columns"], row))
            privileges = {}
            for name, column in zip(PRIVILEGES, PRIVILEGE_COLUMNS):
                privileges[name] = bool(record.get(column))
            missing = [name for name in PRIVILEGES if not privileges[name]]
            schema = record.get("table_schema")
            table = record.get("table_name")
            entry = {
                "role": record.get("role_name"),
                "table": f"{schema}.{table}",
                "table_schema": schema,
                "table_name": table,
                "privileges": privileges,
                "missing_privileges": missing,
            }
            records.append(entry)
            if missing:
                missing_privileges.append(
                    {
                        "role": entry["role"],
                        "table": entry["table"],
                        "privileges": missing,
                    }
                )
        tables = sorted({item["table"] for item in records})
        role_names = sorted({item["role"] for item in records if item.get("role")})
        return {
            "available": True,
            "source": "db",
            "requested_tables": requested_tables,
            "extracted_tables": extracted_tables,
            "tables": tables,
            "roles": role_names,
            "records": records,
            "row_count": len(records),
            "truncated": result["truncated"],
            "missing_privileges": missing_privileges,
            "summary": (
                f"Inspected effective table privileges for {len(role_names)} role(s) "
                f"across {len(tables)} table(s); {len(missing_privileges)} role/table "
                "pairs have missing privileges."
            ),
        }
