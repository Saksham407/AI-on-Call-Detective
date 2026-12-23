import os


class DatabasePreflightError(RuntimeError):
    pass


def _dsn_from_settings(settings):
    dsn = getattr(settings, "db_dsn", None)
    if dsn:
        return dsn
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


def ensure_database_available(settings):
    dsn = _dsn_from_settings(settings)
    if not dsn:
        raise DatabasePreflightError(
            "AGENT_READONLY_DATABASE_URL is not configured. Set it in the environment or "
            ".env for live runs, or use --bundle-dir for an offline bundle run."
        )
    try:
        try:
            import psycopg
        except ImportError:
            import psycopg2 as psycopg
    except ImportError as exc:
        raise DatabasePreflightError(
            "read-only database driver is not installed; live runs need psycopg. "
            "Use --bundle-dir for an offline bundle run."
        ) from exc
    conn = None
    try:
        options = "-c default_transaction_read_only=on -c statement_timeout=5000"
        try:
            conn = psycopg.connect(dsn, autocommit=True, options=options, connect_timeout=5)
        except TypeError:
            conn = psycopg.connect(dsn, options=options)
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
    except Exception as exc:
        raise DatabasePreflightError(
            "read-only database is unreachable "
            f"({type(exc).__name__}). Check AGENT_READONLY_DATABASE_URL and database "
            "availability, or use --bundle-dir for an offline bundle run."
        ) from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return True
