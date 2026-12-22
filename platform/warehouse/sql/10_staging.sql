TRUNCATE TABLE staging.stg_scan_events;
TRUNCATE TABLE staging.stg_shipments;

INSERT INTO staging.stg_shipments (
    shipment_id,
    order_id,
    tracking_number,
    carrier,
    service_level,
    shipment_status,
    customer_name_masked,
    customer_email_masked,
    customer_phone_masked,
    shipping_address_masked,
    origin_hub,
    destination_hub,
    promised_delivery_at,
    shipped_at,
    delivered_at,
    declared_value_usd,
    promised_hours,
    actual_delivery_hours,
    is_delivered,
    is_on_time,
    is_delayed
)
SELECT
    shipment_id,
    order_id,
    tracking_number,
    carrier,
    service_level,
    shipment_status,
    customer_name,
    customer_email,
    customer_phone,
    shipping_address,
    origin_hub,
    destination_hub,
    promised_delivery_at,
    shipped_at,
    delivered_at,
    declared_value_usd,
    ROUND(EXTRACT(EPOCH FROM (promised_delivery_at - shipped_at)) / 3600.0, 2) AS promised_hours,
    ROUND(EXTRACT(EPOCH FROM (delivered_at - shipped_at)) / 3600.0, 2) AS actual_delivery_hours,
    delivered_at IS NOT NULL AS is_delivered,
    delivered_at IS NOT NULL AND delivered_at <= promised_delivery_at AS is_on_time,
    delivered_at IS NOT NULL AND delivered_at > promised_delivery_at AS is_delayed
FROM raw.shipments;

INSERT INTO staging.stg_scan_events (
    event_id,
    shipment_id,
    carrier,
    event_type,
    event_time,
    hub_id,
    location,
    notes,
    event_date,
    is_exception
)
SELECT DISTINCT ON (event_id)
    event_id,
    shipment_id,
    carrier,
    event_type,
    event_time,
    hub_id,
    location,
    notes,
    (event_time AT TIME ZONE 'UTC')::date AS event_date,
    event_type IN ('EXCEPTION', 'DELAY', 'DAMAGE') AS is_exception
FROM raw.scan_events
ORDER BY event_id, event_time DESC;
