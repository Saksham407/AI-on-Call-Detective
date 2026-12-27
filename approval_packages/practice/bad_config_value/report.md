# Approval Package v1 - mon-ing_20261223t060352z_a1898563-job_failure

Schema `incident-approval-package` v1.0 | Package `pkg-practice-bad_config_value` v1 | Hash `3269c28d38736c2238539cef550e95a7c1b3e4b7a8e761475dfad9fe92e43e44`

## One-screen summary

- **What broke:** The quality gate for summary_populated failed because config/pipeline.yaml changed quality.min_summary_rows from 100 to 50000 in commit 6bae81a18f82be0e6c400d24cd2e4cfb359dc171, while the measured metric_value was 252.0. Source data has 2191 rows and no source volume drop, so the 252.0 summary count is consistent with available data rather than a source regression.
- **Why:** Threshold increase from 100 to 50000 made a normal summary_populated value of 252.0 fail the data quality gate.; component: config/pipeline.yaml
- **What to change:** No repository change proposed; human review of the diagnosis and evidence is required.
- **Confidence:** high (1.0) - 6 independent source type(s) cited: config, git_diff, git_history, logs, run_history, sql_select (evidence: ev:config:c1c9206580ab570a, ev:sql_select:8169a2d71fea3b05...

## Incident

- ID: mon-ing_20261223t060352z_a1898563-job_failure | Symptom: ingestion job ing-20261223T060352Z-a1898563 finished with status failed.
- Services: logistics-pipeline | Assets: ops.pipeline_runs, ops.data_quality_metrics
- Severity: critical | Verdict: confirmed | Domain: configuration
- Window: 2026-12-23T06:00:00Z to 2026-12-23T06:10:00Z

## Timeline

- 2026-12-23T06:03:36Z [change] config/pipeline.yaml commit 6bae81a18f82be0e6c400d24cd2e4cfb359dc171 set quality.min_summary_rows to 50000, previous value 100. (evidence: ev:git_diff:1fdded6e02197cca, ev:git_history:7abb4beaaae92601)
- 2026-12-23T06:03:55.511387Z [failure] Failure: run ing-20261223T060352Z-a1898563 status failed (critical data quality failures: summary_populated). (evidence: ev:run_history:c5dde2b0300474c9)
- 2026-12-23T06:03:55.511387Z [detection] Detection: signal pipeline.job_failure detected ingestion job ing-20261223T060352Z-a1898563 finished with status failed.. (evidence: ev:metrics:045a9ae06c752ece)

## Evidence

- `ev:run_history:c5dde2b0300474c9` (run_history), `ev:sql_select:8169a2d71fea3b05` (sql_select), `ev:logs:d7233bb6f12e6a43` (logs), `ev:git_history:d1764137c320552d` (git_history), `ev:git_diff:2e2a8e81dea5f6ba` (git_diff), `ev:config:c1c9206580ab570a` (config), `ev:schema:2c09617a2486ba9d` (schema), `ev:sql_select:1986199cc3b77601` (sql_select), `ev:git_history:7abb4beaaae92601` (git_history), `ev:git_diff:1fdded6e02197cca` (git_diff), `ev:git_diff:b145ab556da94644` (git_diff), `ev:metrics:045a9ae06c752ece` (metrics), `ev:lineage:e70cad435863ef9e` (lineage), `ev:sql_select:4f203cd242df4a48` (sql_select)
- Raw evidence is in `package.json` under `evidence[]`.

## Rejected causes

- `hyp-no-real-incident` quality gate for summary_populated: No real data or service incident occurred; the run failure is a false-positive quality-gate artifact from an unrealistic new threshold on a small data set. - rejected: The quality gate failure is caused by a deliberate threshold change from 100 to 50000, not an unchanged rule false positive. (evidence: ev:git_history:7abb4beaaae92601, ev:git_diff:1fdded6e02197cca)
- `hyp-source-regression` raw/staging source data: Source data volume or completeness regressed, producing an abnormally low summary_populated value of 252.0. - rejected: Source data covers 2026-11-23..2026-12-20 with 2191 rows and the recent-run/source-count query shows no source volume drop, so 252.0 is consistent with the available data rather than a regression. (evidence: ev:sql_select:1986199cc3b77601, ev:sql_select:4f203cd242df4a48)
- `hyp-pipeline-logic` logistics-pipeline transformation: Pipeline transformation logic produced an incomplete or incorrect daily summary, yielding only 252.0 populated summary rows. - rejected: The recent-run query shows only one failed check (summary_populated) with source and summary counts reconciling, and lineage shows the expected raw-to-staging-to-mart path with no transformation error. (evidence: ev:sql_select:4f203cd242df4a48, ev:lineage:e70cad435863ef9e)

## Options

- No remediation options proposed.
## Risks

- None recorded.

## Trace link

- Trace ID: `trc-20261223T060513Z-4b5976a0`
- Trace: `approval_packages/practice/bad_config_value/trace.jsonl` (`approval_packages/practice/bad_config_value/trace.jsonl`)

Gate: decisions are approve, reject, or send_back with a comment. Approve/reject only append to `approval_packages/decision_log.jsonl`; nothing is executed or applied.
