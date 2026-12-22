import psycopg


def connect(dsn, statement_timeout_ms=None):
    kwargs = {}
    if statement_timeout_ms:
        kwargs["options"] = f"-c statement_timeout={int(statement_timeout_ms)}"
    return psycopg.connect(dsn, **kwargs)


def read_sql(path):
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()
