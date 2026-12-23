import os
import re
import time

from connectors.base import ConnectorUnavailable, to_jsonable
from safety.sql import enforce_row_limit, validate_single_select


def resolve_dsn(context):
    if context.dsn:
        return context.dsn
    for name in (
        "AGENT_READONLY_DATABASE_URL",
        "READONLY_DATABASE_URL",
        "PLATFORM_READONLY_DATABASE_URL",
        "POSTGRES_READONLY_DSN",
    ):
        value = os.environ.get(name)
        if value:
            return value
    return None


def _connect_psycopg(dsn, timeout_ms):
    try:
        import psycopg
    except ImportError:
        try:
            import psycopg2 as psycopg
        except ImportError as exc:
            raise ConnectorUnavailable("psycopg is not installed") from exc
    options = (
        "-c default_transaction_read_only=on "
        f"-c statement_timeout={int(timeout_ms)} "
        f"-c lock_timeout={int(min(timeout_ms, 1000))} "
        f"-c idle_in_transaction_session_timeout={int(max(timeout_ms * 2, 10000))}"
    )
    try:
        conn = psycopg.connect(dsn, autocommit=True, options=options, connect_timeout=5)
    except TypeError:
        conn = psycopg.connect(dsn, options=options)
    return conn


def _is_sqlite(conn):
    return "sqlite" in type(conn).__module__.lower()


def _is_postgres(conn):
    module = type(conn).__module__.lower()
    return any(token in module for token in ("psycopg", "pg8000", "postgres", "asyncpg"))


def _placeholder(conn):
    if _is_sqlite(conn):
        return "?"
    return "%s"


def _escape_percent(sql):
    out = []
    index = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        if char == "'":
            out.append(char)
            index += 1
            while index < length:
                inner = sql[index]
                if inner == "'":
                    if index + 1 < length and sql[index + 1] == "'":
                        out.append("''")
                        index += 2
                        continue
                    out.append(inner)
                    index += 1
                    break
                if inner == "%":
                    out.append("%%")
                else:
                    out.append(inner)
                index += 1
            continue
        if char == "%":
            if index + 1 < length and sql[index + 1] == "s":
                out.append("%s")
                index += 2
                continue
            if index + 1 < length and sql[index + 1] == "%":
                out.append("%%")
                index += 2
                continue
            out.append("%%")
            index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def configure_session(conn, timeout_ms):
    timeout_ms = max(1, int(timeout_ms))
    if _is_sqlite(conn):
        cur = conn.cursor()
        try:
            try:
                cur.execute("PRAGMA query_only = ON")
            except Exception:
                if getattr(conn, "in_transaction", False):
                    conn.commit()
                cur.execute("PRAGMA query_only = ON")
            cur.execute("PRAGMA query_only")
            row = cur.fetchone()
            if row and int(row[0]) != 1:
                raise ConnectorUnavailable("sqlite read-only mode could not be enabled")
        finally:
            try:
                cur.close()
            except Exception:
                pass
        return
    if not _is_postgres(conn):
        return
    try:
        if not getattr(conn, "autocommit", False):
            conn.rollback()
    except Exception:
        pass
    cur = conn.cursor()
    try:
        cur.execute("SET default_transaction_read_only = on")
        cur.execute(f"SET statement_timeout = {timeout_ms}")
        cur.execute(f"SET lock_timeout = {min(timeout_ms, 1000)}")
        cur.execute(f"SET idle_in_transaction_session_timeout = {max(timeout_ms * 2, 10000)}")
        if not getattr(conn, "autocommit", False):
            conn.commit()
    finally:
        try:
            cur.close()
        except Exception:
            pass
    try:
        if hasattr(conn, "read_only"):
            conn.read_only = True
    except Exception:
        pass


def execute_readonly_query(
    context,
    sql,
    params=None,
    max_rows=None,
    timeout_ms=None,
    db=None,
    validate=True,
    apply_limit=True,
):
    if validate:
        cleaned = validate_single_select(sql)
    else:
        cleaned = str(sql).strip().rstrip(";")
    max_rows = int(max_rows if max_rows is not None else context.max_rows or 200)
    max_rows = max(1, min(max_rows, 500))
    timeout_ms = int(timeout_ms if timeout_ms is not None else context.timeout_ms or 5000)
    timeout_ms = max(100, min(timeout_ms, 30000))

    conn = db if db is not None else context.db
    owned = False
    if conn is None:
        dsn = resolve_dsn(context)
        if not dsn:
            raise ConnectorUnavailable("read-only database connection is not configured")
        conn = _connect_psycopg(dsn, timeout_ms)
        owned = True

    if params is not None and not isinstance(params, (list, tuple)):
        raise ConnectorUnavailable("query parameters must be a list or tuple")

    configure_session(conn, timeout_ms)
    placeholder = _placeholder(conn)
    query_sql = cleaned
    if _is_postgres(conn):
        query_sql = _escape_percent(query_sql)
    if apply_limit:
        query_sql, fetch_limit = enforce_row_limit(query_sql, max_rows, placeholder=placeholder)
        query_params = list(params or []) + [fetch_limit]
    else:
        fetch_limit = max_rows + 1
        query_params = list(params or [])

    deadline = time.monotonic() + timeout_ms / 1000.0
    progress_handler = None
    if _is_sqlite(conn) and hasattr(conn, "set_progress_handler"):
        def progress_handler():
            return 1 if time.monotonic() > deadline else 0

        conn.set_progress_handler(progress_handler, 1000)

    started = time.monotonic()
    cur = None
    try:
        cur = conn.cursor()
        cur.execute(query_sql, tuple(query_params))
        rows = cur.fetchmany(fetch_limit)
        columns = [item[0] for item in cur.description] if cur.description else []
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        if progress_handler is not None and hasattr(conn, "set_progress_handler"):
            try:
                conn.set_progress_handler(None, 0)
            except Exception:
                pass
        if owned:
            try:
                conn.close()
            except Exception:
                pass

    elapsed_ms = round((time.monotonic() - started) * 1000.0, 3)
    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    converted = [[to_jsonable(value) for value in row] for row in rows]
    return {
        "columns": columns,
        "rows": converted,
        "row_count": len(converted),
        "truncated": truncated,
        "elapsed_ms": elapsed_ms,
        "max_rows": max_rows,
        "timeout_ms": timeout_ms,
    }


def placeholder_for_context(context):
    if context.db is not None and _is_sqlite(context.db):
        return "?"
    return "%s"


def db_is_available(context):
    if context.db is not None:
        return True
    return bool(resolve_dsn(context))


def connect_readonly(context):
    dsn = resolve_dsn(context)
    if not dsn:
        raise ConnectorUnavailable("read-only database connection is not configured")
    return _connect_psycopg(dsn, context.timeout_ms)
