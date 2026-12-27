# Approval Package v1 - mon-ing_20261226t194124z_f07b189a-job_failure

Schema `incident-approval-package` v1.0 | Package `pkg-evaluation-upstream_field_renamed` v1 | Hash `f4a6ce8dbc952acafcaade9ed411d3324becd0ec092046b96810ca94aefce4f2`

## One-screen summary

- **What broke:** The ingestion run attempted to insert a daily_delivery_summary row whose service_level was null, so the table's NOT NULL constraint rejected the row and aborted the job. The null originates in the upstream shipment data feeding the raw/staging layers for summary date 2026-11-23, not in a recent code change.
- **Why:** Insert of a row with null service_level into daily_delivery_summary fails the NOT NULL check, raising NotNullViolation and failing the ingestion run.; component: logistics-pipeline ingestion -> marts.daily_delivery_summary
- **What to change:** Option 1 (escalate): Escalate to human review at the approval gate -> logistics-pipeline.human_approval_gate [NOT APPLIED]
- **Confidence:** medium (0.79) - 6 independent source type(s) cited: git_diff, git_history, lineage, logs, run_history, sql_select (evidence: ev:logs:4976265d52d47c61, ev:sql_select:b3c0f5a56d5ab9d6...

## Incident

- ID: mon-ing_20261226t194124z_f07b189a-job_failure | Symptom: ingestion job ing-20261226T194124Z-f07b189a finished with status failed.
- Services: logistics-pipeline | Assets: ops.pipeline_runs
- Severity: critical | Verdict: probable | Domain: data_pipeline
- Window: 2026-12-26T19:40:00Z to 2026-12-26T19:50:00Z

## Timeline

- 2026-11-23T00:00:00Z [change] Change: The ingestion run attempted to insert a daily_delivery_summary row whose service_level was null, so the table's NOT NULL constraint rejected the row and aborted the job. The null originates in the upstream shipment data feeding the raw/staging layers for summary date 2026-11-23, not in a recent code... (evidence: ev:git_history:d22c16e62240f9e2)
- 2026-12-26T19:41:27.665578Z [failure] Failure: run ing-20261226T194124Z-f07b189a status failed (null value in column "service_level" of relation "daily_delivery_summary" violates not-null constraint
DETAIL:  Failing row contains (2026-11-23, CREST_COURIER, null, 29, 29, 26, 3, 1, 0.0345, 0.8966, 41.61, 66.13).). (evidence: ev:run_history:b9e83ceb784c11f3)
- 2026-12-26T19:41:27.665578Z [detection] Detection: signal pipeline.job_failure detected ingestion job ing-20261226T194124Z-f07b189a finished with status failed.. (evidence: ev:metrics:66c0c77012cc656b)

## Evidence

- `ev:run_history:b9e83ceb784c11f3` (run_history), `ev:sql_select:20439675b781d02e` (sql_select), `ev:logs:4976265d52d47c61` (logs), `ev:logs:4f5894bea52b4d53` (logs), `ev:git_history:d22c16e62240f9e2` (git_history), `ev:git_diff:b942887d70e96b23` (git_diff), `ev:config:3cab78d4d38eb1c0` (config), `ev:schema:2c09617a2486ba9d` (schema), `ev:sql_select:1986199cc3b77601` (sql_select), `ev:metrics:66c0c77012cc656b` (metrics), `ev:lineage:1ce5a8086e7c9802` (lineage), `ev:sql_select:b3c0f5a56d5ab9d6` (sql_select), `ev:git_history:e72a78d2a4d9aa03` (git_history)
- Raw evidence is in `package.json` under `evidence[]`.

## Rejected causes

- `hyp-2` logistics-pipeline ingestion transformation: A recent ingestion or transformation code change dropped, renamed, or failed to populate service_level before inserting into daily_delivery_summary. - rejected: The only recent diff touches api/app/main.py and no commit or history entry changes service_level ingestion or transformation logic, so the code-regression prediction is not met. (evidence: ev:git_diff:b942887d70e96b23, ev:git_history:d22c16e62240f9e2, ev:git_history:e72a78d2a4d9aa03)
- `hyp-4` monitoring or non-production pipeline run: The alert is a false positive or non-impacting transient failure, so no real production incident occurred. - rejected: Run history and error logs show a real failed production ingestion run with no successful retry or replacement. (evidence: ev:run_history:b9e83ceb784c11f3, ev:logs:4976265d52d47c61)

## Options

### opt-1 - escalate: Escalate to human review at the approval gate
- **Target:** `-` | `logistics-pipeline.human_approval_gate` | **Status:** NOT APPLIED (applied=False)
- **Why:** Escalate incident mon-ing_20261226t194124z_f07b189a-job_failure to the owning team for human review before any remediation is approved; this state never applies changes.
- **Impacted (downstream lineage):** ops.data_quality_metrics, ops.monitor_signals
- **Validation:** Have the owning team review the cited diagnosis evidence and confirm the root cause. | Record explicit human approval before applying any separately reviewed remediation.
- **Rollback:** No change is applied by an escalation, so no rollback is required.
- **If nothing is done:** Without escalation, no human decision is recorded and the incident at logistics-pipeline ingestion -> marts.daily_delivery_summary may remain unresolved.
- **Evidence IDs:** ev:logs:4976265d52d47c61, ev:sql_select:b3c0f5a56d5ab9d6, ev:sql_select:1986199cc3b77601, ev:lineage:1ce5a8086e7c9802, ev:metrics:66c0c77012cc656b
- **Proposed diff (NOT APPLIED):**

```diff
NOT APPLIED
# No change proposed: escalate for human review.

```

## Risks

- opt-1: Escalation adds human review latency while the diagnosed condition may continue to affect the impacted components. (evidence: ev:logs:4976265d52d47c61, ev:sql_select:b3c0f5a56d5ab9d6, ev:sql_select:1986199cc3b77601, ev:lineage:1ce5a8086e7c9802)

## Trace link

- Trace ID: `trc-20261226T194130Z-76712f27`
- Trace: `approval_packages/evaluation/upstream_field_renamed/trace.jsonl` (`approval_packages/evaluation/upstream_field_renamed/trace.jsonl`)

Gate: decisions are approve, reject, or send_back with a comment. Approve/reject only append to `approval_packages/decision_log.jsonl`; nothing is executed or applied.
