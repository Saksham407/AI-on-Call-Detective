from datetime import date, timedelta
import json
import re

from agent.platform_profile import load_platform_profile
from agent.timeline import parse_timestamp


VOLUME_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def _profile(profile):
    return profile if profile is not None else load_platform_profile()


def _inner(record):
    value = record.get("signal") if isinstance(record, dict) else None
    return value if isinstance(value, dict) else {}


def _labels(record):
    labels = {}
    if not isinstance(record, dict):
        return labels
    top = record.get("labels")
    if isinstance(top, dict):
        labels.update(top)
    inner = _inner(record).get("labels")
    if isinstance(inner, dict):
        labels.update(inner)
    return labels


def _first_text(container, keys):
    if not isinstance(container, dict):
        return None
    for key in keys:
        value = container.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def metric_signal_name(record):
    inner = _inner(record)
    return _first_text(
        record, ("name", "metric_name", "metric", "signal_name")
    ) or _first_text(inner, ("name", "metric_name", "metric", "signal_name"))


def is_metric_signal(record, profile=None):
    if not isinstance(record, dict):
        return False
    p = _profile(profile)
    standard = p.metric_standard
    if not standard:
        return False
    name = metric_signal_name(record) or ""
    lowered = name.lower()
    known_names = {item.lower() for item in p.metric_signal_names()}
    if lowered in known_names:
        return True
    if any(term.lower() in lowered for term in p.metric_signal_terms() if term):
        return True
    labels = _labels(record)
    dims = p.dimensions
    date_labels = p.metric_date_labels()
    kind = str(record.get("kind") or _inner(record).get("kind") or "").lower()
    if kind == "metric" and dims and any(key in labels for key in dims):
        return True
    if date_labels and dims and any(key in labels for key in date_labels) and any(
        key in labels for key in dims
    ):
        return True
    return False


def normalize_date(value):
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        return None
    match = VOLUME_DATE_RE.search(value)
    if not match:
        return None
    try:
        return date.fromisoformat(match.group(0)).isoformat()
    except ValueError:
        return None


def _date_from_labels(record, inner, p):
    labels = _labels(record)
    sources = [labels, record, inner]
    for key in p.metric_date_labels():
        for source in sources:
            if isinstance(source, dict) and source.get(key) is not None:
                parsed = normalize_date(source.get(key))
                if parsed:
                    return parsed
    for container in (record, inner):
        attrs = container.get("attributes") if isinstance(container, dict) else None
        if isinstance(attrs, dict):
            for key in ("message", "description", "summary"):
                parsed = normalize_date(str(attrs.get(key) or ""))
                if parsed:
                    return parsed
        for key in ("message", "description", "summary"):
            parsed = normalize_date(str(container.get(key) or ""))
            if parsed:
                return parsed
    for container in (record, inner):
        for key in ("timestamp", "ts", "time", "emitted_at", "recorded_at"):
            parsed = parse_timestamp(container.get(key))
            if parsed is not None:
                return parsed.date().isoformat()
    return None


def extract_metric_targets(records, profile=None):
    p = _profile(profile)
    targets = []
    seen = set()
    for record in records or []:
        if not is_metric_signal(record, p):
            continue
        inner = _inner(record)
        labels = _labels(record)
        name = metric_signal_name(record)
        flagged_date = _date_from_labels(record, inner, p)
        if not flagged_date:
            continue
        dimensions = {}
        for key in p.dimensions:
            value = labels.get(key) or record.get(key) or inner.get(key)
            if value is not None and str(value).strip():
                dimensions[key] = str(value).strip()
        marker = (flagged_date, tuple(sorted(dimensions.items())))
        if marker in seen:
            continue
        seen.add(marker)
        targets.append(
            {
                "name": name or "metric",
                "asset": _first_text(record, ("asset", "resource", "target", "table"))
                or _first_text(inner, ("asset", "resource", "target", "table")),
                "service": _first_text(record, ("service", "component", "pipeline_name"))
                or _first_text(inner, ("service", "component", "pipeline_name")),
                "date": flagged_date,
                "dimensions": dimensions,
                "signal_id": record.get("id")
                or record.get("signal_id")
                or inner.get("id"),
            }
        )
    return targets


def query_dates_for_targets(targets, weeks=4):
    flagged = sorted({item["date"] for item in targets})
    baseline = set()
    for value in flagged:
        try:
            day = date.fromisoformat(value)
        except ValueError:
            continue
        for offset in range(1, weeks + 1):
            baseline.add((day - timedelta(days=7 * offset)).isoformat())
    return flagged, sorted(baseline - set(flagged))


