# Approval package: Revoked database permission: ingestion permission denied on raw.shipments

**Status: Level 1: diagnosis only, pending human review.**
**Remediation: not implemented.** This package performs no remediation and is for human review only.

## One-screen summary

- Incident type: `revoked_db_permission`
- Incident ID: `mon-ing_20261223t031302z_d9efee7c-job_failure`
- Source run: `traces/live-run-20261223T031303Z/` (latest saved real diagnosis for this incident type)
- Generated: `2026-12-23T03:16:47.886831Z`
- Trace ID: `trc-20261223T031357Z-df2c4798`
- Symptom: pipeline.job_failure severity=critical value=1.0 message=ingestion job ing-20261223T031302Z-d9efee7c finished with status failed.
- Verdict: **probable**
- Confidence: **medium** (score `0.65`)
- Severity: `critical`
- Failure domain: `security`

## Root cause

- Component: ingestion database role / raw.shipments
- Trigger: Privilege revocation or role membership change on raw.shipments
- Mechanism: Ingestion connection lacks privileges on raw.shipments, so the write/read fails with InsufficientPrivilege before staging/marts refresh, and no data quality metrics are recorded for the run
- Summary: The ingestion run ing-20261223T031302Z-d9efee7c failed with error_message "permission denied for table shipments", recorded in ops.pipeline_runs and echoed as an ingestion_failed ERROR with error_type InsufficientPrivilege. Permissions inspection of raw.shipments shows role agent_ro missing the listed privileges (INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER) on that table, matching the denied access. The exact database role bound to this run could not be confirmed, so the mechanism is supported but not fully proven.

## Confidence

Level `medium`, score `0.65`.

- Error log, run row, and permissions inspection all point to denied privileges on raw.shipments (ev:logs:fcf07c9904e0d12b, ev:sql_select:255efaec60763e0a, ev:permissions:a02e789960eaf3ef).
- The database role actually used by run ing-20261223T031302Z-d9efee7c was not established, so the link between the run and the inspected role agent_ro is inferred (evidence gap; hyp-2 remains active).
- No commit touching pipeline code or configuration exists in the retrieved history: the only diff touches docs/operations_tips.md, and grant-rule history for raw.shipments could not be checked (ev:git_diff:87ea5a94c10e568b, ev:git_history:b764c6b7904b4a71).

## Evidence

13 evidence items in `traces/live-run-20261223T031303Z/diagnosis.json` (masked snapshots embedded there).

- `ev:run_history:642d1d5f53db9c4b` - source `run_history`, timestamp `2026-12-23T03:13:58.035Z`
- `ev:sql_select:20439675b781d02e` - source `sql_select`, timestamp `2026-12-23T03:13:58.055Z`
- `ev:logs:fcf07c9904e0d12b` - source `logs`, timestamp `2026-12-23T03:13:58.075Z` (cited in root cause)
- `ev:git_history:b764c6b7904b4a71` - source `git_history`, timestamp `2026-12-23T03:13:58.118Z`
- `ev:git_diff:87ea5a94c10e568b` - source `git_diff`, timestamp `2026-12-23T03:13:58.191Z`
- `ev:config:ee3779fe1cfbd10d` - source `config`, timestamp `2026-12-23T03:13:58.203Z`
- `ev:schema:2c09617a2486ba9d` - source `schema`, timestamp `2026-12-23T03:13:58.317Z`
- `ev:sql_select:1986199cc3b77601` - source `sql_select`, timestamp `2026-12-23T03:13:58.336Z`
- `ev:lineage:e70cad435863ef9e` - source `lineage`, timestamp `2026-12-23T03:14:18.012Z`
- `ev:permissions:a02e789960eaf3ef` - source `permissions`, timestamp `2026-12-23T03:14:18.041Z` (cited in root cause)
- `ev:sql_select:255efaec60763e0a` - source `sql_select`, timestamp `2026-12-23T03:15:03.241Z` (cited in root cause)
- `ev:sql_select:d5615984067462ca` - source `sql_select`, timestamp `2026-12-23T03:15:50.867Z`
- `ev:logs:b4a30be13373e2a6` - source `logs`, timestamp `2026-12-23T03:16:12.796Z` (cited in root cause)

## Missing evidence

- [high] Identity of the database role/DSN actually used by run ing-20261223T031302Z-d9efee7c, to bind the failed run to the inspected role agent_ro. (attempted sources: sql_select, config, permissions, run_history; would change verdict: True)
- [high] Grant history for role agent_ro on raw.shipments (when privileges were revoked) and whether any pipeline configuration value changed; git history shows only 5 commits and the HEAD diff touches docs/operations_tips.md only. (attempted sources: git_history, git_diff, permissions, config; would change verdict: True)
- [medium] Baseline config_version and prior successful ingestion run for logistics-pipeline to compare against config_version 1.0.0; the pipeline_runs query for logistics-pipeline returned 0 rows. (attempted sources: sql_select; would change verdict: False)
- [low] Definition and recent changes of the data-quality rule/threshold: ops.data_quality_metrics returned 0 rows for this run, so no failing check or threshold is recorded. (attempted sources: sql_select, git_history; would change verdict: False)

## Trace path

- `traces/live-run-20261223T031303Z/trace.jsonl`
- Diagnosis: `traces/live-run-20261223T031303Z/diagnosis.json`
- Incident: `traces/live-run-20261223T031303Z/incident.json`
- Model responses: `traces/live-run-20261223T031303Z/model_responses.jsonl`
