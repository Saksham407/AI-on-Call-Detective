import json
import sys

import psycopg

from app.config import database_dsn, get_config, status_file


def main():
    try:
        config = get_config()
        path = status_file(config)
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if payload.get("status") != "succeeded":
            raise SystemExit(1)
        dsn = database_dsn(config)
        with psycopg.connect(dsn, connect_timeout=3) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM marts.daily_delivery_summary")
                count = int(cur.fetchone()[0])
        if count <= 0:
            raise SystemExit(1)
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