def _sql_date_list(dates):
    validated = []
    for value in dates:
        day = normalize_date(value)
        if day:
            validated.append(day)
    return sorted(set(validated))


def _layer_date_expression(layer, alias):
    column = layer.get("date_column")
    if not column:
        return None
    kind = str(layer.get("date_kind") or "date").lower()
    if kind in {"timestamp_utc", "timestamp", "timestamptz"}:
        return f"({alias}.{column} AT TIME ZONE 'UTC')::date"
    return f"{alias}.{column}"


def _sql_literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def _target_dimension_values(targets, profile):
    dims = profile.dimensions
    combinations = []
    for target in targets or []:
        if not isinstance(target, dict):
            continue
        dimensions = target.get("dimensions")
        if not isinstance(dimensions, dict):
            dimensions = {}
        values = []
        complete = True
        for dim in dims:
            value = dimensions.get(dim)
            text = "" if value is None else str(value).strip()
            if not text:
                complete = False
                break
            values.append(text)
        if complete:
            marker = tuple(values)
            if marker not in combinations:
                combinations.append(marker)
    return combinations


def build_volume_counts_sql(dates, profile=None, targets=None):
    p = _profile(profile)
    standard = p.metric_standard
    layers = p.metric_layers()
    ordered = _sql_date_list(dates)
    if not ordered or not layers:
        return ""
    date_output = str(standard.get("date_output_name") or "date")
    layer_output = str(standard.get("layer_output_name") or "layer")
    count_output = str(standard.get("count_output_name") or "count")
    dims = p.dimensions
    dimension_values = (
        _target_dimension_values(targets, p) if targets is not None else []
    )
    if targets and dims and not dimension_values:
        return ""
    slices = []
    if dims and dimension_values:
        for day in ordered:
            for values_tuple in dimension_values:
                slices.append((day, values_tuple))
    values = ", ".join(f"({_sql_literal(value)}::date)" for value in ordered)
    slice_cte = ""
    if slices:
        slice_columns = ", ".join([date_output, *dims])
        slice_values = ", ".join(
            "(" + ", ".join(
                [f"{_sql_literal(day)}::date", *[_sql_literal(value) for value in values]]
            ) + ")"
            for day, values in slices
        )
        slice_cte = f", requested_slices({slice_columns}) AS (VALUES {slice_values})"
    ctes = []
    for layer in layers:
        name = p.sql_identifier(layer.get("name"))
        table = p.identifier(layer.get("table"))
        alias = p.sql_identifier(layer.get("alias") or "a")
        if not name or not table or not alias:
            continue
        date_expr = _layer_date_expression(layer, alias)
        if not date_expr:
            continue
        count_sql = str(layer.get("count_sql") or "COUNT(*)")
        dim_columns = layer.get("dimensions")
        if not isinstance(dim_columns, dict):
            dim_columns = {}
        dim_selects = []
        dim_filters = []
        missing_dimension = False
        for dim in dims:
            col = p.sql_identifier(dim_columns.get(dim), dim)
            if not col:
                missing_dimension = True
                break
            dim_selects.append(f"{alias}.{col} AS {dim}")
            dim_filters.append(f"{alias}.{col}")
        if dims and missing_dimension:
            continue
        where_sql = f"{date_expr} IN (SELECT {date_output} FROM requested_dates)"
        if slices and dims:
            where_sql += (
                f" AND ({date_expr}, {', '.join(dim_filters)}) IN "
                f"(SELECT {', '.join([date_output, *dims])} FROM requested_slices)"
            )
        select_cols = [
            f"{_sql_literal(name)} AS {layer_output}",
            f"{date_expr}::text AS {date_output}",
            *dim_selects,
            f"{count_sql}::bigint AS {count_output}",
        ]
        group_count = 2 + len(dim_selects)
        ctes.append(
            f"{name}_counts AS (SELECT "
            + ", ".join(select_cols)
            + f" FROM {table} {alias}"
            + f" WHERE {where_sql}"
            + " GROUP BY "
            + ", ".join(str(index) for index in range(1, group_count + 1))
            + ")"
        )
    if not ctes:
        return ""
    joined_ctes = ", ".join(ctes)
    layer_names = [
        name
        for name in dict.fromkeys(
            p.sql_identifier(layer.get("name")) for layer in layers
        )
        if name and f"{name}_counts AS" in joined_ctes
    ]
    select_cols = [layer_output, date_output, *[dim for dim in dims], count_output]
    union_sql = " UNION ALL ".join(
        f"SELECT {', '.join(select_cols)} FROM {name}_counts" for name in layer_names
    )
    order_cols = [date_output, *dims, layer_output]
    return (
        f"WITH requested_dates({date_output}) AS (VALUES "
        + values
        + ")"
        + slice_cte
        + ", "
        + joined_ctes
        + f" {union_sql} ORDER BY {', '.join(order_cols)}"
    )


