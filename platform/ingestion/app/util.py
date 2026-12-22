from datetime import datetime, timezone
import os
import time
import uuid


def utc_now():
    return datetime.now(timezone.utc)


def iso_z(value=None):
    value = value or utc_now()
    if isinstance(value, str):
        return value
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_iso(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    text = str(value)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text).astimezone(timezone.utc)


def new_run_id(prefix):
    stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}-{stamp}-{uuid.uuid4().hex[:8]}"


def duration_ms(started):
    if isinstance(started, (int, float)):
        return round((time.perf_counter() - started) * 1000.0, 2)
    return round((utc_now() - started).total_seconds() * 1000.0, 2)
