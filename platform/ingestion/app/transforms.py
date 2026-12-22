from pathlib import Path

from app.db import read_sql


def apply_schema(conn, sql_directory):
    path = Path(sql_directory) / "00_schema.sql"
    with conn.cursor() as cur:
        cur.execute(read_sql(path))
    conn.commit()


def apply_transforms(conn, sql_directory):
    directory = Path(sql_directory)
    applied = []
    for path in sorted(directory.glob("*.sql")):
        if path.name == "00_schema.sql":
            continue
        with conn.cursor() as cur:
            cur.execute(read_sql(path))
        applied.append(path.name)
    conn.commit()
    return applied