def quality_checks_sql(profile=None):
    p = _profile(profile)
    return " ".join(p.quality_checks_query.split())


def failed_checks_sql(profile=None, run_id=None):
    p = _profile(profile)
    base = " ".join(p.failed_checks_query.split())
    if not base:
        return ""
    lowered = base.lower()
    if run_id:
        if " where " in lowered:
            base += " AND run_id = %s"
        else:
            base += " WHERE run_id = %s"
    if " order by " not in base.lower():
        base += " ORDER BY recorded_at DESC"
    return base


def evidence_payload(evidence):
    if not isinstance(evidence, dict):
        return None
    content = evidence.get("masked_content")
    if content is None:
        content = evidence.get("content")
    if isinstance(content, dict) and content.get("trust") == "untrusted" and "data" in content:
        content = content["data"]
    return content


def evidence_records(evidence):
    payload = evidence_payload(evidence)
    if isinstance(payload, dict):
        records = payload.get("records")
        if isinstance(records, list):
            return [item for item in records if isinstance(item, dict)]
        rows = payload.get("rows")
        if isinstance(rows, list):
            return [item for item in rows if isinstance(item, dict)]
    return []


def _record_value(record, keys):
    for key in keys:
        if key in record:
            return record[key]
    lowered = {str(key).lower(): value for key, value in record.items()}
    for key in keys:
        if key.lower() in lowered:
            return lowered[key.lower()]
    return None


def _normalize_layer(value, p):
    text = str(value or "").strip().lower()
    for layer, aliases in p.metric_layer_aliases().items():
        if text == layer.lower() or text in {alias.lower() for alias in aliases}:
            return layer
    return text


def _to_int(value):
    try:
        if value is None or isinstance(value, bool):
            return None
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _layer_column_names(p):
    names = p._list("metric_standard.layer_column_names")
    return names or ["layer", "source_layer", "src", "source"]


def _value_column_names(p):
    return p._list("metric_standard.value_columns") or ["count", "n", "rows"]


def parse_layer_rows(records, profile=None):
    p = _profile(profile)
    layer_keys = _layer_column_names(p)
    value_keys = _value_column_names(p)
    date_keys = list(dict.fromkeys([*p.metric_date_labels(), "date", "dt"]))
    dims = p.dimensions
    rows = {}
    for record in records:
        layer = _normalize_layer(_record_value(record, layer_keys), p)
        day = normalize_date(_record_value(record, date_keys))
        if not layer or not day:
            continue
        dim_values = tuple(
            str(_record_value(record, (dim,)) or "").strip() for dim in dims
        )
        count = _to_int(_record_value(record, value_keys))
        if count is None:
            continue
        key = (day, dim_values, layer)
        rows[key] = rows.get(key, 0) + count
    return rows


def _count_for(rows, day, dimensions, layer, p):
    dims = p.dimensions
    dimensions = dimensions if isinstance(dimensions, dict) else {}
    wanted = []
    for dim in dims:
        value = dimensions.get(dim)
        text = "" if value is None else str(value).strip()
        if not text:
            return None
        wanted.append(text)
    wanted_tuple = tuple(wanted)
    total = 0
    matched = False
    for (row_day, row_dims, row_layer), count in rows.items():
        if row_day != day or row_layer != layer:
            continue
        if row_dims != wanted_tuple:
            continue
        total += count
        matched = True
    return total if matched else None


