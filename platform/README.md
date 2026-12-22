# Logistics Incident Platform (Level 1 Data Plane)

Small but real synthetic logistics pipeline used to exercise incident diagnosis,
masking, monitoring, and repository inspection. All personal data and credentials in
this repository are fake and exist only to test masking and secret handling.

## Components

- `api/`: FastAPI mock carrier tracking API with bearer auth and paginated
  `/v1/shipments` and `/v1/scans`. It serves deterministic synthetic data with fake PII
  and fake secret fields.
- `ingestion/`: ingestion job that checks service health, fetches carrier data, masks
  PII and secrets, loads `raw.*`, runs SQL transforms `raw -> staging -> marts`, records
  data quality metrics, run history, structured logs, and service health.
- `warehouse/sql/`: `00_schema.sql`, `10_staging.sql`, `20_marts.sql`. Final table is
  `marts.daily_delivery_summary`.
- `ingestion/app/monitor.py` + `monitor_core.py`: weekday-aware monitor comparing each
  metric against prior same-weekday observations (median/MAD), emitting Signal JSON to
  stdout, `artifacts/signals.jsonl`, and `ops.monitor_signals`.
- `config/pipeline.yaml`: synthetic seed/date range, fault injection settings
  (disabled by default), quality thresholds, monitor metric thresholds, paths, schedule.
- `config/masking_fixtures.yaml`: intentionally fake personal data and fake secrets
  for masking tests (never real values).
- `docs/lineage.yaml`: dataset and field lineage.
- `docs/incidents/`: three past incident notes.
- `docs/health.md`: service health contract and queries.
- `artifacts/`: runtime status, raw fake logs, and signal files mounted from the
  pipeline container.
- `scripts/init_platform_repo.py`: creates/checkpoints the separate runtime Git repo at
  project-root `runtime/platform-repo` (root repo ignores `runtime/`).

## Quickstart

```powershell
docker compose up -d --build --wait
docker compose --profile test run --rm test
```

The pipeline service runs ingestion and monitor once, writes
`artifacts/pipeline_status.json`, then stays up so its healthcheck remains healthy.
Postgres is exposed on host port `55432` and carrier API on `8000` by default.

Check runtime status without the test image:

```powershell
docker compose ps
Get-Content artifacts\pipeline_status.json
docker compose logs pipeline
```

Stop the stack:

```powershell
docker compose down
```

Remove volumes too:

```powershell
docker compose down -v
```

## What the pipeline does

1. Synthetic dataset is generated deterministically from seed `20261217`, 28 days
   ending `2026-12-20`, with weekday volume factors. The clean baseline has no injected
   faults; `fault_injection.enabled` is `false` by default.
2. Ingestion fetches paginated shipments and scans from the carrier API using
   `CARRIER_API_TOKEN`.
3. Fake PII (names, emails, phones, addresses) and fake secrets (carrier tokens,
   webhook secrets, tokens embedded in scan notes) are masked before rows are written
   to the database or structured logs. Data quality metrics count masked fields and
   verify no unmasked patterns remain in `raw.*`.
4. Intentional raw fixtures remain unmasked for later masking tests: a raw capture of
   fake carrier records/logs is written under `artifacts/raw/` and fake personal data
   and fake secrets are kept in `config/masking_fixtures.yaml` (clearly marked fake).
5. SQL rebuilds staging and `marts.daily_delivery_summary`.
6. Monitor compares the last 7 summary dates against same-weekday baselines and emits
   Signal JSON only when a metric leaves its baseline. A clean baseline emits 0 signals.
7. Run history, DQ metrics, logs, health rows, and signal rows are stored in the `ops`
   schema.

### Fault injection

Anomalies are introduced only by explicit fault injection, never by the clean baseline.
Enable it with `FAULT_INJECTION_ENABLED=true` for the carrier API and pipeline (for
example in `.env`), recreate containers (`docker compose down` then
`docker compose up -d --build --wait`). The configured fault disrupts
`ORBIT_FREIGHT` on `2026-12-18` across its service levels and produces anomaly Signals.
Return to `FAULT_INJECTION_ENABLED=false` and recreate/reset to restore the healthy
baseline with 0 signals.

## Tables

- `raw.shipments`, `raw.scan_events`
- `staging.stg_shipments`, `staging.stg_scan_events`
- `marts.daily_delivery_summary`
- `ops.pipeline_runs`, `ops.data_quality_metrics`, `ops.pipeline_logs`,
  `ops.service_health`, `ops.monitor_signals`

## Configuration and environment

`config/pipeline.yaml` holds non-secret settings. Secrets come from environment
variables only (`CARRIER_API_TOKEN`, `POSTGRES_PASSWORD`, `DATABASE_URL`,
`WEBHOOK_SIGNING_SECRET`). `.env.example` lists fake defaults and `.env` is gitignored.

## Acceptance

`tests/test_summary.py` verifies:

- `marts.daily_delivery_summary` is populated with 28 dates and 3 carriers in a healthy
  baseline state.
- Ingestion run history succeeded and all critical data quality metrics passed.
- The clean baseline emits 0 monitor signals and an empty `artifacts/signals.jsonl`;
  enabling fault injection in-memory produces weekday-aware signals only for the fault
  date and carrier.
- Database tables and structured logs contain no unmasked fake PII or secrets, while
  intentional raw fake logs under `artifacts/raw/` and `config/masking_fixtures.yaml`
  keep fake values for masking tests. The carrier API still requires auth and serves
  fake PII by design.
- Service health rows for Postgres, carrier API, ingestion, transforms, and monitor are
  healthy.

## Notes

- Run `python scripts/init_platform_repo.py` to materialize or checkpoint the separate
  runtime Git repository at project-root `runtime/platform-repo` with neutral commit
  messages. Runtime artifacts, `.env`, and caches are ignored. The platform source under
  `platform/` is tracked by the root repository.
- The monitor also runs as a standalone module: `python -m app.monitor` inside the
  ingestion image after an ingestion run.
