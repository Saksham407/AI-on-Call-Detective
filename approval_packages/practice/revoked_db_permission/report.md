# Approval Package v1 - mon-ing_20261223t031302z_d9efee7c-job_failure

Schema `incident-approval-package` v1.0 | Package `pkg-practice-revoked_db_permission` v1 | Hash `ab79578c8d1f24bb34b56f891628c5f7062a7ac197eedcda3b62cdbbb3d617ba`

## One-screen summary

- **What broke:** The ingestion run ing-20261223T031302Z-d9efee7c failed with error_message "permission denied for table shipments", recorded in ops.pipeline_runs and echoed as an ingestion_failed ERROR with error_type InsufficientPrivilege. Permissions inspection of raw.shipments shows role agent_ro missing the listed privileges (INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER) on that table, matching the denied access. The exact database role bound to this run could not be confirmed, so the mechanism is supported but not fully proven.
- **Why:** Ingestion connection lacks privileges on raw.shipments, so the write/read fails with InsufficientPrivilege before staging/marts refresh, and no data quality metrics are recorded for the run; component: ingestion database role / raw.shipments
- **What to change:** No repository change proposed; human review of the diagnosis and evidence is required.
- **Confidence:** medium (0.65) - Error log, run row, and permissions inspection all point to denied privileges on raw.shipments (ev:logs:fcf07c9904e0d12b, ev:sql_select:255efaec60763e0a...

## Incident

- ID: mon-ing_20261223t031302z_d9efee7c-job_failure | Symptom: pipeline.job_failure severity=critical value=1.0 message=ingestion job ing-20261223T031302Z-d9efee7c finished with status failed.
- Services: logistics-pipeline | Assets: ops.pipeline_runs
- Severity: - | Verdict: probable | Domain: security
- Window: 2026-12-23T03:03:03Z to 2026-12-23T03:18:03Z

## Timeline

- 2026-12-23T03:13:03.190429Z [change] Change: Privilege revocation or role membership change on raw.shipments (evidence: ev:git_history:b764c6b7904b4a71)
- 2026-12-23T03:13:03.190429Z [failure] Failure: run ing-20261223T031302Z-d9efee7c status failed (permission denied for table shipments). (evidence: ev:run_history:642d1d5f53db9c4b)
- 2026-12-23T03:13:03.190429Z [detection] Detection: signal pipeline.job_failure detected pipeline.job_failure severity=critical value=1.0 message=ingestion job ing-20261223T031302Z-d9efee7c finished with status failed.. (evidence: ev:sql_select:255efaec60763e0a)

## Evidence

- `ev:run_history:642d1d5f53db9c4b` (run_history), `ev:sql_select:20439675b781d02e` (sql_select), `ev:logs:fcf07c9904e0d12b` (logs), `ev:git_history:b764c6b7904b4a71` (git_history), `ev:git_diff:87ea5a94c10e568b` (git_diff), `ev:config:ee3779fe1cfbd10d` (config), `ev:schema:2c09617a2486ba9d` (schema), `ev:sql_select:1986199cc3b77601` (sql_select), `ev:lineage:e70cad435863ef9e` (lineage), `ev:permissions:a02e789960eaf3ef` (permissions), `ev:sql_select:255efaec60763e0a` (sql_select), `ev:sql_select:d5615984067462ca` (sql_select), `ev:logs:b4a30be13373e2a6` (logs)
- Raw evidence is in `package.json` under `evidence[]`.

## Rejected causes

- `hyp-3` warehouse raw.shipments table: The warehouse object raw.shipments was recreated or its ownership changed, dropping inherited grants for the ingestion role. - rejected: Permissions inspection reports explicit missing-privilege entries for role agent_ro on raw.shipments rather than a missing or recreated object; no DDL or ownership evidence supports recreation. (evidence: ev:permissions:a02e789960eaf3ef)
- `hyp-4` monitoring / ops.pipeline_runs: No real incident occurred: the monitor signal is a false or stale job-failure record and the ingestion failure did not affect data delivery. - rejected: The run row shows status failed with error_message "permission denied for table shipments", the log for the same run is an InsufficientPrivilege ingestion_failed ERROR, and permissions inspection confirms missing privileges; the failure is genuine. (evidence: ev:logs:fcf07c9904e0d12b, ev:permissions:a02e789960eaf3ef, ev:sql_select:255efaec60763e0a)

## Options

- No remediation options proposed.
## Risks

- None recorded.

## Trace link

- Trace ID: `trc-20261223T031357Z-df2c4798`
- Trace: `approval_packages/practice/revoked_db_permission/trace.jsonl` (`approval_packages/practice/revoked_db_permission/trace.jsonl`)

Gate: decisions are approve, reject, or send_back with a comment. Approve/reject only append to `approval_packages/decision_log.jsonl`; nothing is executed or applied.