def _bool_value(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in {"true", "t", "1", "yes", "passed"}


def runs_healthy(run_history_evidence):
    records = evidence_records(run_history_evidence)
    if not records:
        return False, "no run_history records"
    latest = {}
    for index, record in enumerate(records):
        pipeline = str(
            _record_value(record, ("pipeline_name", "pipeline", "service"))
            or "pipeline"
        )
        finished = parse_timestamp(
            _record_value(record, ("finished_at", "recorded_at", "started_at"))
        )
        timestamp = finished.timestamp() if finished else -index
        current = latest.get(pipeline)
        if current is None or timestamp > current[0]:
            latest[pipeline] = (timestamp, record)
    failed = []
    for pipeline, (_timestamp, record) in latest.items():
        status = str(_record_value(record, ("status", "state")) or "").lower()
        error_message = _record_value(record, ("error_message", "error"))
        if status != "succeeded" or error_message:
            failed.append(f"{pipeline}:{status or 'unknown'}")
    if failed:
        return False, "latest runs unhealthy: " + ", ".join(sorted(failed))
    return True, f"latest runs succeeded for {len(latest)} pipeline(s)"


def checks_healthy(failed_checks_evidence, quality_checks_evidence):
    failed_records = evidence_records(failed_checks_evidence)
    if failed_records:
        return False, f"{len(failed_records)} failed quality check(s)"
    quality_records = evidence_records(quality_checks_evidence)
    if quality_records:
        failed = []
        for record in quality_records:
            passed = _bool_value(_record_value(record, ("passed", "ok", "success")))
            if not passed:
                failed.append(
                    str(_record_value(record, ("metric_name", "name", "check")) or "check")
                )
        if failed:
            return False, "failed quality check(s): " + ", ".join(sorted(set(failed)))
        return True, f"{len(quality_records)} quality check(s) passed"
    payload = evidence_payload(failed_checks_evidence)
    if isinstance(payload, dict) and payload.get("available") is not False:
        return True, "no failed quality checks reported"
    return False, "quality checks unavailable"


def build_assessment(
    targets,
    evidence_store,
    volume_evidence_id,
    run_history_evidence_id,
    failed_checks_evidence_id,
    quality_checks_evidence_id,
    profile=None,
):
    p = _profile(profile)
    layers = [str(layer.get("name")) for layer in p.metric_layers() if layer.get("name")]
    quantity = p.quantity
    volume_evidence = evidence_store.get(volume_evidence_id) or {}
    rows = parse_layer_rows(evidence_records(volume_evidence), p)
    flagged_dates, baseline_dates = query_dates_for_targets(targets)
    target_results = []
    mismatches = []
    first_layer = layers[0] if layers else None
    last_layer = layers[-1] if layers else None
    for target in targets:
        day = target["date"]
        dims = target["dimensions"]
        counts = {
            layer: _count_for(rows, day, dims, layer, p) for layer in layers
        }
        baseline_rows = []
        if first_layer and last_layer:
            for prior in baseline_dates:
                first_count = _count_for(rows, prior, dims, first_layer, p)
                last_count = _count_for(rows, prior, dims, last_layer, p)
                if first_count is not None or last_count is not None:
                    baseline_rows.append(
                        {
                            "date": prior,
                            first_layer: first_count,
                            last_layer: last_count,
                        }
                    )
        reconciles = bool(layers) and all(
            counts.get(layer) is not None for layer in layers
        ) and len({counts.get(layer) for layer in layers}) == 1
        item = {
            "name": target.get("name"),
            "asset": target.get("asset"),
            "date": day,
            "dimensions": dims,
            "reconciles": reconciles,
            "earlier_same_weekdays": baseline_rows,
            "quantity": quantity,
        }
        for layer in layers:
            item[layer] = counts.get(layer)
        target_results.append(item)
        if not reconciles:
            mismatches.append(item)
    run_ok, run_reason = runs_healthy(
        evidence_store.get(run_history_evidence_id) or {}
    )
    check_ok, check_reason = checks_healthy(
        evidence_store.get(failed_checks_evidence_id) or {},
        evidence_store.get(quality_checks_evidence_id) or {},
    )
    reconciles_all = bool(target_results) and not mismatches
    assessment = {
        "applicable": bool(targets),
        "quantity": quantity,
        "layers": layers,
        "flagged_dates": flagged_dates,
        "earlier_same_weekday_dates": baseline_dates,
        "targets": target_results,
        "reconciles_across_layers": reconciles_all,
        "layer_mismatches": mismatches,
        "runs_healthy": run_ok,
        "runs_reason": run_reason,
        "checks_healthy": check_ok,
        "checks_reason": check_reason,
        "volume_evidence_id": volume_evidence_id,
        "quality_checks_evidence_id": quality_checks_evidence_id,
        "run_history_evidence_id": run_history_evidence_id,
        "failed_checks_evidence_id": failed_checks_evidence_id,
        "explanation_evidence_ids": [],
        "allowed": False,
        "reasons": [],
    }
    return assessment


def _expected_change_terms(p):
    terms = p.expected_change_terms()
    terms.extend(p.expected_change_file_hints())
    for filename in p.expected_change_files():
        stem = str(filename).rsplit("/", 1)[-1].rsplit(".", 1)[0]
        if stem:
            terms.append(stem)
    return [term.lower() for term in dict.fromkeys(terms) if str(term).strip()]


def explanation_matches(evidence, targets, profile=None):
    if not isinstance(evidence, dict):
        return None
    p = _profile(profile)
    source = str(evidence.get("source") or "").strip().lower()
    allowed_sources = {item.lower() for item in p.expected_change_sources()}
    if allowed_sources and source and source not in allowed_sources:
        return None
    payload = evidence_payload(evidence)
    combined = {
        "payload": payload,
        "source": evidence.get("source"),
        "arguments": evidence.get("arguments") or {},
    }
    text = json.dumps(combined, sort_keys=True, default=str, ensure_ascii=False).lower()
    dates = sorted({item["date"] for item in targets})
    matched_dates = [day for day in dates if day in text]
    if not matched_dates:
        return None
    matched_terms = [term for term in _expected_change_terms(p) if term in text]
    if not matched_terms:
        return None
    return {
        "evidence_id": evidence.get("id"),
        "source": evidence.get("source"),
        "dates": matched_dates,
        "terms": matched_terms[:5],
    }


def guard_false_alarm(assessment, cited_ids, evidence_store, profile=None):
    p = _profile(profile)
    result = dict(assessment or {})
    explanation = []
    explanation_ids = []
    if result.get("applicable"):
        targets = result.get("targets") or []
        for evidence_id in cited_ids or []:
            evidence = evidence_store.get(evidence_id) or {}
            match = explanation_matches(evidence, targets, p)
            if match:
                explanation.append(match)
                explanation_ids.append(evidence_id)
    result["explanation_evidence_ids"] = explanation_ids
    result["explanation_matches"] = explanation
    reasons = []
    if not result.get("applicable"):
        reasons.append("no metric or volume signal targets were collected")
    if result.get("applicable") and not result.get("reconciles_across_layers"):
        mismatches = result.get("layer_mismatches") or []
        layers = result.get("layers") or []
        details = ", ".join(
            f"{item.get('date')} {item.get('dimensions')} "
            + " ".join(f"{layer}={item.get(layer)}" for layer in layers)
            for item in mismatches[:4]
        )
        reasons.append(
            "layer counts do not reconcile for like quantities"
            + (f": {details}" if details else "")
        )
    if result.get("applicable") and not result.get("runs_healthy"):
        reasons.append(f"runs are not healthy ({result.get('runs_reason')})")
    if result.get("applicable") and not result.get("checks_healthy"):
        reasons.append(f"quality checks are not healthy ({result.get('checks_reason')})")
    if result.get("applicable") and not explanation_ids:
        reasons.append(
            "no cited config, calendar, planned-event, or recent-commit evidence explains expected volume change for the flagged date"
        )
    allowed = (
        bool(result.get("applicable"))
        and bool(result.get("reconciles_across_layers"))
        and bool(result.get("runs_healthy"))
        and bool(result.get("checks_healthy"))
        and bool(explanation_ids)
    )
    result["allowed"] = allowed
    result["reasons"] = reasons
    return result


def assessment_summary(assessment):
    if not assessment or not assessment.get("applicable"):
        return ""
    layers = assessment.get("layers") or []
    last_layer = layers[-1] if layers else "final"
    lines = [
        f"VOLUME_STANDARD_EVIDENCE: quantity={assessment.get('quantity')}; "
        f"flagged_dates={assessment.get('flagged_dates')}; "
        f"earlier_same_weekdays={assessment.get('earlier_same_weekday_dates')}; "
        f"reconciles_across_layers={assessment.get('reconciles_across_layers')}; "
        f"runs_healthy={assessment.get('runs_healthy')} ({assessment.get('runs_reason')}); "
        f"checks_healthy={assessment.get('checks_healthy')} ({assessment.get('checks_reason')})."
    ]
    for item in (assessment.get("targets") or [])[:6]:
        dims = item.get("dimensions") or {}
        dim_text = "/".join(f"{key}={value}" for key, value in dims.items()) or "all"
        baseline = [
            f"{row.get('date')}:{row.get(last_layer)}"
            for row in (item.get("earlier_same_weekdays") or [])[:4]
        ]
        layer_text = " ".join(f"{layer}={item.get(layer)}" for layer in layers)
        lines.append(
            f"- {item.get('date')} {dim_text} ({item.get('name')}): "
            f"{layer_text} reconciles={item.get('reconciles')} "
            f"earlier_{last_layer}={baseline}"
        )
    if assessment.get("explanation_evidence_ids"):
        lines.append(
            "cited_expected_change_evidence="
            + ", ".join(assessment.get("explanation_evidence_ids"))
        )
    return "\n".join(lines)
