# Approval Package v1 - mon-ing_20261226t202200z_38dbe28f-job_failure

Schema `incident-approval-package` v1.0 | Package `pkg-evaluation-job_crash_mid_run` v1 | Hash `f40af16260e252ce277c8b796c0afe6d69db15406f0141b295494bd2a6668dc9`

## One-screen summary

- **What broke:** The ingestion run failed with a RuntimeError described as a mid-run job crash before transforms, but no traceback ties the failure to the HEAD commit that changed ingestion/app/ingest.py. Configuration validity and previous pipeline.yaml values could not be compared, so a single cause is not confirmed.
- **Why:** Unresolved application/runtime termination of the ingestion worker before transforms completed; component: ingestion/app/ingest.py / ingestion worker
- **What to change:** Option 1 (code): Remove the unconditional crash raise injected into run_ingestion before transforms -> ingestion/app/ingest.py [NOT APPLIED]
- **Confidence:** low (0.3) - 4 independent source type(s) cited: config, git_diff, git_history, logs (evidence: ev:logs:7685a3fc2b33a92e, ev:git_diff:1d1ea4fe2c5d8dd1, ev:git_history:1601c0b125cc816e...

## Incident

- ID: mon-ing_20261226t202200z_38dbe28f-job_failure | Symptom: ingestion job ing-20261226T202200Z-38dbe28f finished with status failed.
- Services: logistics-pipeline | Assets: ops.pipeline_runs
- Severity: critical | Verdict: probable | Domain: application_code
- Window: 2026-12-26T20:20:00Z to 2026-12-26T20:30:00Z

## Timeline

- 2026-12-26T20:21:46Z [change] HEAD commit changed ingestion/app/ingest.py shortly before the failed run. (evidence: ev:git_diff:1d1ea4fe2c5d8dd1, ev:git_history:1601c0b125cc816e)
- 2026-12-26T20:22:03.286460Z [failure] Failure: run ing-20261226T202200Z-38dbe28f status failed (mid-run job crash: ingestion worker terminated before transforms). (evidence: ev:run_history:f524a7c18f890842)
- 2026-12-26T20:22:03.286460Z [detection] Detection: signal pipeline.job_failure detected ingestion job ing-20261226T202200Z-38dbe28f finished with status failed.. (evidence: ev:metrics:2bd158fca59f8e2e)

## Evidence

- `ev:run_history:f524a7c18f890842` (run_history), `ev:sql_select:20439675b781d02e` (sql_select), `ev:logs:7685a3fc2b33a92e` (logs), `ev:logs:895dee2657fb16ca` (logs), `ev:git_history:1601c0b125cc816e` (git_history), `ev:git_diff:1d1ea4fe2c5d8dd1` (git_diff), `ev:config:3cab78d4d38eb1c0` (config), `ev:schema:2c09617a2486ba9d` (schema), `ev:sql_select:1986199cc3b77601` (sql_select), `ev:metrics:2bd158fca59f8e2e` (metrics), `ev:lineage:1ce5a8086e7c9802` (lineage), `ev:sql_select:4a445e2fda2e625d` (sql_select), `ev:sql_select:d832fa4f44e33783` (sql_select), `ev:config:70bc199f1928d6b5` (config)
- Raw evidence is in `package.json` under `evidence[]`.

## Rejected causes

- `hyp-worker-killed` ingestion worker runtime host/container: The ingestion worker process was externally terminated by the runtime infrastructure, such as an OOM kill or container stop, rather than by application logic. - rejected: Error logs show a Python RuntimeError from the ingestion application rather than an external signal, OOM, or container termination, directly contradicting this mechanism. (evidence: ev:logs:7685a3fc2b33a92e, ev:sql_select:d832fa4f44e33783)

## Options

### opt-1 - code: Remove the unconditional crash raise injected into run_ingestion before transforms
- **Target:** `ingestion/app/ingest.py` | `run_ingestion() pre-transform block` | **Status:** NOT APPLIED (applied=False)
- **Why:** The failed run logged 'mid-run job crash: worker terminated before transforms' immediately after raw load and before transforms, and the HEAD commit 6f9ae3db9f471b5b2a4e5690043005139ac0d2d1 added exactly that logger.error plus an unconditional raise RuntimeError at that point in run_ingestion. Removing the injected block lets execution reach apply_transforms, which is the step the run never reached.
- **Impacted (downstream lineage):** ops.data_quality_metrics, staging.stg_shipments, staging.stg_scan_events, marts.daily_delivery_summary, ops.monitor_signals
- **Validation:** Re-run ingestion for the same seed/config and confirm the run no longer emits ingestion_crashed and reaches transforms_started. | Confirm ops.pipeline_runs status becomes succeeded and rows_loaded_scans/rows_loaded_shipments are populated. | Verify no new ERROR records in ops.pipeline_logs for the run.
- **Rollback:** Revert the commit that removes the block (git revert) to restore the previous ingestion/app/ingest.py content. | Re-deploy the prior image tag and confirm the file matches commit 6f9ae3db9f471b5b2a4e5690043005139ac0d2d1.
- **If nothing is done:** Every ingestion run will continue to terminate before transforms with the same RuntimeError, leaving raw.shipments loaded but staging and marts unrefreshed and the pipeline.job_failure signal ongoing.
- **Evidence IDs:** ev:git_diff:1d1ea4fe2c5d8dd1, ev:logs:7685a3fc2b33a92e, ev:run_history:f524a7c18f890842, ev:sql_select:d832fa4f44e33783, ev:lineage:1ce5a8086e7c9802
- **Proposed diff (NOT APPLIED):**

```diff
NOT APPLIED
--- a/ingestion/app/ingest.py
+++ b/ingestion/app/ingest.py
@@ -274,14 +274,6 @@ def run_ingestion(config=None):
             },
         )
 
-        logger.error(
-            "ingestion_crashed",
-            "mid-run job crash: worker terminated before transforms",
-            {"stage": "transforms", "error_type": "WorkerCrashed"},
-        )
-        raise RuntimeError(
-            "mid-run job crash: ingestion worker terminated before transforms"
-        )
         transforms_started = time.perf_counter()
         applied = apply_transforms(conn, sql_dir(config))
         transforms_latency = round((time.perf_counter() - transforms_started) * 1000.0, 2)

```

## Risks

- opt-1: The diagnosis rates root-cause certainty as unknown and the commit is only a candidate trigger, so the crash may recur from a different cause once this block is removed. (evidence: ev:git_diff:1d1ea4fe2c5d8dd1)
- opt-1: If the injected block was intentional fault-injection test scaffolding, removing it changes test behavior. (evidence: ev:git_diff:1d1ea4fe2c5d8dd1, ev:logs:7685a3fc2b33a92e, ev:run_history:f524a7c18f890842, ev:sql_select:d832fa4f44e33783)
- opt-1: Downstream transforms may fail on their own once reached, producing a different failure mode. (evidence: ev:git_diff:1d1ea4fe2c5d8dd1, ev:logs:7685a3fc2b33a92e, ev:run_history:f524a7c18f890842, ev:sql_select:d832fa4f44e33783)

## Trace link

- Trace ID: `trc-20261226T202205Z-199d7165`
- Trace: `approval_packages/evaluation/job_crash_mid_run/trace.jsonl` (`approval_packages/evaluation/job_crash_mid_run/trace.jsonl`)

Gate: decisions are approve, reject, or send_back with a comment. Approve/reject only append to `approval_packages/decision_log.jsonl`; nothing is executed or applied.
