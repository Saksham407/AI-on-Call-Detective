import re
from datetime import date, datetime, time, timezone


TIMESTAMP_KEYS = {
    "timestamp",
    "ts",
    "time",
    "event_time",
    "started_at",
    "finished_at",
    "checked_at",
    "emitted_at",
    "summary_date",
    "date",
    "created_at",
    "updated_at",
    "onset_at",
    "fetched_at",
    "first_seen",
    "recorded_at",
}

ISO_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?\b"
)


def parse_timestamp(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, date):
        result = datetime.combine(value, time.min, tzinfo=timezone.utc)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            if len(text) == 10:
                result = datetime.combine(date.fromisoformat(text), time.min, tzinfo=timezone.utc)
            else:
                result = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def normalize_timestamp_utc(value):
    parsed = parse_timestamp(value)
    if parsed is None:
        return value
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _phase_for(key, description):
    text = f"{key} {description}".lower()
    if any(token in text for token in ("onset", "start", "begin", "first", "created", "shipped")):
        return "onset"
    if any(token in text for token in ("propagat", "cascade", "spread")):
        return "propagation"
    if any(token in text for token in ("mitigat", "resolved", "recover", "fixed")):
        return "mitigation"
    if any(token in text for token in ("finished", "completed", "checked", "emitted", "detected", "alert", "end")):
        return "detection"
    return "unknown"


def _unwrap_content(evidence):
    if isinstance(evidence, dict):
        content = evidence.get("masked_content")
        if content is None:
            content = evidence.get("content")
        if isinstance(content, dict) and "data" in content:
            return content["data"]
        return content
    content = getattr(evidence, "masked_content", None)
    if content is None:
        content = getattr(evidence, "content", None)
    if isinstance(content, dict) and "data" in content:
        return content["data"]
    return content


def _evidence_field(evidence, key, default=None):
    if isinstance(evidence, dict):
        return evidence.get(key, default)
    return getattr(evidence, key, default)


def build_timeline(evidence_list, max_entries=200):
    entries = []
    seen = set()
    for evidence in evidence_list or []:
        evidence_id = _evidence_field(evidence, "id") or ""
        source = _evidence_field(evidence, "source") or "connector"
        evidence_timestamp = parse_timestamp(_evidence_field(evidence, "timestamp"))
        content = _unwrap_content(evidence)
        extracted = False

        def add(timestamp, phase, description, service=None, asset=None, key=""):
            nonlocal extracted
            if timestamp is None:
                return
            description = str(description or "").strip()[:240]
            if not description:
                description = f"{source} event"
            identity = (evidence_id, timestamp, description)
            if identity in seen:
                return
            seen.add(identity)
            extracted = True
            entries.append(
                {
                    "timestamp": timestamp,
                    "phase": phase or _phase_for(key, description),
                    "description": description,
                    "service": service,
                    "asset": asset,
                    "evidence_ids": [evidence_id] if evidence_id else [],
                }
            )

        def walk(node, path="", depth=0, service=None, asset=None):
            if depth > 8:
                return
            if isinstance(node, dict):
                local_service = node.get("service") if isinstance(node.get("service"), str) else service
                local_asset = node.get("asset") if isinstance(node.get("asset"), str) else asset
                for key, value in node.items():
                    lowered = str(key).lower()
                    child_path = f"{path}.{key}" if path else str(key)
                    if lowered in TIMESTAMP_KEYS and isinstance(value, (str, datetime, date)):
                        parsed = parse_timestamp(value)
                        if parsed is not None:
                            description = f"{source} {child_path}={value}"
                            add(parsed, _phase_for(lowered, description), description, local_service, local_asset, lowered)
                            continue
                    walk(value, child_path, depth + 1, local_service, local_asset)
            elif isinstance(node, (list, tuple)):
                for index, item in enumerate(node):
                    walk(item, f"{path}[{index}]", depth + 1, service, asset)
            elif isinstance(node, str):
                for match in ISO_RE.finditer(node):
                    parsed = parse_timestamp(match.group(0))
                    if parsed is not None:
                        snippet = node.strip()[:160]
                        add(parsed, _phase_for(path, snippet), f"{source}: {snippet}", service, asset, path)

        walk(content)
        if not extracted and evidence_timestamp is not None:
            add(
                evidence_timestamp,
                "unknown",
                f"{source} evidence collected",
                None,
                None,
                "evidence",
            )

    entries.sort(
        key=lambda item: (
            item["timestamp"],
            item["evidence_ids"][0] if item["evidence_ids"] else "",
            item["description"],
        )
    )
    return entries[:max_entries]
