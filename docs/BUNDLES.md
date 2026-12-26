# Incident Bundles

An incident bundle is a folder of offline telemetry that the agent investigates through
the same connector interface used for live sources. No database or network access is
needed: pass `--bundle-dir <folder>` to the CLI.

## Folder format

All parts are optional. Missing parts are reported as unavailable evidence instead of
failing the run.

| Path | Contents | Connector name |
|---|---|---|
| `incident.json` | Optional incident context: `incident_id`, `services`, `assets`, `symptom`, `window` | used to build context if present |
| `alerts.jsonl` or `alerts.json` | Alert records with timestamp, service, severity, message | `alerts` |
| `logs.jsonl`, `logs.json`, or `logs/*.jsonl`, `logs/*.log` | Structured log records | `logs` |
| `metrics.jsonl`, `metrics.json`, or `metrics/*.jsonl` | Metric observations with timestamp, name, value, labels | `metrics` |
| `config/*.yaml`, `config/*.yml`, `config/*.json`, or `config.yaml` | Configuration files | `config` |
| `history/run_history.jsonl`, `history/runs.json`, `history.json` | Run history records | `run_history` |
| `history/git_history.jsonl`, `history/commits.json` | Change history records | `git_history` |
| `history/git_diff.json`, `history/diffs.jsonl` | Diffs keyed by commit | `git_diff` |
| `past_incidents/*.md`, `past_incidents/*.json` | Past incident notes, treated as hints only | `past_incidents` |
| `service_health.jsonl`, `service_health.json` | Service health records | `service_health` |
| `schema.json`, `schema.yaml` | Schema definitions | `schema` |
| `lineage.yaml`, `lineage.json` | Dataset lineage | `lineage` |
| `permissions.json`, `permissions.jsonl` | Role privilege records | `permissions` |

JSON Lines files contain one JSON object per line. JSON files may be a list, an object
with a `records`/`items`/`rows` list, or a single record. Timestamps should be RFC 3339
UTC strings. Records are masked and wrapped as untrusted evidence exactly like live
connector output.

If `incident.json` is absent, the context is inferred from alert/log/metric services,
assets, first symptom text, and timestamp bounds. If no timestamps exist, the incident
window is left unset.

## Example

Bundles passed to the CLI or API must live under the repository's dedicated
`bundles/` directory. Paths that resolve to `faults/`, `eval/`, `traces/`, `tests/`
or `.env` are always rejected.

`bundles/sample-incident/` contains a small generic bundle covering alerts,
logs, metrics, configuration, run history, change history, and a past-incident hint.
`bundles/grid-incident/` is a second, unrelated smart-grid platform bundle with its own
`platform_profile.yaml` (different tables, dimensions, pipeline name, and signal
priorities) and a schema-contract failure; it is used by
`tests/test_platform_portability.py`. A bundle-local `platform_profile.yaml` is loaded
automatically, overriding the default `config/platform_profile.yaml`.

```bash
python -m agent --bundle-dir bundles/sample-incident --diagnosis-out diagnosis.json
python -m agent --bundle-dir bundles/grid-incident --diagnosis-out diagnosis.json
```

## Live database requirement

Live runs (without `--bundle-dir`) require `AGENT_READONLY_DATABASE_URL`. The agent loads
it from the environment or `.env` itself. `.env.example` contains a placeholder. If the
database is unreachable, a live run stops before investigation with a clear error.
Offline bundle runs need no database URL.
