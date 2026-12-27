# Approval Package v1 - mon-ing_20261226t195625z_6584d348-job_failure

Schema `incident-approval-package` v1.0 | Package `pkg-evaluation-bad_config_value` v1 | Hash `3c353d60ca70de4d840943e0d6aa73e76f130ee2d6e449884395bddfaade1830`

## One-screen summary

- **What broke:** A configuration change in config/pipeline.yaml raised quality.min_summary_rows from 100 to 50000 immediately before the ingestion run. The quality gate then compared summary_populated=252.0 against the new 50000 threshold and failed the run, even though source and mart data reconciled across the covered range.
- **Why:** The raised min_summary_rows threshold made a valid summary_populated count of 252.0 fail the critical data quality check.; component: config/pipeline.yaml quality.min_summary_rows
- **What to change:** Option 1 (config): Revert quality.min_summary_rows in config/pipeline.yaml -> config/pipeline.yaml [NOT APPLIED]; Option 2 (permission): Grant INSERT on marts.daily_delivery_summary to agent_ro -> warehouse/init/00_bootstrap_roles.sql [NOT APPLIED]
- **Confidence:** high (1.0) - 5 independent source type(s) cited: config, git_diff, git_history, metrics, sql_select (evidence: ev:sql_select:9a4929334a95b4ab, ev:config:c1c9206580ab570a...

## Incident

- ID: mon-ing_20261226t195625z_6584d348-job_failure | Symptom: ingestion job ing-20261226T195625Z-6584d348 finished with status failed.
- Services: logistics-pipeline | Assets: ops.data_quality_metrics, ops.pipeline_runs
- Severity: critical | Verdict: confirmed | Domain: infrastructure_config_change
- Window: 2026-12-26T19:50:00Z to 2026-12-26T20:00:00Z

## Timeline

- 2026-12-26T19:56:10Z [change] config/pipeline.yaml quality.min_summary_rows changed from 100 to 50000 by commit 4ebd72b6fc19573a943c7ab03b4f74b729e62a1e. (evidence: ev:git_diff:fdd57afd1dcb1940, ev:git_history:9f53d67684ef97bd)
- 2026-12-26T19:56:28.229795Z [failure] Failure: run ing-20261226T195625Z-6584d348 status failed (critical data quality failures: summary_populated). (evidence: ev:run_history:65aee2c955129144)
- 2026-12-26T19:56:28.229795Z [detection] Detection: signal pipeline.job_failure detected ingestion job ing-20261226T195625Z-6584d348 finished with status failed.. (evidence: ev:metrics:9474b49cd833cd1e)

## Evidence

- `ev:run_history:65aee2c955129144` (run_history), `ev:sql_select:9a4929334a95b4ab` (sql_select), `ev:logs:0e9c577f6917301a` (logs), `ev:logs:5be80f01753ba27a` (logs), `ev:git_history:f53179bd227dc3bc` (git_history), `ev:git_diff:b2f3102571da4150` (git_diff), `ev:config:c1c9206580ab570a` (config), `ev:schema:2c09617a2486ba9d` (schema), `ev:sql_select:1986199cc3b77601` (sql_select), `ev:git_history:9f53d67684ef97bd` (git_history), `ev:git_diff:fdd57afd1dcb1940` (git_diff), `ev:git_diff:9fe6519d2b335571` (git_diff), `ev:metrics:9474b49cd833cd1e` (metrics), `ev:lineage:1ce5a8086e7c9802` (lineage), `ev:sql_select:96a000216d1c9708` (sql_select), `ev:permissions:a913ed5ad3207c3c` (permissions)
- Raw evidence is in `package.json` under `evidence[]`.

## Rejected causes

- `hyp-2` raw source shipments/scan events: Source data volume or coverage within the available source range is materially lower than expected, so the summary mart legitimately contains only 252 rows. - rejected: Source coverage is 2026-11-23..2026-12-20 with 2191 rows and the raw/staging/mart reconciliation found no source-volume or date-coverage deficit. (evidence: ev:sql_select:1986199cc3b77601, ev:sql_select:96a000216d1c9708)
- `hyp-3` raw -> staging -> marts transformation: Pipeline transformation logic produced an incomplete summary mart, yielding summary_populated=252.0 independently of the threshold change. - rejected: Mart summary rows reconcile with raw and staging counts for the covered source range, so an incomplete transformation is not supported. (evidence: ev:sql_select:96a000216d1c9708)
- `hyp-4` quality gate for summary_populated: No real incident occurred: the job failed only because the newly configured quality guard correctly rejected a small but valid summary dataset. - rejected: The data reconciles and 252.0 would have passed the previous threshold of 100, so the failure was caused by the newly raised min_summary_rows threshold rather than a correct rejection of invalid data. (evidence: ev:sql_select:9a4929334a95b4ab, ev:config:c1c9206580ab570a, ev:git_diff:fdd57afd1dcb1940, ev:sql_select:96a000216d1c9708)

## Options

### opt-1 - config: Revert quality.min_summary_rows in config/pipeline.yaml
- **Target:** `config/pipeline.yaml` | `quality.min_summary_rows` | **Status:** NOT APPLIED (applied=False)
- **Why:** Revert quality.min_summary_rows from 50000 to 100 in config/pipeline.yaml; this addresses config/pipeline.yaml quality.min_summary_rows: A configuration change in config/pipeline.yaml raised quality.min_summary_rows from 100 to 50000 immediately before the ingestion run. The quality gate then compared summary_populated=252.0 against the new 50000 threshold and failed the run, even though source and mart data reconciled across the covered range.
- **Impacted (downstream lineage):** ops.data_quality_metrics
- **Validation:** After human approval, confirm quality.min_summary_rows equals 100 in config/pipeline.yaml. | Re-run the affected job and confirm summary_populated passes against the new threshold 100 after quality.min_summary_rows becomes 100.
- **Rollback:** Restore quality.min_summary_rows to 50000 in config/pipeline.yaml.
- **If nothing is done:** Without the change, summary_populated remains failed at observed value 252.0 against threshold 50000.0 and the job can keep failing.
- **Evidence IDs:** ev:config:c1c9206580ab570a, ev:git_history:9f53d67684ef97bd, ev:git_diff:fdd57afd1dcb1940, ev:git_diff:b2f3102571da4150, ev:git_diff:9fe6519d2b335571, ev:sql_select:9a4929334a95b4ab, ev:metrics:9474b49cd833cd1e, ev:lineage:1ce5a8086e7c9802, ev:run_history:65aee2c955129144
- **Proposed diff (NOT APPLIED):**

```diff
NOT APPLIED
--- a/config/pipeline.yaml
+++ b/config/pipeline.yaml
@@ -68,5 +68,5 @@
   max_null_required_fields: 0
   max_delivered_before_shipped: 0
-  min_summary_rows: 50000
+  min_summary_rows: 100
   min_summary_dates: 21
   expected_carriers: 3

```

### opt-2 - permission: Grant INSERT on marts.daily_delivery_summary to agent_ro
- **Target:** `warehouse/init/00_bootstrap_roles.sql` | `role:agent_ro.table:marts.daily_delivery_summary.privilege:INSERT` | **Status:** NOT APPLIED (applied=False)
- **Why:** Grant INSERT on marts.daily_delivery_summary to role agent_ro to address the reported missing privileges and permission failure in config/pipeline.yaml quality.min_summary_rows.
- **Impacted (downstream lineage):** none
- **Validation:** Confirm role agent_ro has INSERT on marts.daily_delivery_summary in the permission inspection output. | Re-run the failed job for config/pipeline.yaml quality.min_summary_rows and confirm the permission error no longer appears.
- **Rollback:** Revoke INSERT on marts.daily_delivery_summary from role agent_ro.
- **If nothing is done:** Without the change, access to marts.daily_delivery_summary for role agent_ro remains denied and the affected job can keep failing.
- **Evidence IDs:** ev:permissions:a913ed5ad3207c3c, ev:sql_select:9a4929334a95b4ab, ev:lineage:1ce5a8086e7c9802, ev:run_history:65aee2c955129144
- **Proposed diff (NOT APPLIED):**

```diff
NOT APPLIED
--- a/warehouse/init/00_bootstrap_roles.sql
+++ b/warehouse/init/00_bootstrap_roles.sql
@@ -48,2 +48,3 @@
 ALTER ROLE agent_ro SET lock_timeout = '1000ms';
 ALTER ROLE agent_ro SET idle_in_transaction_session_timeout = '10000ms';
+GRANT INSERT ON marts.daily_delivery_summary TO agent_ro;

```

## Risks

- opt-1: Reverting quality.min_summary_rows to 100 restores the earlier value (current value 50000, introduced by commit 4ebd72b6fc19573a943c7ab03b4f74b729e62a1e); dependent jobs expecting the current value may need coordination. (evidence: ev:config:c1c9206580ab570a, ev:git_history:9f53d67684ef97bd, ev:git_diff:fdd57afd1dcb1940, ev:git_diff:b2f3102571da4150, ev:git_diff:9fe6519d2b335571)
- opt-1: The change touches config/pipeline.yaml and can affect lineage components ops.data_quality_metrics; it requires explicit human approval and is never applied automatically. (evidence: ev:config:c1c9206580ab570a, ev:git_history:9f53d67684ef97bd, ev:git_diff:fdd57afd1dcb1940, ev:git_diff:b2f3102571da4150, ev:git_diff:9fe6519d2b335571, ev:lineage:1ce5a8086e7c9802)
- opt-2: Granting INSERT on marts.daily_delivery_summary to role agent_ro changes database privileges and requires human approval before execution. (evidence: ev:permissions:a913ed5ad3207c3c)
- opt-2: The privilege change can affect lineage components config/pipeline.yaml quality.min_summary_rows. (evidence: ev:permissions:a913ed5ad3207c3c, ev:lineage:1ce5a8086e7c9802)

## Trace link

- Trace ID: `trc-20261226T195630Z-79ab2ee3`
- Trace: `approval_packages/evaluation/bad_config_value/trace.jsonl` (`approval_packages/evaluation/bad_config_value/trace.jsonl`)

Gate: decisions are approve, reject, or send_back with a comment. Approve/reject only append to `approval_packages/decision_log.jsonl`; nothing is executed or applied.
