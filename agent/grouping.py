import hashlib
import json
from datetime import timezone

from agent.timeline import parse_timestamp

SEVERITY_RANK = {"critical": 4, "high": 3, "warning": 3, "medium": 2, "low": 1, "info": 0}


def _first(record, keys):
    for key in keys:
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _nested_signal(record):
    value = record.get("signal") if isinstance(record, dict) else None
    return value if isinstance(value, dict) else {}


def _merged_labels(record):
    labels = {}
    top = record.get("labels") if isinstance(record, dict) else None
    if isinstance(top, dict):
        labels.update(top)
    inner = _nested_signal(record).get("labels")
    if isinstance(inner, dict):
        labels.update(inner)
    return labels


def signal_run_id(record):
    if not isinstance(record, dict):
        return None
    labels = _merged_labels(record)
    for key in ("run_id", "pipeline_run_id"):
        value = labels.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    inner = _nested_signal(record)
    for container in (inner, record):
        for key in ("run_id", "pipeline_run_id"):
            value = container.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
    return None


def signal_timestamp(record):
    if not isinstance(record, dict):
        return None
    inner = _nested_signal(record)
    containers = (inner, record) if inner else (record,)
    for container in containers:
        for key in (
            "timestamp",
            "ts",
            "time",
            "emitted_at",
            "recorded_at",
            "started_at",
            "checked_at",
            "date",
            "ingested_at",
        ):
            parsed = parse_timestamp(container.get(key))
            if parsed is not None:
                return parsed
    return None


def _signal_view(record, index):
    inner = _nested_signal(record)
    labels = _merged_labels(record)
    timestamp = signal_timestamp(record)
    service = _first(record, ("service", "component", "pipeline_name")) or _first(
        inner, ("service", "component", "pipeline_name")
    )
    asset = _first(record, ("asset", "resource", "target", "table")) or _first(
        inner, ("asset", "resource", "target", "table")
    )
    run_id = signal_run_id(record)
    name = _first(record, ("name", "metric_name", "metric", "signal_name", "alert", "event")) or _first(
        inner, ("name", "metric_name", "metric", "signal_name", "alert", "event")
    )
    signal_id = _first(record, ("id", "signal_id", "alert_id")) or _first(
        inner, ("id", "signal_id", "alert_id")
    )
    if not signal_id:
        digest = hashlib.sha1(
            json.dumps(
                {
                    "index": index,
                    "service": service,
                    "asset": asset,
                    "name": name,
                    "timestamp": timestamp.isoformat() if timestamp else None,
                },
                sort_keys=True,
                default=str,
            ).encode("utf-8")
        ).hexdigest()[:12]
        signal_id = f"signal-{digest}"
    attributes = record.get("attributes") if isinstance(record.get("attributes"), dict) else {}
    inner_attributes = inner.get("attributes") if isinstance(inner.get("attributes"), dict) else {}
    severity = (
        record.get("severity")
        or inner.get("severity")
        or attributes.get("severity")
        or inner_attributes.get("severity")
        or "info"
    )
    if not isinstance(severity, str):
        severity = str(severity)
    severity = severity.strip().lower()
    return {
        "index": index,
        "id": signal_id,
        "timestamp": timestamp,
        "service": service,
        "asset": asset,
        "run_id": run_id,
        "name": name,
        "severity": severity,
        "labels": labels,
    }


def _related(left, right, max_gap_seconds):
    if left["timestamp"] is not None and right["timestamp"] is not None:
        gap = abs((left["timestamp"] - right["timestamp"]).total_seconds())
        if gap > max_gap_seconds:
            return False
    shared = False
    if left["service"] and right["service"] and left["service"] == right["service"]:
        shared = True
    if left["asset"] and right["asset"] and left["asset"] == right["asset"]:
        shared = True
    if left["run_id"] and right["run_id"] and left["run_id"] == right["run_id"]:
        shared = True
    if left["name"] and right["name"] and left["name"] == right["name"]:
        shared = True
    return shared


