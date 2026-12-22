TRUNCATE TABLE marts.daily_delivery_summary;

WITH shipment_exceptions AS (
    SELECT
        shipment_id,
        COUNT(*) FILTER (WHERE is_exception) AS exception_events
    FROM staging.stg_scan_events
    GROUP BY shipment_id
),
base AS (
    SELECT
        (s.shipped_at AT TIME ZONE 'UTC')::date AS summary_date,
        s.carrier,
        s.service_level,
        s.shipment_id,
        s.is_delivered,
        s.is_on_time,
        s.is_delayed,
        s.actual_delivery_hours,
        COALESCE(e.exception_events, 0) > 0 AS has_exception
    FROM staging.stg_shipments s
    LEFT JOIN shipment_exceptions e ON e.shipment_id = s.shipment_id
)
INSERT INTO marts.daily_delivery_summary (
    summary_date,
    carrier,
    service_level,
    total_shipments,
    delivered_count,
    on_time_count,
    delayed_count,
    exception_count,
    exception_rate,
    on_time_rate,
    avg_delivery_hours,
    p90_delivery_hours
)
SELECT
    summary_date,
    carrier,
    service_level,
    COUNT(*) AS total_shipments,
    COUNT(*) FILTER (WHERE is_delivered) AS delivered_count,
    COUNT(*) FILTER (WHERE is_on_time) AS on_time_count,
    COUNT(*) FILTER (WHERE is_delayed) AS delayed_count,
    COUNT(*) FILTER (WHERE has_exception) AS exception_count,
    ROUND(
        COUNT(*) FILTER (WHERE has_exception)::numeric / NULLIF(COUNT(*), 0),
        4
    ) AS exception_rate,
    ROUND(
        COUNT(*) FILTER (WHERE is_on_time)::numeric
            / NULLIF(COUNT(*) FILTER (WHERE is_delivered), 0),
        4
    ) AS on_time_rate,
    ROUND(AVG(actual_delivery_hours)::numeric, 2) AS avg_delivery_hours,
    ROUND(
        (percentile_cont(0.9) WITHIN GROUP (ORDER BY actual_delivery_hours))::numeric,
        2
    ) AS p90_delivery_hours
FROM base
GROUP BY summary_date, carrier, service_level
ORDER BY summary_date, carrier, service_level;
