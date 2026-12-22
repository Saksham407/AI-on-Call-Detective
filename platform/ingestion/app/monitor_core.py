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
