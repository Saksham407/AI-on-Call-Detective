from datetime import date, timedelta
import json
import re

from agent.timeline import parse_timestamp

DIMENSION_KEYS = ("carrier", "service_level")

EXPECTED_CHANGE_TERMS = (
    "holiday",
    "calendar",
    "planned",
    "scheduled",
    "schedule",
    "expected",
    "reduced",
    "lower volume",
    "lower shipment volume",
    "closure",
    "closed",
    "event",
    "promotion",
    "seasonal",
    "maintenance",
    "volume_factor",
    "holiday_volume_factors",
)

VOLUME_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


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


def is_metric_signal(record):
    if not isinstance(record, dict):
        return False
    name = metric_signal_name(record) or ""
    lowered = name.lower()
    if lowered.startswith("pipeline."):
        return False
    labels = _labels(record)
    kind = str(record.get("kind") or _inner(record).get("kind") or "").lower()
    if "summary_date" in labels or "volume" in lowered:
        return True
    if kind == "metric" and any(
        key in labels for key in ("metric", "carrier", "service_level")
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


def extract_metric_targets(records):
    targets = []
    seen = set()
    for record in records or []:
        if not is_metric_signal(record):
            continue
        inner = _inner(record)
        labels = _labels(record)
        name = metric_signal_name(record)
        flagged_date = normalize_date(
            labels.get("summary_date")
            or labels.get("date")
            or record.get("summary_date")
            or inner.get("summary_date")
        )
        if not flagged_date:
            for container in (record, inner):
                for key in ("timestamp", "ts", "time", "emitted_at", "recorded_at"):
                    parsed = parse_timestamp(container.get(key))
                    if parsed is not None:
                        flagged_date = parsed.date().isoformat()
                        break
                if flagged_date:
                    break
        if not flagged_date:
            continue
        dimensions = {}
        for key in DIMENSION_KEYS:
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


def build_volume_counts_sql(dates):
    ordered = _sql_date_list(dates)
    if not ordered:
        return ""
    values = ", ".join(f"('{value}'::date)" for value in ordered)
    date_list = ", ".join(f"DATE '{value}'" for value in ordered)
    return (
        "WITH requested_dates(summary_date) AS (VALUES "
        + values
        + "), source_counts AS ("
        "SELECT 'source' AS source_layer, "
        "(s.shipped_at AT TIME ZONE 'UTC')::date::text AS summary_date, "
        "s.carrier, s.service_level, COUNT(*)::bigint AS shipment_count "
        "FROM raw.shipments s "
        "WHERE (s.shipped_at AT TIME ZONE 'UTC')::date IN (SELECT summary_date FROM requested_dates) "
        "GROUP BY 1, 2, 3, 4"
        "), staging_counts AS ("
        "SELECT 'staging' AS source_layer, "
        "(s.shipped_at AT TIME ZONE 'UTC')::date::text AS summary_date, "
        "s.carrier, s.service_level, COUNT(*)::bigint AS shipment_count "
        "FROM staging.stg_shipments s "
        "WHERE (s.shipped_at AT TIME ZONE 'UTC')::date IN (SELECT summary_date FROM requested_dates) "
        "GROUP BY 1, 2, 3, 4"
        "), mart_counts AS ("
        "SELECT 'mart' AS source_layer, "
        "m.summary_date::text AS summary_date, "
        "m.carrier, m.service_level, COALESCE(SUM(m.total_shipments), 0)::bigint AS shipment_count "
        "FROM marts.daily_delivery_summary m "
        "WHERE m.summary_date IN (" + date_list + ") "
        "GROUP BY 1, 2, 3, 4"
        ") SELECT source_layer, summary_date, carrier, service_level, shipment_count "
        "FROM source_counts UNION ALL SELECT source_layer, summary_date, carrier, service_level, shipment_count "
        "FROM staging_counts UNION ALL SELECT source_layer, summary_date, carrier, service_level, shipment_count "
        "FROM mart_counts ORDER BY summary_date, carrier, service_level, source_layer"
    )


QUALITY_CHECKS_SQL = (
    "SELECT q.run_id, q.metric_name, q.metric_value, q.threshold, q.passed, q.recorded_at "
    "FROM ops.data_quality_metrics q "
    "WHERE q.run_id = ("
    "SELECT r.run_id FROM ops.pipeline_runs r WHERE r.pipeline_name = 'ingestion' "
    "ORDER BY r.started_at DESC LIMIT 1"
    ") ORDER BY q.id"
)


CONFIG_NAME_HINTS = (
    "calendar",
    "planned",
    "event",
    "schedule",
    "holiday",
    "maintenance",
)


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


def _normalize_layer(value):
    text = str(value or "").strip().lower()
    if text in {"source", "raw", "raw.shipments"}:
        return "source"
    if text in {"staging", "stg", "staging.stg_shipments"}:
        return "staging"
    if text in {"mart", "marts", "marts.daily_delivery_summary"}:
        return "mart"
    return text


def _to_int(value):
    try:
        if value is None or isinstance(value, bool):
            return None
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def parse_layer_rows(records):
    rows = {}
    for record in records:
        layer = _normalize_layer(
            _record_value(record, ("source_layer", "layer", "src", "source"))
        )
        day = normalize_date(
            _record_value(record, ("summary_date", "date", "dt"))
        )
        if not layer or not day:
            continue
        carrier = str(_record_value(record, ("carrier",)) or "").strip()
        service_level = str(
            _record_value(record, ("service_level",)) or ""
        ).strip()
        count = _to_int(
            _record_value(
                record,
                ("shipment_count", "n", "count", "total_shipments", "rows"),
            )
        )
        if count is None:
            continue
        key = (day, carrier, service_level, layer)
        rows[key] = rows.get(key, 0) + count
    return rows


def _count_for(rows, day, dimensions, layer):
    total = 0
    matched = False
    for (row_day, carrier, service_level, row_layer), count in rows.items():
        if row_day != day or row_layer != layer:
            continue
        if dimensions.get("carrier") is not None and carrier != dimensions["carrier"]:
            continue
        if (
            dimensions.get("service_level") is not None
            and service_level != dimensions["service_level"]
        ):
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
):
    volume_evidence = evidence_store.get(volume_evidence_id) or {}
    rows = parse_layer_rows(evidence_records(volume_evidence))
    flagged_dates, baseline_dates = query_dates_for_targets(targets)
    target_results = []
    mismatches = []
    for target in targets:
        day = target["date"]
        dims = target["dimensions"]
        counts = {
            layer: _count_for(rows, day, dims, layer)
            for layer in ("source", "staging", "mart")
        }
        baseline_rows = []
        for prior in baseline_dates:
            mart_count = _count_for(rows, prior, dims, "mart")
            source_count = _count_for(rows, prior, dims, "source")
            if mart_count is not None or source_count is not None:
                baseline_rows.append(
                    {
                        "date": prior,
                        "source": source_count,
                        "mart": mart_count,
                    }
                )
        reconciles = (
            counts["source"] is not None
            and counts["staging"] is not None
            and counts["mart"] is not None
            and counts["source"] == counts["staging"] == counts["mart"]
        )
        item = {
            "name": target.get("name"),
            "asset": target.get("asset"),
            "date": day,
            "dimensions": dims,
            "source": counts["source"],
            "staging": counts["staging"],
            "mart": counts["mart"],
            "reconciles": reconciles,
            "earlier_same_weekdays": baseline_rows,
            "quantity": "shipments_by_shipped_date",
        }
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
        "quantity": "shipments_by_shipped_date",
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


