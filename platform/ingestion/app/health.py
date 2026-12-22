import time

from psycopg.types.json import Jsonb

from app.client import CarrierAPIError, CarrierClient
from app.util import iso_z


def record_service_health(conn, run_id, service, status, latency_ms=None, details=None):
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO ops.service_health (run_id, checked_at, service, status, latency_ms, details)
            VALUES (%s, %s::timestamptz, %s, %s, %s, %s)
            """,
            (run_id, iso_z(), service, status, latency_ms, Jsonb(details or {})),
        )


def check_postgres(conn):
    started = time.perf_counter()
    with conn.cursor() as cur:
        cur.execute("SELECT 1")
        cur.fetchone()
    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return True, latency_ms, {"query": "SELECT 1"}


def check_carrier_api(client):
    started = time.perf_counter()
    try:
        payload = client.health()
    except CarrierAPIError as exc:
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return False, latency_ms, {"error": str(exc)}
    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
    healthy = payload.get("status") == "ok"
    return healthy, latency_ms, {
        "status": payload.get("status"),
        "version": payload.get("version"),
        "dataset": payload.get("dataset"),
    }
