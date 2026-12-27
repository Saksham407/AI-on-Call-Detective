import json
from datetime import timezone
from pathlib import Path

from agent.grouping import group_signals, primary_group
from agent.timeline import parse_timestamp
from connectors.bundle import bundle_inventory, load_bundle_connectors
from safety.masking import redact_text, sanitize_payload


def _read_json_file(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _read_jsonl_records(path):
    records = []
    try:
        text = path.read_text(encoding="utf-8")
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


def _collect_records(bundle_dir):
    root = Path(bundle_dir)
    records = []
    for name in ("alerts.jsonl", "logs.jsonl", "metrics.jsonl", "logs/logs.jsonl"):
        records.extend(_read_jsonl_records(root / name))
    for name in ("alerts.json", "logs.json", "metrics.json"):
        payload = _read_json_file(root / name)
        if isinstance(payload, list):
            records.extend(item for item in payload if isinstance(item, dict))
        elif isinstance(payload, dict):
            items = payload.get("records") or payload.get("items") or payload.get("alerts")
            if isinstance(items, list):
                records.extend(item for item in items if isinstance(item, dict))
            else:
                records.append(payload)
    for folder_name in ("logs", "metrics"):
        folder = root / folder_name
        if folder.is_dir():
            for path in sorted(folder.glob("*.jsonl")):
                records.extend(_read_jsonl_records(path))
    return records


def _first_text(record):
    for key in ("message", "summary", "description", "title", "name", "alert", "event"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def load_bundle_incident(bundle_dir):
    root = Path(bundle_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"bundle directory not found: {root}")
    inventory = bundle_inventory(root)
    incident = None
    for name in ("incident.json", "context.json"):
        payload = _read_json_file(root / name)
        if isinstance(payload, dict):
            incident = dict(payload)
            break
    records = _collect_records(root)
    groups = group_signals(records)
    primary = primary_group(groups)
    services = []
    assets = []
    symptom = ""
    timestamps = []
    for record in records:
        service = record.get("service") or record.get("component")
        if isinstance(service, str) and service and service not in services:
            services.append(service)
        asset = record.get("asset") or record.get("resource") or record.get("target")
        if isinstance(asset, str) and asset and asset not in assets:
            assets.append(asset)
        if not symptom:
            text = _first_text(record)
            if text:
                symptom = redact_text(text)[:300]
        for key in ("timestamp", "ts", "time", "emitted_at", "started_at", "recorded_at", "checked_at"):
            parsed = parse_timestamp(record.get(key))
            if parsed is not None:
                timestamps.append(parsed)
                break
    primary_services = (primary or {}).get("services") or []
    primary_assets = (primary or {}).get("assets") or []
    if incident is None:
        incident = {
            "incident_id": f"bundle-{root.name}",
            "services": primary_services or services,
            "assets": primary_assets or assets,
            "symptom": symptom or "offline incident bundle investigation",
            "metadata": {
                "bundle_dir": str(root),
                "source": "offline_bundle",
                "signal_groups": groups,
                "primary_signal_group": primary,
            },
        }
    else:
        incident.setdefault("incident_id", f"bundle-{root.name}")
        incident.setdefault("services", primary_services or services)
        incident.setdefault("assets", primary_assets or assets)
        incident.setdefault("symptom", symptom or "offline incident bundle investigation")
        metadata = dict(incident.get("metadata") or {})
        metadata.setdefault("bundle_dir", str(root))
        metadata.setdefault("source", "offline_bundle")
        metadata.setdefault("bundle_inventory", inventory)
        metadata.setdefault("signal_groups", groups)
        metadata.setdefault("primary_signal_group", primary)
        incident["metadata"] = metadata
    if not incident.get("window") and not (
        incident.get("window_start") and incident.get("window_end")
    ):
        if timestamps:
            start = min(timestamps).astimezone(timezone.utc)
            end = max(timestamps).astimezone(timezone.utc)
            incident["window"] = {
                "start": start.isoformat().replace("+00:00", "Z"),
                "end": end.isoformat().replace("+00:00", "Z"),
            }
    incident, _stats = sanitize_payload(incident)
    return incident


def bundle_connectors(bundle_dir, context=None):
    return load_bundle_connectors(bundle_dir, context=context)
