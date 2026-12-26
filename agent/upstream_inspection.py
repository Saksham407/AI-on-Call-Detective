import json
import re


IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


def _profile():
    return None


def _evidence_records(evidence):
    if not isinstance(evidence, dict):
        return []
    payload = evidence.get("masked_content", evidence.get("content"))
    if isinstance(payload, dict) and payload.get("trust") == "untrusted" and "data" in payload:
        payload = payload["data"]
    if not isinstance(payload, dict):
        return []
    records = payload.get("records")
    return [item for item in records if isinstance(item, dict)] if isinstance(records, list) else []


def failure_text(incident, evidence_store):
    parts = []
    if incident is not None:
        parts.append(str(getattr(incident, "symptom", "") or ""))
        metadata = getattr(incident, "metadata", None)
        if isinstance(metadata, dict):
            parts.append(json.dumps(metadata, default=str))
    for evidence in (evidence_store or {}).values():
        if not isinstance(evidence, dict):
            continue
        source = str(evidence.get("source") or "").lower()
        if source not in {"failed_checks", "quality_checks", "logs", "metrics"}:
            continue
        for record in _evidence_records(evidence):
            parts.append(json.dumps(record, default=str))
    return " ".join(parts).lower()


def should_inspect(incident, evidence_store, triggers):
    terms = [str(term or "").strip().lower() for term in (triggers or []) if str(term or "").strip()]
    if not terms:
        return False
    text = failure_text(incident, evidence_store)
    return any(
        re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text)
        for term in terms
    )


def schema_tables(evidence_store):
    tables = {}
    for evidence in (evidence_store or {}).values():
        if not isinstance(evidence, dict) or evidence.get("source") != "schema":
            continue
        for record in _evidence_records(evidence):
            schema_name = str(record.get("table_schema") or "").strip()
            table_name = str(record.get("table_name") or record.get("table") or "").strip()
            columns = record.get("columns")
            if not table_name or not isinstance(columns, list):
                continue
            names = []
            for column in columns:
                if isinstance(column, dict):
                    name = str(column.get("column_name") or column.get("name") or "").strip()
                else:
                    name = str(column or "").strip()
                if name and IDENTIFIER_RE.match(name):
                    names.append(name)
            if not names:
                continue
            qualified = f"{schema_name}.{table_name}" if schema_name else table_name
            tables[qualified] = names
            tables.setdefault(table_name, names)
    return tables


def _match_table(name, tables):
    text = str(name or "").strip()
    if text in tables:
        return text, tables[text]
    lowered = text.lower()
    for table_name, columns in tables.items():
        if table_name.lower() == lowered or table_name.lower().endswith("." + lowered):
            return table_name, columns
    for table_name, columns in tables.items():
        if lowered.endswith("." + table_name.lower()) or lowered in table_name.lower():
            return table_name, columns
    return "", []


def immediate_upstream(asset, lineage_walk, tables):
    nodes = {
        str(item.get("name")): item
        for item in ((lineage_walk or {}).get("nodes") or [])
        if isinstance(item, dict) and item.get("name")
    }
    candidates = []
    seed_names = []
    if asset:
        lowered = str(asset).lower()
        for name in nodes:
            if name.lower() == lowered or name.lower() in lowered or lowered in name.lower():
                seed_names.append(name)
    if not seed_names and nodes:
        seed_names = sorted(nodes.keys())
    for seed in seed_names:
        node = nodes.get(seed) or {}
        upstream = node.get("upstream") if isinstance(node.get("upstream"), list) else []
        if not upstream:
            for item in nodes.values():
                if item.get("depth") == 1:
                    upstream.append(item.get("name"))
        for name in upstream:
            if not name:
                continue
            table, columns = _match_table(name, tables)
            if table and columns:
                raw = {}
                upstream_node = nodes.get(str(name)) or {}
                if isinstance(upstream_node.get("raw"), dict):
                    raw = upstream_node["raw"]
                candidates.append(
                    {
                        "seed": seed,
                        "table": table,
                        "columns": columns,
                        "primary_key": raw.get("primary_key") or raw.get("primary_keys"),
                    }
                )
                break
        if candidates:
            break
    return candidates[0] if candidates else {}


def _primary_key(columns, declared):
    if isinstance(declared, str) and declared in columns:
        return [declared]
    if isinstance(declared, list):
        keys = [str(item) for item in declared if str(item) in columns]
        if keys:
            return keys
    for column in columns:
        lowered = column.lower()
        if lowered == "id" or lowered.endswith("_id"):
            return [column]
    return []


def build_inspection_sql(table, columns, primary_key=None):
    if not table or not IDENTIFIER_RE.match(str(table)):
        return ""
    safe_columns = [str(column) for column in columns if IDENTIFIER_RE.match(str(column))]
    if not safe_columns:
        return ""
    keys = _primary_key(safe_columns, primary_key)
    selects = ["COUNT(*) AS row_count"]
    for column in safe_columns[:12]:
        selects.append(f"COUNT(*) - COUNT({column}) AS nulls_{column}")
    if keys:
        if len(keys) == 1:
            selects.append(
                f"COUNT(*) - COUNT(DISTINCT {keys[0]}) AS duplicate_key_rows"
            )
        else:
            concat = " || '|' || ".join(f"CAST({key} AS TEXT)" for key in keys[:4])
            selects.append(
                f"COUNT(*) - COUNT(DISTINCT {concat}) AS duplicate_key_rows"
            )
    return f"SELECT {', '.join(selects)} FROM {table}"


def inspection_summary(target, payload):
    if not target:
        return ""
    records = _evidence_records({"masked_content": payload})
    record = records[0] if records else {}
    if not record:
        return ""
    nulls = {
        key: value
        for key, value in record.items()
        if str(key).startswith("nulls_")
    }
    parts = [
        f"UPSTREAM_INPUT_INSPECTION: table={target.get('table')} "
        f"seed={target.get('seed')} row_count={record.get('row_count')} "
        f"duplicate_key_rows={record.get('duplicate_key_rows')}"
    ]
    if nulls:
        parts.append("nulls=" + json.dumps(nulls, sort_keys=True))
    return " ".join(parts)
