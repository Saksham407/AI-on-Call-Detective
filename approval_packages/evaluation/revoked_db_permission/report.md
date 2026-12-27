# Approval Package v1 - mon-ing_20261226t194935z_5b562e9d-job_failure

Schema `incident-approval-package` v1.0 | Package `pkg-evaluation-revoked_db_permission` v1 | Hash `d98aa8bfe5962825b51d12b011266090e9db2c16b43e4a38657881d57de5f444`

## One-screen summary

- **What broke:** The ingestion run used database role ingestion_app, confirmed by config/pipeline.yaml DATABASE_URL, and attempted to write raw.shipments. Effective privileges for ingestion_app lack INSERT on raw.shipments, so PostgreSQL rejected the write with InsufficientPrivilege and the run failed.
- **Why:** Missing INSERT privilege for role ingestion_app on raw.shipments; component: raw.shipments
- **What to change:** Option 1 (permission): Grant REFERENCES on marts.daily_delivery_summary to ingestion_app -> warehouse/init/00_bootstrap_roles.sql [NOT APPLIED]
- **Confidence:** high (1.0) - 4 independent source type(s) cited: config, logs, permissions, run_history (evidence: ev:config:3cab78d4d38eb1c0, ev:permissions:95a64aba71885aef, ev:logs:ffd0d33d8bbebad1...

## Incident

- ID: mon-ing_20261226t194935z_5b562e9d-job_failure | Symptom: ingestion job ing-20261226T194935Z-5b562e9d finished with status failed.
- Services: logistics-pipeline | Assets: ops.pipeline_runs
- Severity: critical | Verdict: confirmed | Domain: auth_permissions_connectivity
- Window: 2026-12-26T19:40:00Z to 2026-12-26T19:50:00Z

## Timeline

- 2026-12-26T19:49:36.749993Z [change] Change: Ingestion job write to raw.shipments using role ingestion_app (evidence: ev:git_history:c82ff2f368ff5c1d)
- 2026-12-26T19:49:36.750694Z [failure] Failure: run ing-20261226T194935Z-5b562e9d status failed (permission denied for table shipments). (evidence: ev:run_history:561f68e772334899)
- 2026-12-26T19:49:36.750694Z [detection] Detection: signal pipeline.job_failure detected ingestion job ing-20261226T194935Z-5b562e9d finished with status failed.. (evidence: ev:metrics:8e0b9fb98b5b856c)

## Evidence

- `ev:run_history:561f68e772334899` (run_history), `ev:sql_select:20439675b781d02e` (sql_select), `ev:logs:ffd0d33d8bbebad1` (logs), `ev:logs:a6ab705257b172ed` (logs), `ev:git_history:c82ff2f368ff5c1d` (git_history), `ev:git_diff:55c616974da2e335` (git_diff), `ev:config:3cab78d4d38eb1c0` (config), `ev:schema:2c09617a2486ba9d` (schema), `ev:sql_select:1986199cc3b77601` (sql_select), `ev:config:cdebcea5aaa6d9ba` (config), `ev:config:afd9c263e3e06fac` (config), `ev:config:eddf9279ea22ee2c` (config), `ev:config:4d70c3990224b40f` (config), `ev:permissions:95a64aba71885aef` (permissions), `ev:metrics:8e0b9fb98b5b856c` (metrics), `ev:lineage:1ce5a8086e7c9802` (lineage)
- Raw evidence is in `package.json` under `evidence[]`.

## Rejected causes

- `hyp-4` ops.pipeline_runs alerting path: The signal is a false-positive or non-production failure from an auxiliary or inspection path, and no real production ingestion incident occurred. - rejected: Run history and logs confirm the production ingestion run for the critical pipeline failed with InsufficientPrivilege. (evidence: ev:run_history:561f68e772334899, ev:logs:ffd0d33d8bbebad1)
- `hyp-2` database.dsn_env credential configuration: The ingestion job is configured with the wrong database identity or credential, so ingestion_app is not the intended writer role. - rejected: Config shows the ingestion job resolves DATABASE_URL to ingestion_app as the intended writer role with no alternate-role routing, so the identity is not misconfigured. (evidence: ev:config:3cab78d4d38eb1c0, ev:config:cdebcea5aaa6d9ba)
- `hyp-3` Postgres connection or session used by ingestion: The denial is caused by a transient database session, read-only endpoint, or connectivity-related permission enforcement rather than a missing grant. - rejected: Permissions evidence shows INSERT is genuinely absent for ingestion_app on raw.shipments rather than transiently enforced, and config shows a normal writer endpoint, refuting a session/read-only cause. (evidence: ev:permissions:95a64aba71885aef, ev:config:3cab78d4d38eb1c0)

## Options

### opt-1 - permission: Grant REFERENCES on marts.daily_delivery_summary to ingestion_app
- **Target:** `warehouse/init/00_bootstrap_roles.sql` | `role:ingestion_app.table:marts.daily_delivery_summary.privilege:REFERENCES` | **Status:** NOT APPLIED (applied=False)
- **Why:** Grant REFERENCES on marts.daily_delivery_summary to role ingestion_app to address the reported missing privileges and permission failure in raw.shipments.
- **Impacted (downstream lineage):** ops.data_quality_metrics, staging.stg_shipments, marts.daily_delivery_summary, ops.monitor_signals
- **Validation:** Confirm role ingestion_app has REFERENCES on marts.daily_delivery_summary in the permission inspection output. | Re-run the failed job for raw.shipments and confirm the permission error no longer appears.
- **Rollback:** Revoke REFERENCES on marts.daily_delivery_summary from role ingestion_app.
- **If nothing is done:** Without the change, access to marts.daily_delivery_summary for role ingestion_app remains denied and the affected job can keep failing.
- **Evidence IDs:** ev:permissions:95a64aba71885aef, ev:metrics:8e0b9fb98b5b856c, ev:config:3cab78d4d38eb1c0, ev:lineage:1ce5a8086e7c9802, ev:run_history:561f68e772334899
- **Proposed diff (NOT APPLIED):**

```diff
NOT APPLIED
--- a/warehouse/init/00_bootstrap_roles.sql
+++ b/warehouse/init/00_bootstrap_roles.sql
@@ -48,2 +48,3 @@
 ALTER ROLE agent_ro SET lock_timeout = '1000ms';
 ALTER ROLE agent_ro SET idle_in_transaction_session_timeout = '10000ms';
+GRANT REFERENCES ON marts.daily_delivery_summary TO ingestion_app;

```

## Risks

- opt-1: Granting REFERENCES on marts.daily_delivery_summary to role ingestion_app changes database privileges and requires human approval before execution. (evidence: ev:permissions:95a64aba71885aef)
- opt-1: The privilege change can affect lineage components ops.data_quality_metrics, staging.stg_shipments, marts.daily_delivery_summary, ops.monitor_signals. (evidence: ev:permissions:95a64aba71885aef, ev:lineage:1ce5a8086e7c9802)

## Trace link

- Trace ID: `trc-20261226T194939Z-54f17762`
- Trace: `approval_packages/evaluation/revoked_db_permission/trace.jsonl` (`approval_packages/evaluation/revoked_db_permission/trace.jsonl`)

Gate: decisions are approve, reject, or send_back with a comment. Approve/reject only append to `approval_packages/decision_log.jsonl`; nothing is executed or applied.
