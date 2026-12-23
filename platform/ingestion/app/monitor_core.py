from datetime import date, datetime, timezone
import hashlib
import json
import statistics


def _parse_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _parse_timestamp(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        result = value
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            result = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _median(values):
    return statistics.median(values)


def _mad(values, center):
    return statistics.median([abs(value - center) for value in values])


def _slug(value):
    return "".join(ch if ch.isalnum() else "_" for ch in str(value).lower()).strip("_")


def _signal_id(metric_name, carrier, service_level, summary_date):
    key = f"{metric_name}|{carrier}|{service_level}|{summary_date.isoformat()}"
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    return f"sig:monitor:{digest}"


def _direction_hit(direction, z_score, delta, z_threshold, min_abs_delta):
    if direction == "lower_is_bad":
        return z_score <= -z_threshold and delta <= -min_abs_delta
    if direction == "higher_is_bad":
        return z_score >= z_threshold and delta >= min_abs_delta
    return abs(z_score) >= z_threshold and abs(delta) >= min_abs_delta


def _severity(z_score, z_threshold, delta, min_abs_delta):
    if abs(z_score) >= z_threshold * 2.0 or (
        abs(z_score) >= z_threshold * 1.5 and abs(delta) >= min_abs_delta * 2.0
    ):
        return "critical"
    return "warning"


def compute_signals(config, summary_rows, emitted_at=None):
    monitor_cfg = config.get("monitor", {})
    evaluation_days = int(monitor_cfg.get("evaluation_days", 7))
    baseline_weeks = int(monitor_cfg.get("baseline_weeks", 3))
    min_baseline_samples = int(monitor_cfg.get("min_baseline_samples", 3))
    weekday_aware = bool(monitor_cfg.get("weekday_aware", True))
    metric_cfgs = monitor_cfg.get("metrics", {})
    emitted_at = emitted_at or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    rows = []
    for row in summary_rows:
        normalized = dict(row)
        normalized["summary_date"] = _parse_date(normalized["summary_date"])
        rows.append(normalized)
    rows.sort(key=lambda item: (item["summary_date"], item["carrier"], item["service_level"]))

    all_dates = sorted({row["summary_date"] for row in rows})
    evaluation_dates = set(all_dates[-evaluation_days:]) if evaluation_days > 0 else set(all_dates)

    groups = {}
    for row in rows:
        groups.setdefault((row["carrier"], row["service_level"]), []).append(row)

    signals = []
    evaluated_points = 0
    skipped_low_baseline = 0
    skipped_small_volume = 0

    for (carrier, service_level), group_rows in sorted(groups.items()):
        group_rows.sort(key=lambda item: item["summary_date"])
        for metric_key, metric_cfg in metric_cfgs.items():
            column = metric_cfg.get("column", metric_key)
            direction = metric_cfg.get("direction", "both")
            signal_name = metric_cfg.get("signal_name", f"delivery.{metric_key}")
            unit = metric_cfg.get("unit", "")
            z_threshold = float(metric_cfg.get("z_threshold", 3.0))
            min_abs_delta = float(metric_cfg.get("min_abs_delta", 0.0))
            floor_abs = float(metric_cfg.get("floor_abs", 0.0))
            floor_relative = float(metric_cfg.get("floor_relative", 0.0))
            min_target_volume = float(metric_cfg.get("min_target_volume", 0))
            for target in group_rows:
                target_date = target["summary_date"]
                if target_date not in evaluation_dates:
                    continue
                if target.get(column) is None:
                    continue
                if min_target_volume and float(target.get("total_shipments", 0)) < min_target_volume:
                    skipped_small_volume += 1
                    continue
                evaluated_points += 1
                prior_rows = [
                    row
                    for row in group_rows
                    if row["summary_date"] < target_date
                    and row.get(column) is not None
                    and (not weekday_aware or row["summary_date"].weekday() == target_date.weekday())
                ]
                prior_rows = prior_rows[-baseline_weeks:] if baseline_weeks > 0 else []
                if len(prior_rows) < min_baseline_samples:
                    skipped_low_baseline += 1
                    continue
                baseline_values = [float(row[column]) for row in prior_rows]
                value = float(target[column])
                median = _median(baseline_values)
                mad = _mad(baseline_values, median)
                scale = max(1.4826 * mad, floor_abs, floor_relative * abs(median), 1e-9)
                delta = value - median
                z_score = delta / scale
                if not _direction_hit(direction, z_score, delta, z_threshold, min_abs_delta):
                    continue
                severity = _severity(z_score, z_threshold, delta, min_abs_delta)
                weekday_name = target_date.strftime("%A")
                signal_id = _signal_id(signal_name, carrier, service_level, target_date)
                incident_id = (
                    f"mon-{target_date.isoformat()}-{_slug(carrier)}-{_slug(service_level)}-{_slug(metric_key)}"
                )
                baseline = {
                    "method": "same_weekday_median_mad" if weekday_aware else "all_days_median_mad",
                    "weekday": weekday_name,
                    "baseline_weeks": baseline_weeks,
                    "samples": len(baseline_values),
                    "values": baseline_values,
                    "median": round(median, 4),
                    "mad": round(mad, 4),
                    "scale": round(scale, 4),
                }
                deviation = {
                    "absolute_delta": round(delta, 4),
                    "z_score": round(z_score, 4),
                    "direction": direction,
                    "threshold_z": z_threshold,
                    "threshold_abs": min_abs_delta,
                }
                message = (
                    f"{signal_name} for {carrier}/{service_level} on {target_date.isoformat()} "
                    f"({weekday_name}) was {round(value, 4)}, compared with same-weekday baseline "
                    f"median {round(median, 4)} (delta {round(delta, 4)}, z {round(z_score, 2)})."
                )
                signal = {
                    "schema_version": "1.0",
                    "id": signal_id,
                    "incident_id": incident_id,
                    "connector": "monitor",
                    "kind": "metric",
                    "name": signal_name,
                    "service": "logistics-pipeline",
                    "asset": "marts.daily_delivery_summary",
                    "timestamp": f"{target_date.isoformat()}T00:00:00Z",
                    "ingested_at": emitted_at,
                    "value": round(value, 4),
                    "unit": unit,
                    "labels": {
                        "carrier": carrier,
                        "service_level": service_level,
                        "summary_date": target_date.isoformat(),
                        "metric": metric_key,
                        "weekday": weekday_name,
                    },
                    "attributes": {
                        "baseline": baseline,
                        "deviation": deviation,
                        "severity": severity,
                        "message": message,
                    },
                    "raw_ref": {
                        "connector": "postgres",
                        "locator": (
                            "marts.daily_delivery_summary?"
                            f"summary_date={target_date.isoformat()}&carrier={carrier}"
                            f"&service_level={service_level}"
                        ),
                        "fetched_at": emitted_at,
                    },
                }
                signals.append(signal)

    signals.sort(
        key=lambda item: (
            item["labels"]["summary_date"],
            item["labels"]["carrier"],
            item["labels"]["service_level"],
            item["labels"]["metric"],
        )
    )
    return {
        "signals": signals,
        "evaluated_points": evaluated_points,
        "skipped_low_baseline": skipped_low_baseline,
        "skipped_small_volume": skipped_small_volume,
        "evaluation_dates": sorted(date.isoformat() for date in evaluation_dates),
        "signals_emitted": len(signals),
    }


def _operational_signal_id(metric_key, run_id):
    digest = hashlib.sha1(f"{metric_key}|{run_id}".encode("utf-8")).hexdigest()[:16]
    return f"sig:monitor:{digest}"


def _operational_signal(
    *,
    metric_key,
    signal_name,
    value,
    baseline_median,
    scale,
    threshold_abs,
    unit,
    severity,
    asset,
    locator,
    run_id,
    timestamp,
    emitted_at,
    message,
    labels_extra=None,
    baseline_extra=None,
    attributes_extra=None,
):
    delta = float(value) - float(baseline_median)
    safe_scale = max(float(scale), 1e-9)
    z_score = delta / safe_scale
    labels = {
        "metric": metric_key,
        "run_id": run_id,
    }
    if labels_extra:
        labels.update(labels_extra)
    baseline = {
        "method": "operational_threshold",
        "median": round(float(baseline_median), 4),
        "mad": 0.0,
        "scale": round(safe_scale, 4),
        "samples": 1,
        "baseline_weeks": 0,
        "values": [round(float(baseline_median), 4)],
    }
    if baseline_extra:
        baseline.update(baseline_extra)
    deviation = {
        "absolute_delta": round(delta, 4),
        "z_score": round(z_score, 4),
        "direction": "higher_is_bad",
        "threshold_z": 0.0,
        "threshold_abs": round(float(threshold_abs), 4),
    }
    attributes = {
        "baseline": baseline,
        "deviation": deviation,
        "severity": severity,
        "message": message,
    }
    if attributes_extra:
        attributes.update(attributes_extra)
    return {
        "schema_version": "1.0",
        "id": _operational_signal_id(metric_key, run_id),
        "incident_id": f"mon-{_slug(run_id)}-{_slug(metric_key)}",
        "connector": "monitor",
        "kind": "metric",
        "name": signal_name,
        "service": "logistics-pipeline",
        "asset": asset,
        "timestamp": timestamp,
        "ingested_at": emitted_at,
        "value": round(float(value), 4),
        "unit": unit,
        "labels": labels,
        "attributes": attributes,
        "raw_ref": {
            "connector": "postgres",
            "locator": locator,
            "fetched_at": emitted_at,
        },
    }


def compute_operational_signals(config, context, emitted_at=None):
    ops_cfg = config.get("monitor", {}).get("operational", {})
    emitted_at = emitted_at or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    latest = context.get("latest_ingestion_run") or {}
    run_id = latest.get("run_id")
    if not run_id:
        return {"signals": [], "signals_emitted": 0}
    signals = []
    timestamp = latest.get("finished_at") or latest.get("started_at") or emitted_at
    status = latest.get("status") or "unknown"

    job_cfg = ops_cfg.get("job_failure", {})
    if job_cfg.get("enabled", True) and status not in {"succeeded", "running"}:
        signals.append(
            _operational_signal(
                metric_key="job_failure",
                signal_name=job_cfg.get("signal_name", "pipeline.job_failure"),
                value=1.0,
                baseline_median=0.0,
                scale=1.0,
                threshold_abs=0.0,
                unit="count",
                severity=job_cfg.get("severity", "critical"),
                asset="ops.pipeline_runs",
                locator=f"ops.pipeline_runs?run_id={run_id}",
                run_id=run_id,
                timestamp=timestamp,
                emitted_at=emitted_at,
                message=f"ingestion job {run_id} finished with status {status}.",
                labels_extra={"status": status},
                baseline_extra={"expected_status": "succeeded", "observed_status": status},
            )
        )

    dq_cfg = ops_cfg.get("data_quality", {})
    failed_metrics = context.get("failed_quality_metrics") or []
    if dq_cfg.get("enabled", True) and len(failed_metrics) >= int(
        dq_cfg.get("min_failed_metrics", 1)
    ):
        names = [item["metric_name"] for item in failed_metrics]
        count = float(len(failed_metrics))
        signals.append(
            _operational_signal(
                metric_key="data_quality_failures",
                signal_name=dq_cfg.get("signal_name", "pipeline.data_quality_failures"),
                value=count,
                baseline_median=0.0,
                scale=1.0,
                threshold_abs=0.0,
                unit="metrics",
                severity=dq_cfg.get("severity", "critical"),
                asset="ops.data_quality_metrics",
                locator=f"ops.data_quality_metrics?run_id={run_id}&passed=false",
                run_id=run_id,
                timestamp=timestamp,
                emitted_at=emitted_at,
                message=f"{len(names)} data quality metrics failed for run {run_id}: {', '.join(names)}.",
                labels_extra={"status": status},
                attributes_extra={"failed_metrics": names},
            )
        )

    retries_cfg = ops_cfg.get("retries", {})
    retry_events = int(context.get("retry_events") or 0)
    if retries_cfg.get("enabled", True) and retry_events >= int(
        retries_cfg.get("min_events", 1)
    ):
        signals.append(
            _operational_signal(
                metric_key="retry_events",
                signal_name=retries_cfg.get("signal_name", "pipeline.api_retry_events"),
                value=float(retry_events),
                baseline_median=0.0,
                scale=1.0,
                threshold_abs=float(retries_cfg.get("min_events", 1)),
                unit="events",
                severity=retries_cfg.get("severity", "warning"),
                asset="ops.pipeline_logs",
                locator=f"ops.pipeline_logs?run_id={run_id}&event=carrier_api_retry",
                run_id=run_id,
                timestamp=timestamp,
                emitted_at=emitted_at,
                message=f"ingestion run {run_id} recorded {retry_events} carrier API retry events.",
                labels_extra={"status": status},
            )
        )

    freshness_cfg = ops_cfg.get("freshness", {})
    latest_output = (
        context.get("latest_output_at")
        or context.get("latest_successful_run_at")
        or context.get("latest_successful_data_at")
    )
    if freshness_cfg.get("enabled", True) and latest_output:
        output_time = _parse_timestamp(latest_output)
        now_time = _parse_timestamp(context.get("now")) or _parse_timestamp(emitted_at)
        max_age_minutes = float(freshness_cfg.get("max_age_minutes", 60))
        if output_time is not None and now_time is not None:
            age_minutes = (now_time - output_time).total_seconds() / 60.0
            if age_minutes > max_age_minutes:
                signals.append(
                    _operational_signal(
                        metric_key="data_freshness",
                        signal_name=freshness_cfg.get(
                            "signal_name", "pipeline.data_freshness_stale"
                        ),
                        value=round(age_minutes, 2),
                        baseline_median=0.0,
                        scale=1.0,
                        threshold_abs=max_age_minutes,
                        unit="minutes",
                        severity=freshness_cfg.get("severity", "warning"),
                        asset=freshness_cfg.get(
                            "asset", "marts.daily_delivery_summary"
                        ),
                        locator=f"ops.pipeline_runs?latest_successful_at={latest_output}",
                        run_id=run_id,
                        timestamp=latest_output,
                        emitted_at=emitted_at,
                        message=(
                            f"latest successful output at {latest_output} is "
                            f"{round(age_minutes, 2)} minutes old, exceeding the "
                            f"{max_age_minutes}-minute freshness threshold."
                        ),
                        labels_extra={"latest_output_at": str(latest_output)},
                        baseline_extra={"max_age_minutes": max_age_minutes},
                    )
                )

    stalled_cfg = ops_cfg.get("stalled_run", {})
    if stalled_cfg.get("enabled", True) and status == "running":
        started = (
            latest.get("last_progress_at")
            or latest.get("started_at")
            or latest.get("started")
        )
        started_time = _parse_timestamp(started)
        now_time = _parse_timestamp(context.get("now")) or _parse_timestamp(emitted_at)
        max_running_minutes = float(stalled_cfg.get("max_running_minutes", 30))
        if started_time is not None and now_time is not None:
            elapsed_minutes = (now_time - started_time).total_seconds() / 60.0
            if elapsed_minutes > max_running_minutes:
                signals.append(
                    _operational_signal(
                        metric_key="stalled_run",
                        signal_name=stalled_cfg.get(
                            "signal_name", "pipeline.stalled_run"
                        ),
                        value=round(elapsed_minutes, 2),
                        baseline_median=0.0,
                        scale=1.0,
                        threshold_abs=max_running_minutes,
                        unit="minutes",
                        severity=stalled_cfg.get("severity", "warning"),
                        asset="ops.pipeline_runs",
                        locator=f"ops.pipeline_runs?run_id={run_id}&status=running",
                        run_id=run_id,
                        timestamp=started,
                        emitted_at=emitted_at,
                        message=(
                            f"ingestion run {run_id} has been running for "
                            f"{round(elapsed_minutes, 2)} minutes without completing, "
                            f"exceeding the {max_running_minutes}-minute stalled-run threshold."
                        ),
                        labels_extra={"status": status},
                        baseline_extra={"max_running_minutes": max_running_minutes},
                    )
                )

    latency_cfg = ops_cfg.get("latency", {})
    duration = latest.get("duration_ms")
    prior_durations = [
        float(value)
        for value in (context.get("prior_success_durations_ms") or [])
        if value is not None
    ]
    if (
        latency_cfg.get("enabled", True)
        and duration is not None
        and len(prior_durations) >= int(latency_cfg.get("min_baseline_samples", 1))
    ):
        duration = float(duration)
        baseline_median = _median(prior_durations)
        factor = float(latency_cfg.get("baseline_factor", 1.6))
        min_delta = float(latency_cfg.get("min_delta_ms", 1000.0))
        threshold_value = baseline_median * factor
        delta = duration - baseline_median
        if duration >= threshold_value and delta >= min_delta:
            scale = max(abs(baseline_median) * 0.05, 1.0)
            signals.append(
                _operational_signal(
                    metric_key="ingestion_duration_ms",
                    signal_name=latency_cfg.get(
                        "signal_name", "pipeline.ingestion_duration_ms"
                    ),
                    value=duration,
                    baseline_median=baseline_median,
                    scale=scale,
                    threshold_abs=threshold_value,
                    unit="ms",
                    severity=latency_cfg.get("severity", "warning"),
                    asset="ops.pipeline_runs",
                    locator=f"ops.pipeline_runs?run_id={run_id}",
                    run_id=run_id,
                    timestamp=timestamp,
                    emitted_at=emitted_at,
                    message=(
                        f"ingestion run {run_id} took {round(duration, 2)} ms versus prior "
                        f"successful median {round(baseline_median, 2)} ms."
                    ),
                    labels_extra={"status": status},
                    baseline_extra={
                        "samples": len(prior_durations),
                        "values": [round(item, 2) for item in prior_durations],
                        "baseline_factor": factor,
                    },
                )
            )
    return {"signals": signals, "signals_emitted": len(signals)}