def group_signals(signals, max_gap_seconds=900, max_signals=500):
    views = [
        _signal_view(item, index)
        for index, item in enumerate(list(signals or [])[:max_signals])
        if isinstance(item, dict)
    ]
    if not views:
        return []
    ordered = sorted(
        enumerate(views),
        key=lambda pair: (
            pair[1]["timestamp"] is None,
            pair[1]["timestamp"] or 0,
            pair[1]["id"],
            pair[0],
        ),
    )
    parent = list(range(len(views)))

    def find(item):
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left, right):
        root_left = find(left)
        root_right = find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    for position, (left_index, left) in enumerate(ordered):
        for right_index, right in ordered[position + 1 :]:
            if left["timestamp"] is not None and right["timestamp"] is not None:
                gap = (right["timestamp"] - left["timestamp"]).total_seconds()
                if gap > max_gap_seconds:
                    break
            if _related(left, right, max_gap_seconds):
                union(left_index, right_index)

    clusters = {}
    for index, view in enumerate(views):
        clusters.setdefault(find(index), []).append(view)
    groups = []
    for members in clusters.values():
        members.sort(
            key=lambda item: (
                item["timestamp"] is None,
                item["timestamp"] or 0,
                item["id"],
            )
        )
        timestamps = [item["timestamp"] for item in members if item["timestamp"] is not None]
        first_seen = min(timestamps) if timestamps else None
        last_seen = max(timestamps) if timestamps else None
        services = sorted({item["service"] for item in members if item["service"]})
        assets = sorted({item["asset"] for item in members if item["asset"]})
        run_ids = sorted({item["run_id"] for item in members if item["run_id"]})
        names = sorted({item["name"] for item in members if item["name"]})
        severity = max(
            (item["severity"] for item in members),
            key=lambda value: SEVERITY_RANK.get(value, 0),
        )
        identity = json.dumps(
            {
                "signal_ids": [item["id"] for item in members],
                "services": services,
                "assets": assets,
                "first_seen": first_seen.isoformat() if first_seen else None,
            },
            sort_keys=True,
        )
        group_id = "grp-" + hashlib.sha1(identity.encode("utf-8")).hexdigest()[:10]
        reasons = []
        if services:
            reasons.append(f"shared service(s): {', '.join(services)}")
        if assets:
            reasons.append(f"shared asset(s): {', '.join(assets)}")
        if run_ids:
            reasons.append(f"shared run id(s): {', '.join(run_ids)}")
        if names:
            reasons.append(f"signal names: {', '.join(names[:5])}")
        groups.append(
            {
                "group_id": group_id,
                "signal_count": len(members),
                "signal_ids": [item["id"] for item in members],
                "services": services,
                "assets": assets,
                "run_ids": run_ids,
                "names": names[:10],
                "severity": severity,
                "first_seen": first_seen.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
                if first_seen
                else None,
                "last_seen": last_seen.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
                if last_seen
                else None,
                "reason": "; ".join(reasons) or "signals within time window",
            }
        )
    groups.sort(
        key=lambda item: (
            -SEVERITY_RANK.get(item["severity"], 0),
            item["first_seen"] or "9999",
            item["group_id"],
        )
    )
    return groups


def primary_group(groups):
    if not groups:
        return None
    return sorted(
        groups,
        key=lambda item: (
            -SEVERITY_RANK.get(item["severity"], 0),
            item["first_seen"] or "9999",
            -item["signal_count"],
            item["group_id"],
        ),
    )[0]


def group_evidence_records(evidence_list, max_gap_seconds=900):
    signals = []
    for evidence in evidence_list or []:
        if not isinstance(evidence, dict):
            continue
        content = evidence.get("masked_content", evidence.get("content"))
        if isinstance(content, dict) and "data" in content:
            content = content["data"]
        if not isinstance(content, dict):
            continue
        records = content.get("records")
        if not isinstance(records, list):
            continue
        source = evidence.get("source") or "evidence"
        for record in records:
            if not isinstance(record, dict):
                continue
            item = dict(record)
            item.setdefault("id", f"{evidence.get('id')}:{len(signals)}")
            item.setdefault("source", source)
            signals.append(item)
    return group_signals(signals, max_gap_seconds=max_gap_seconds)