def explanation_matches(evidence, targets):
    if not isinstance(evidence, dict):
        return None
    payload = evidence_payload(evidence)
    text = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False).lower()
    dates = sorted({item["date"] for item in targets})
    matched_dates = [day for day in dates if day in text]
    if not matched_dates:
        return None
    matched_terms = [term for term in EXPECTED_CHANGE_TERMS if term in text]
    if not matched_terms:
        return None
    return {
        "evidence_id": evidence.get("id"),
        "source": evidence.get("source"),
        "dates": matched_dates,
        "terms": matched_terms[:5],
    }


def guard_false_alarm(assessment, cited_ids, evidence_store):
    result = dict(assessment or {})
    explanation = []
    explanation_ids = []
    if result.get("applicable"):
        targets = result.get("targets") or []
        for evidence_id in cited_ids or []:
            evidence = evidence_store.get(evidence_id) or {}
            match = explanation_matches(evidence, targets)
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
        details = ", ".join(
            f"{item.get('date')} {item.get('dimensions')} "
            f"source={item.get('source')} staging={item.get('staging')} mart={item.get('mart')}"
            for item in mismatches[:4]
        )
        reasons.append(
            "layer counts do not reconcile for like shipment counts"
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
    lines = [
        "VOLUME_STANDARD_EVIDENCE: quantity=shipments_by_shipped_date; "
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
            f"{row.get('date')}:{row.get('mart')}"
            for row in (item.get("earlier_same_weekdays") or [])[:4]
        ]
        lines.append(
            f"- {item.get('date')} {dim_text} ({item.get('name')}): "
            f"source={item.get('source')} staging={item.get('staging')} mart={item.get('mart')} "
            f"reconciles={item.get('reconciles')} earlier_mart={baseline}"
        )
    if assessment.get("explanation_evidence_ids"):
        lines.append(
            "cited_expected_change_evidence="
            + ", ".join(assessment.get("explanation_evidence_ids"))
        )
    return "\n".join(lines)
