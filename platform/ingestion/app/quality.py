from psycopg.types.json import Jsonb


def _scalar(cur, sql):
    cur.execute(sql)
    return cur.fetchone()[0]


def collect_quality_metrics(conn, config, masking_totals):
    quality = config.get("quality", {})
    with conn.cursor() as cur:
        raw_shipments = int(_scalar(cur, "SELECT count(*) FROM raw.shipments"))
        raw_scans = int(_scalar(cur, "SELECT count(*) FROM raw.scan_events"))
        staging_shipments = int(_scalar(cur, "SELECT count(*) FROM staging.stg_shipments"))
        staging_scans = int(_scalar(cur, "SELECT count(*) FROM staging.stg_scan_events"))
        orphan_scans = int(
            _scalar(
                cur,
                """
                SELECT count(*)
                FROM staging.stg_scan_events e
                LEFT JOIN staging.stg_shipments s ON s.shipment_id = e.shipment_id
                WHERE s.shipment_id IS NULL
                """,
            )
        )
        null_required = int(
            _scalar(
                cur,
                """
                SELECT count(*)
                FROM staging.stg_shipments
                WHERE carrier IS NULL
                   OR service_level IS NULL
                   OR shipped_at IS NULL
                   OR promised_delivery_at IS NULL
                   OR delivered_at IS NULL
                """,
            )
        )
        delivered_before_shipped = int(
            _scalar(
                cur,
                "SELECT count(*) FROM staging.stg_shipments WHERE delivered_at < shipped_at",
            )
        )
        unmasked_pii = int(
            _scalar(
                cur,
                r"""
                SELECT count(*)
                FROM raw.shipments
                WHERE customer_email NOT LIKE '%***@%'
                   OR customer_phone NOT LIKE '%***%'
                   OR customer_name NOT LIKE '%***%'
                   OR shipping_address NOT LIKE '%REDACTED%'
                   OR raw_payload::text ~ '\+1-555-[0-9]{3}-[0-9]{4}'
                """,
            )
        )
        unmasked_secret = int(
            _scalar(
                cur,
                """
                SELECT count(*) FROM (
                  SELECT raw_payload::text AS payload FROM raw.shipments
                  UNION ALL
                  SELECT raw_payload::text AS payload FROM raw.scan_events
                ) payloads
                WHERE payload ~ '(carrier_api_fake|carrier_fake|whsec_fake)'
                """,
            )
        )
        summary_rows = int(_scalar(cur, "SELECT count(*) FROM marts.daily_delivery_summary"))
        summary_shipments = int(
            _scalar(cur, "SELECT COALESCE(sum(total_shipments), 0) FROM marts.daily_delivery_summary")
        )
        summary_dates = int(
            _scalar(cur, "SELECT count(DISTINCT summary_date) FROM marts.daily_delivery_summary")
        )
        summary_carriers = int(
            _scalar(cur, "SELECT count(DISTINCT carrier) FROM marts.daily_delivery_summary")
        )
        invalid_rates = int(
            _scalar(
                cur,
                """
                SELECT count(*)
                FROM marts.daily_delivery_summary
                WHERE on_time_rate IS NULL
                   OR exception_rate IS NULL
                   OR on_time_rate < 0 OR on_time_rate > 1
                   OR exception_rate < 0 OR exception_rate > 1
                   OR total_shipments <= 0
                """,
            )
        )

    metrics = []

    def add(name, value, threshold, passed, unit, details, critical=True):
        metrics.append(
            {
                "metric_name": name,
                "metric_value": float(value) if not isinstance(value, bool) else (1.0 if value else 0.0),
                "threshold": float(threshold) if threshold is not None else None,
                "passed": bool(passed),
                "unit": unit,
                "critical": bool(critical),
                "details": details,
            }
        )

    min_raw_shipments = int(quality.get("min_raw_shipments", 1000))
    min_raw_scans = int(quality.get("min_raw_scan_events", 3000))
    max_orphans = int(quality.get("max_orphan_scans", 0))
    max_nulls = int(quality.get("max_null_required_fields", 0))
    max_inversions = int(quality.get("max_delivered_before_shipped", 0))
    min_summary_rows = int(quality.get("min_summary_rows", 100))
    min_summary_dates = int(quality.get("min_summary_dates", 21))
    expected_carriers = int(quality.get("expected_carriers", 3))
    min_pii_masked = int(quality.get("expected_pii_fields_masked_min", 1000))
    min_secrets_redacted = int(quality.get("expected_secret_fields_redacted_min", 1000))

    add("raw_shipments_loaded", raw_shipments, min_raw_shipments, raw_shipments >= min_raw_shipments, "rows", {"comparison": ">="})
    add("raw_scan_events_loaded", raw_scans, min_raw_scans, raw_scans >= min_raw_scans, "rows", {"comparison": ">="})
    add(
        "staging_shipment_count_matches_raw",
        staging_shipments == raw_shipments,
        1,
        staging_shipments == raw_shipments,
        "bool",
        {"raw": raw_shipments, "staging": staging_shipments, "comparison": "=="},
    )
    add(
        "staging_scan_count_matches_raw",
        staging_scans == raw_scans,
        1,
        staging_scans == raw_scans,
        "bool",
        {"raw": raw_scans, "staging": staging_scans, "comparison": "=="},
    )
    add("orphan_scan_count", orphan_scans, max_orphans, orphan_scans <= max_orphans, "rows", {"comparison": "<="})
    add("null_required_field_count", null_required, max_nulls, null_required <= max_nulls, "rows", {"comparison": "<="})
    add(
        "delivered_before_shipped_count",
        delivered_before_shipped,
        max_inversions,
        delivered_before_shipped <= max_inversions,
        "rows",
        {"comparison": "<="},
    )
    add("unmasked_pii_field_count", unmasked_pii, 0, unmasked_pii == 0, "rows", {"comparison": "=="})
    add("unmasked_secret_pattern_count", unmasked_secret, 0, unmasked_secret == 0, "rows", {"comparison": "=="})
    add("summary_populated", summary_rows, min_summary_rows, summary_rows >= min_summary_rows, "rows", {"comparison": ">="})
    add(
        "summary_shipment_reconciliation",
        summary_shipments == staging_shipments,
        1,
        summary_shipments == staging_shipments,
        "bool",
        {"staging": staging_shipments, "summary": summary_shipments, "comparison": "=="},
    )
    add("summary_invalid_rate_count", invalid_rates, 0, invalid_rates == 0, "rows", {"comparison": "=="})
    add("summary_distinct_dates", summary_dates, min_summary_dates, summary_dates >= min_summary_dates, "days", {"comparison": ">="})
    add("summary_distinct_carriers", summary_carriers, expected_carriers, summary_carriers >= expected_carriers, "carriers", {"comparison": ">="})
    add(
        "pii_fields_masked",
        masking_totals.get("pii_fields", 0),
        min_pii_masked,
        masking_totals.get("pii_fields", 0) >= min_pii_masked,
        "fields",
        {"comparison": ">="},
        critical=True,
    )
    add(
        "secret_fields_redacted",
        masking_totals.get("secret_fields", 0),
        min_secrets_redacted,
        masking_totals.get("secret_fields", 0) >= min_secrets_redacted,
        "fields",
        {"comparison": ">="},
        critical=True,
    )
    return metrics


def store_quality_metrics(conn, run_id, metrics):
    rows = []
    for metric in metrics:
        details = dict(metric["details"])
        details["unit"] = metric["unit"]
        details["critical"] = metric["critical"]
        rows.append(
            (
                run_id,
                metric["metric_name"],
                metric["metric_value"],
                metric["threshold"],
                metric["passed"],
                Jsonb(details),
            )
        )
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO ops.data_quality_metrics
              (run_id, metric_name, metric_value, threshold, passed, details)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            rows,
        )


def critical_failures(metrics):
    return [metric["metric_name"] for metric in metrics if metric["critical"] and not metric["passed"]]
