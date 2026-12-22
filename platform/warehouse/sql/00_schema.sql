CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS marts;
CREATE SCHEMA IF NOT EXISTS ops;

CREATE TABLE IF NOT EXISTS raw.shipments (
    shipment_id text PRIMARY KEY,
    order_id text,
    tracking_number text,
    carrier text,
    service_level text,
    shipment_status text,
    customer_name text,
    customer_email text,
    customer_phone text,
    shipping_address text,
    origin_hub text,
    destination_hub text,
    promised_delivery_at timestamptz,
    shipped_at timestamptz,
    delivered_at timestamptz,
    declared_value_usd numeric(12, 2),
    carrier_account_token_masked text,
    carrier_webhook_secret_masked text,
    raw_payload jsonb NOT NULL,
    source_updated_at timestamptz,
    ingested_at timestamptz NOT NULL DEFAULT now(),
    run_id text
);

CREATE TABLE IF NOT EXISTS raw.scan_events (
    event_id text PRIMARY KEY,
    shipment_id text,
    carrier text,
    event_type text,
    event_time timestamptz,
    hub_id text,
    location text,
    notes text,
    raw_payload jsonb NOT NULL,
    ingested_at timestamptz NOT NULL DEFAULT now(),
    run_id text
);

CREATE INDEX IF NOT EXISTS idx_raw_scan_events_shipment ON raw.scan_events (shipment_id);
CREATE INDEX IF NOT EXISTS idx_raw_scan_events_time ON raw.scan_events (event_time);

CREATE TABLE IF NOT EXISTS staging.stg_shipments (
    shipment_id text PRIMARY KEY,
    order_id text,
    tracking_number text,
    carrier text,
    service_level text,
    shipment_status text,
    customer_name_masked text,
    customer_email_masked text,
    customer_phone_masked text,
    shipping_address_masked text,
    origin_hub text,
    destination_hub text,
    promised_delivery_at timestamptz,
    shipped_at timestamptz,
    delivered_at timestamptz,
    declared_value_usd numeric(12, 2),
    promised_hours numeric(10, 2),
    actual_delivery_hours numeric(10, 2),
    is_delivered boolean,
    is_on_time boolean,
    is_delayed boolean
);

CREATE TABLE IF NOT EXISTS staging.stg_scan_events (
    event_id text PRIMARY KEY,
    shipment_id text,
    carrier text,
    event_type text,
    event_time timestamptz,
    hub_id text,
    location text,
    notes text,
    event_date date,
    is_exception boolean
);

CREATE INDEX IF NOT EXISTS idx_stg_scan_events_shipment ON staging.stg_scan_events (shipment_id);

CREATE TABLE IF NOT EXISTS marts.daily_delivery_summary (
    summary_date date NOT NULL,
    carrier text NOT NULL,
    service_level text NOT NULL,
    total_shipments integer NOT NULL,
    delivered_count integer NOT NULL,
    on_time_count integer NOT NULL,
    delayed_count integer NOT NULL,
    exception_count integer NOT NULL,
    exception_rate numeric(7, 4),
    on_time_rate numeric(7, 4),
    avg_delivery_hours numeric(10, 2),
    p90_delivery_hours numeric(10, 2),
    PRIMARY KEY (summary_date, carrier, service_level)
);

CREATE TABLE IF NOT EXISTS ops.pipeline_runs (
    run_id text PRIMARY KEY,
    pipeline_name text NOT NULL,
    status text NOT NULL,
    started_at timestamptz NOT NULL,
    finished_at timestamptz,
    duration_ms numeric(12, 2),
    config_version text,
    seed bigint,
    rows_loaded_shipments integer,
    rows_loaded_scans integer,
    summary_rows integer,
    signals_emitted integer,
    error_message text,
    details jsonb
);

CREATE TABLE IF NOT EXISTS ops.data_quality_metrics (
    id bigserial PRIMARY KEY,
    run_id text NOT NULL,
    metric_name text NOT NULL,
    metric_value numeric,
    threshold numeric,
    passed boolean NOT NULL,
    details jsonb,
    recorded_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_dq_run_id ON ops.data_quality_metrics (run_id);

CREATE TABLE IF NOT EXISTS ops.service_health (
    id bigserial PRIMARY KEY,
    run_id text,
    checked_at timestamptz NOT NULL DEFAULT now(),
    service text NOT NULL,
    status text NOT NULL,
    latency_ms numeric(10, 2),
    details jsonb
);

CREATE TABLE IF NOT EXISTS ops.pipeline_logs (
    id bigserial PRIMARY KEY,
    run_id text NOT NULL,
    ts timestamptz NOT NULL,
    level text NOT NULL,
    service text NOT NULL,
    event text NOT NULL,
    message text,
    context jsonb
);

CREATE INDEX IF NOT EXISTS idx_pipeline_logs_run_id ON ops.pipeline_logs (run_id);

CREATE TABLE IF NOT EXISTS ops.monitor_signals (
    id bigserial PRIMARY KEY,
    signal_id text NOT NULL UNIQUE,
    run_id text,
    emitted_at timestamptz NOT NULL,
    metric_name text NOT NULL,
    service text NOT NULL,
    summary_date date,
    carrier text,
    service_level text,
    value numeric,
    baseline_median numeric,
    z_score numeric,
    threshold numeric,
    severity text,
    signal jsonb NOT NULL
);
