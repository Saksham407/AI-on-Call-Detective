# Service Health Status

All services expose or record explicit health status. Runtime status is stored in the
warehouse and in `artifacts/pipeline_status.json`.

## Health contracts

| Service | Check | Healthy when |
|---|---|---|
| `postgres` | Compose healthcheck `pg_isready`; ingestion `SELECT 1` | Accepts connections for configured user and database |
| `carrier-api` | `GET /health`; Compose healthcheck | Returns `status: ok`, token configured, dataset loaded |
| `pipeline` | Compose healthcheck `python -m app.healthcheck` | `artifacts/pipeline_status.json` has `status: succeeded` and `marts.daily_delivery_summary` has rows |
| `ingestion` | Recorded in `ops.service_health` | Raw load, transforms, and data quality metrics complete with no critical failure |
| `transforms` | Recorded in `ops.service_health` | Staging and mart SQL files execute within timeout |
| `monitor` | Recorded in `ops.service_health` | Baseline evaluation completes and writes signals/artifacts |

## Runtime queries

Latest health per service:

```sql
SELECT DISTINCT ON (service) service, status, checked_at, latency_ms, details
FROM ops.service_health
ORDER BY service, checked_at DESC, id DESC;
```

Latest pipeline run:

```sql
SELECT run_id, pipeline_name, status, started_at, finished_at, duration_ms, error_message
FROM ops.pipeline_runs
ORDER BY started_at DESC
LIMIT 10;
```

Quality summary for the latest ingestion run:

```sql
SELECT metric_name, metric_value, threshold, passed, details
FROM ops.data_quality_metrics
WHERE run_id = (
  SELECT run_id FROM ops.pipeline_runs
  WHERE pipeline_name = 'ingestion'
  ORDER BY started_at DESC LIMIT 1
)
ORDER BY metric_name;
```

## Artifacts

- `artifacts/pipeline_status.json`: machine-readable current pipeline status.
- `artifacts/signals.jsonl`: latest emitted Signal JSON documents.
- `docker compose ps`: container healthcheck state for Postgres, carrier API, and pipeline.
