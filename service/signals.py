import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agent.platform_profile import load_platform_profile
from agent.timeline import parse_timestamp
from safety.masking import sanitize_payload


SIGNAL_STANDARD_KEYS = {
    "id",
    "signal_id",
    "schema_version",
    "incident_id",
    "connector",
    "source",
    "kind",
    "name",
    "metric_name",
    "service",
    "asset",
    "timestamp",
    "ts",
    "time",
    "emitted_at",
    "observed_at",
    "ingested_at",
    "value",
    "metric_value",
    "unit",
    "labels",
    "attributes",
    "raw_ref",
    "dedupe_key",
    "message",
    "summary",
    "description",
    "severity",
    "status",
}

SEVERITY_MAP = {
    "critical": "critical",
    "high": "high",
    "error": "high",
    "warning": "medium",
    "warn": "medium",
    "medium": "medium",
    "low": "low",
    "info": "info",
}


def _utc_now():
    return datetime.now(timezone.utc)


def _iso_z(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _slug(value):
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").lower()).strip("_")


def _floor_ten(value):
    return value.replace(minute=(value.minute // 10) * 10, second=0, microsecond=0)


def _ceil_ten(value):
    floored = _floor_ten(value)
    if floored == value:
        return floored
    return floored + timedelta(minutes=10)


def _canonical(value):
    return json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))


def _repo_root():
    return Path(__file__).resolve().parents[1]


def _workspace_root(workspace_root=None):
    if workspace_root:
        return Path(workspace_root).resolve()
    env = os.environ.get("WORKSPACE_ROOT")
    if env:
        return Path(env).resolve()
    return _repo_root()


def _parse_json_text(text):
    stripped = str(text or "").strip()
    if not stripped:
        raise ValueError("signal payload is empty")
    try:
        return json.loads(stripped)
    except ValueError:
        records = []
        for line in stripped.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError as exc:
                raise ValueError(f"invalid JSON signal payload: {exc}") from exc
            if isinstance(item, list):
                records.extend(item)
            else:
                records.append(item)
        if not records:
            raise ValueError("signal payload is empty")
        return records


def is_incident_context(payload):
    if not isinstance(payload, dict):
        return False
    if "symptom" not in payload:
        return False
    if "name" in payload or "kind" in payload or "signal_id" in payload:
        return False
    return any(key in payload for key in ("services", "assets", "window", "window_start", "window_end"))


def _extract_signal_records(payload):
    if isinstance(payload, dict):
        for key in ("signal", "signals", "alerts", "records", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
            if isinstance(value, dict):
                return [value]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        return [payload]
    raise ValueError("signal payload must be a JSON object, a JSON list, or JSON Lines")


def parse_signal_payload(payload, now=None, window=None, profile=None):
    """Accept any Signal JSON document and return an incident context dict.

    Supports a single Signal object, a list of Signal objects, JSON Lines, and
    wrappers such as {"signal": ...}, {"signals": [...]}, {"alerts": [...]}.
    An already-formed incident context is passed through unchanged.
    """
    if isinstance(payload, str):
        payload = _parse_json_text(payload)
    if is_incident_context(payload):
        incident, _stats = sanitize_payload(dict(payload))
        return incident
    raw_records = _extract_signal_records(payload)
    if not raw_records:
        raise ValueError("no signal records found in payload")
    if window is None and isinstance(payload, dict) and isinstance(payload.get("window"), dict):
        window = payload.get("window")
    normalized = [normalize_signal(record, now=now) for record in raw_records]
    return build_incident_from_signals(
        normalized, now=now, window=window, profile=profile
    )


def normalize_signal(record, now=None):
    now = now or _utc_now()
    if not isinstance(record, dict):
        raise ValueError("signal record must be a JSON object")
    item = dict(record)
    nested = item.get("signal")
    if isinstance(nested, dict) and not item.get("name") and not item.get("kind"):
        merged = dict(nested)
        for key, value in item.items():
            if key != "signal" and key not in merged:
                merged[key] = value
        item = merged

    labels = item.get("labels") if isinstance(item.get("labels"), dict) else {}
    attributes = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
    attributes = dict(attributes)
    for key in ("message", "summary", "description", "severity", "status"):
        if key in item and key not in attributes and item[key] is not None:
            attributes[key] = item[key]

    extra_fields = {
        key: value
        for key, value in item.items()
        if key not in SIGNAL_STANDARD_KEYS and key not in {"signal", "window"}
    }
    if extra_fields:
        attributes.setdefault("fields", extra_fields)

    name = (
        item.get("name")
        or item.get("metric_name")
        or item.get("event")
        or item.get("alert")
        or attributes.get("metric")
        or "signal"
    )
    name = str(name)
    raw_id = item.get("id") or item.get("signal_id") or item.get("alert_id")
    if not raw_id:
        digest = hashlib.sha1(
            _canonical(
                {
                    "name": name,
                    "service": item.get("service"),
                    "asset": item.get("asset"),
                    "timestamp": item.get("timestamp") or item.get("emitted_at"),
                    "value": item.get("value", item.get("metric_value")),
                }
            ).encode("utf-8")
        ).hexdigest()[:16]
        raw_id = f"sig:external:{digest}"
    signal_id = str(raw_id)

    timestamp_value = (
        item.get("timestamp")
        or item.get("ts")
        or item.get("time")
        or item.get("observed_at")
        or item.get("emitted_at")
        or item.get("ingested_at")
    )
    timestamp = parse_timestamp(timestamp_value) or now
    ingested = parse_timestamp(item.get("ingested_at")) or now

    service = item.get("service") or labels.get("service") or attributes.get("service")
    asset = item.get("asset") or labels.get("asset") or attributes.get("asset")
    value = item.get("value")
    if value is None:
        value = item.get("metric_value")
    raw_ref = item.get("raw_ref")
    if not isinstance(raw_ref, dict):
        raw_ref = {
            "connector": str(item.get("connector") or item.get("source") or "signal-json"),
            "locator": f"signal:{signal_id}",
            "fetched_at": _iso_z(ingested),
        }

    incident_id = item.get("incident_id") or f"sig-{_slug(signal_id)}"
    signal = {
        "id": signal_id,
        "schema_version": str(item.get("schema_version") or "1.0"),
        "incident_id": str(incident_id),
        "connector": str(item.get("connector") or item.get("source") or "signal-json"),
        "kind": str(item.get("kind") or "event"),
        "name": name,
        "timestamp": _iso_z(timestamp),
        "ingested_at": _iso_z(ingested),
        "labels": {str(key): value for key, value in labels.items()},
        "attributes": attributes,
        "raw_ref": raw_ref,
    }
    if service is not None:
        signal["service"] = str(service)
    if asset is not None:
        signal["asset"] = str(asset)
    if value is not None:
        try:
            signal["value"] = float(value)
        except (TypeError, ValueError):
            signal["value"] = value
    if item.get("unit") is not None:
        signal["unit"] = str(item["unit"])
    if item.get("dedupe_key") is not None:
        signal["dedupe_key"] = str(item["dedupe_key"])
    signal, _stats = sanitize_payload(signal)
    return signal


def _run_id_from_signal(signal):
    labels = signal.get("labels") if isinstance(signal.get("labels"), dict) else {}
    for key in ("run_id", "pipeline_run_id"):
        if labels.get(key):
            return str(labels[key])
    raw_ref = signal.get("raw_ref") if isinstance(signal.get("raw_ref"), dict) else {}
    locator = str(raw_ref.get("locator") or "")
    match = re.search(r"[?&]run_id=([^&\s]+)", locator)
    if match:
        return match.group(1)
    attributes = signal.get("attributes") if isinstance(signal.get("attributes"), dict) else {}
    for key in ("run_id", "pipeline_run_id"):
        if attributes.get(key):
            return str(attributes[key])
    return None


def _severity_from_signal(signal):
    attributes = signal.get("attributes") if isinstance(signal.get("attributes"), dict) else {}
    raw = str(attributes.get("severity") or signal.get("severity") or "").strip().lower()
    return SEVERITY_MAP.get(raw, "medium")


def _signal_priority(signal, profile=None):
    p = profile or load_platform_profile()
    name = str(signal.get("name") or "")
    order = p.signal_priorities
    return (order.get(name, 50), name, str(signal.get("id") or ""))


def build_incident_from_signals(signals, now=None, window=None, profile=None):
    if not signals:
        raise ValueError("at least one signal is required")
    p = profile or load_platform_profile()
    now = now or _utc_now()
    ordered = sorted(signals, key=lambda item: _signal_priority(item, p))
    primary = ordered[0]
    ts_values = [
        stamp
        for stamp in (parse_timestamp(item.get("timestamp")) for item in ordered)
        if stamp is not None
    ]
    if isinstance(window, dict) and (window.get("start") or window.get("end")):
        start = parse_timestamp(window.get("start")) or _floor_ten(now)
        end = parse_timestamp(window.get("end")) or _ceil_ten(now)
    else:
        min_ts = min(ts_values) if ts_values else now
        max_ts = max(ts_values) if ts_values else now
        if (now - max_ts).total_seconds() > 3600:
            start = _floor_ten(min_ts - timedelta(minutes=10))
            end = _ceil_ten(max_ts + timedelta(minutes=10))
        else:
            start = _floor_ten(min(min_ts, now))
            end = max(_ceil_ten(now), _ceil_ten(max_ts))
    if end < start:
        end = start + timedelta(minutes=10)

    run_id = None
    for signal in ordered:
        run_id = _run_id_from_signal(signal)
        if run_id:
            break
    services = sorted({str(item.get("service")) for item in ordered if item.get("service")})
    assets = sorted({str(item.get("asset")) for item in ordered if item.get("asset")})
    attributes = primary.get("attributes") if isinstance(primary.get("attributes"), dict) else {}
    symptom = str(
        attributes.get("message")
        or primary.get("message")
        or primary.get("summary")
        or primary.get("description")
        or primary.get("name")
        or "monitoring signal"
    ).strip()
    severity = _severity_from_signal(primary)
    metadata = {
        "source": "signal_json",
        "signal": primary,
        "signals": ordered[:25],
        "signal_id": primary.get("id"),
        "signal_name": primary.get("name"),
        "signal_timestamp": primary.get("timestamp"),
        "severity": severity,
        "raw_ref": primary.get("raw_ref"),
    }
    if run_id:
        metadata["run_id"] = run_id
    labels = primary.get("labels") if isinstance(primary.get("labels"), dict) else {}
    if labels.get("status"):
        metadata["status"] = labels["status"]
    incident = {
        "incident_id": str(primary.get("incident_id") or f"sig-{_slug(primary.get('id'))}"),
        "services": services,
        "assets": assets,
        "symptom": symptom,
        "severity": severity,
        "window": {"start": _iso_z(start), "end": _iso_z(end)},
        "metadata": metadata,
    }
    incident, _stats = sanitize_payload(incident)
    return incident


def _read_jsonl(path):
    records = []
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return records
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            records.append(item)
    return records


def _load_signals_from_db(dsn, limit=200, profile=None):
    if not dsn:
        return []
    p = profile or load_platform_profile()
    table = p.identifier(p.table("monitor_signals"))
    columns = p.get("columns.monitor_signals")
    if not table or not isinstance(columns, dict):
        return []
    signal_col = p.sql_identifier(columns.get("signal"), "signal")
    emitted_col = p.sql_identifier(columns.get("emitted_at"), "emitted_at")
    id_col = p.sql_identifier(columns.get("signal_id"), "signal_id")
    if not signal_col:
        return []
    try:
        try:
            import psycopg
        except ImportError:
            import psycopg2 as psycopg
        options = "-c default_transaction_read_only=on -c statement_timeout=5000"
        try:
            conn = psycopg.connect(dsn, autocommit=True, options=options, connect_timeout=3)
        except TypeError:
            conn = psycopg.connect(dsn, options=options)
        try:
            with conn.cursor() as cur:
                order = []
                if emitted_col:
                    order.append(f"{emitted_col} DESC")
                if id_col:
                    order.append(f"{id_col} DESC")
                order_sql = (" ORDER BY " + ", ".join(order)) if order else ""
                cur.execute(
                    f"SELECT {signal_col} FROM {table}{order_sql} LIMIT %s",
                    (int(limit),),
                )
                rows = cur.fetchall()
        finally:
            conn.close()
    except Exception:
        return []
    signals = []
    for row in rows:
        value = row[0] if row else None
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                continue
        if isinstance(value, dict):
            signals.append(value)
    return signals


def load_available_signals(workspace_root=None, dsn=None, include_samples=True):
    root = _workspace_root(workspace_root)
    platform_root = Path(os.environ.get("PLATFORM_ROOT") or root / "platform").resolve()
    artifacts_dir = Path(os.environ.get("ARTIFACTS_DIR") or platform_root / "artifacts").resolve()
    dsn = dsn or (
        os.environ.get("AGENT_READONLY_DATABASE_URL")
        or os.environ.get("READONLY_DATABASE_URL")
        or os.environ.get("PLATFORM_READONLY_DATABASE_URL")
        or os.environ.get("POSTGRES_READONLY_DSN")
    )
    profile = load_platform_profile(
        workspace_root=root, platform_root=platform_root
    )
    live = []
    seen = set()
    for signal in _load_signals_from_db(dsn, profile=profile):
        signal, _stats = sanitize_payload(signal)
        marker = str(signal.get("id") or _canonical(signal))
        if marker in seen:
            continue
        seen.add(marker)
        live.append({"source": "db", "signal": signal})
    for signal in _read_jsonl(artifacts_dir / "signals.jsonl"):
        signal, _stats = sanitize_payload(signal)
        marker = str(signal.get("id") or _canonical(signal))
        if marker in seen:
            continue
        seen.add(marker)
        live.append({"source": "artifacts", "signal": signal})
    samples = []
    if include_samples:
        sample_dir = root / "examples" / "signals"
        if sample_dir.is_dir():
            for path in sorted(sample_dir.glob("*.json")):
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                records = payload if isinstance(payload, list) else [payload]
                for index, record in enumerate(records):
                    if not isinstance(record, dict):
                        continue
                    if "signal" in record and isinstance(record["signal"], dict):
                        record = record["signal"]
                    record, _stats = sanitize_payload(record)
                    samples.append(
                        {
                            "source": "sample",
                            "name": path.name if len(records) == 1 else f"{path.name}#{index + 1}",
                            "signal": record,
                        }
                    )
    return {"signals": live, "samples": samples}
