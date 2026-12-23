# Plugging In a New Data Source

The agent never talks to telemetry systems directly. It only calls read-only connectors
from `connectors/registry.py`, and those connectors return masked `Evidence` objects. A
new data source can enter through any of three paths: a Signal JSON (no code), an offline
incident bundle (no code), or a new connector (code).

## Option 1: Send Signal JSON (no code)

Any producer can normalize its alert into a Signal JSON object and send it to the CLI or
HTTP API. The minimum useful shape is:

```json
{
  "id": "sig:my-source:123",
  "incident_id": "mon-my-incident",
  "connector": "my-source",
  "kind": "metric",
  "name": "orders.freshness_minutes",
  "service": "orders-pipeline",
  "asset": "marts.orders_summary",
  "timestamp": "2026-12-23T11:06:16Z",
  "ingested_at": "2026-12-23T11:06:17Z",
  "value": 95.0,
  "unit": "minutes",
  "labels": {"run_id": "run-123", "status": "failed"},
  "attributes": {
    "message": "orders summary is 95 minutes stale",
    "severity": "warning"
  },
  "raw_ref": {
    "connector": "my-source",
    "locator": "orders_runs?run_id=run-123",
    "fetched_at": "2026-12-23T11:06:17Z"
  },
  "dedupe_key": "run-123:freshness"
}
```

`service/signals.py` fills sensible defaults for missing `id`, `incident_id`, timestamps,
labels, attributes, and `raw_ref`. It extracts `run_id` from `labels.run_id` or a
`run_id=` query parameter in `raw_ref.locator`, maps `warning` to medium severity, and
builds an incident context with `services`, `assets`, `symptom`, `window`, and the signal
under `metadata.signal`/`metadata.signals`. The agent uses that metadata for signal
grouping and queries the registered connectors for the incident window.

Send it with:

```bash
python -m service.cli --signal-file signal.json --diagnosis-out diagnosis.json
curl -X POST http://localhost:8080/signals -H 'Content-Type: application/json' --data @signal.json
```

Wrappers `{"signal": ...}`, `{"signals": [...]}`, `{"alerts": [...]}`, lists, and JSON
Lines are accepted. If your source produces raw records rather than Signals, write a small
adapter that emits Signal JSON; keep secrets and personal data out of the payload.

## Option 2: Offline incident bundle (no code)

Put recorded telemetry in a folder and pass `--bundle-dir`. Supported files are documented
in [BUNDLES.md](BUNDLES.md): `incident.json`, `alerts.jsonl`, `logs.jsonl`, `metrics.jsonl`,
`config/*.yaml`, `history/run_history.jsonl`, `history/git_history.jsonl`,
`history/git_diff.json`, `service_health.jsonl`, `schema.json`, `lineage.yaml`,
`permissions.json`, and `past_incidents/*.md`. This path needs no database or network and
is the fastest way to add a new source for tests:

```bash
python -m agent --bundle-dir examples/bundles/sample-incident --diagnosis-out diagnosis.json
python -m service.cli --signal-file examples/signals/pipeline_api_retry_events.json \
  --bundle-dir examples/bundles/sample-incident --diagnosis-out diagnosis.json
```

## Option 3: Add a connector (code)

Connectors are the only code allowed to touch external telemetry. Implement the interface
in `connectors/base.py`:

1. Create `connectors/my_source.py` subclassing `Connector` with:
   - `name`, `description`, and a strict JSON `argument_schema` (`additionalProperties: False`,
     bounded `limit`, string filters, etc.).
   - `_run(self, arguments)` returning plain JSON-serializable data. `Connector.run()` wraps
     it with `build_evidence`, which masks secrets/PII, wraps the content as untrusted,
     computes the stable content-derived `ev:` id, and flags instruction-like text.
2. Keep it read-only. Use `self.context.dsn` with `execute_readonly_query` for SQL,
   `resolve_safe_path`/`read_text_readonly` for files, and bounded timeouts/limits. Never
   write to the source, never include secrets in returned data or errors.
3. Register the class in `CONNECTOR_CLASSES` in `connectors/registry.py` so the agent sees
   it in its tool descriptors. The agent plans tool calls by name and validates arguments
   against your schema.
4. If the source has an offline fixture format, add a bundle connector in
   `connectors/bundle.py` (`BUNDLE_CONNECTOR_CLASSES`) so tests and demos can replay it.
5. Add tests under `tests/` using a temporary SQLite DB, files, or fake client. Assert:
   schema-valid arguments, UTC timestamps, stable ids/dedupe across replay, masking of
   secret fixtures, bounded row counts/truncation, and partial-failure behavior reported
   as data (for example `{"available": false, "reason": ...}`) rather than a crash.
6. Add any new Python dependency to the relevant `requirements.txt` and list its licence
   in `THIRD_PARTY_LICENSES.md`.

### Wiring the new source into an incident

- For live runs, the connector reads from `ConnectorContext` (`workspace_root`,
  `platform_root`, `runtime_repo`, `artifacts_dir`, `dsn`) configured by environment
  variables in `docker-compose.yml`.
- For a signal from the new source, include `service`/`asset` and, when available,
  `labels.run_id` so the agent's bootstrap and grouping queries target the right records.
- Do not add fault-injection or write capabilities to connectors. Fault controls live only
  in the separate `demo/` panel and are never registered as agent tools.
