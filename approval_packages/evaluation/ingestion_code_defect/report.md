# Approval Package v1 - mon-ing_20261226t201446z_e1f25644-job_failure

Schema `incident-approval-package` v1.0 | Package `pkg-evaluation-ingestion_code_defect` v1 | Hash `87874b3c774ecae690666410be7997ebc996a80b5fbfb1cd770ac6e11b18bab2`

## One-screen summary

- **What broke:** Run ing-20261226T201446Z-e1f25644 ended with status failed. Data pipeline execution failure: A pipeline run or job stage failed, stalled, or did not deliver its expected output because of an execution-level failure. Recorded failure: 'service_tier'. Observed log chain: ingestion_started: starting ingestion run -> postgres_healthy: postgres connection verified -> carrier_api_checked: carrier API health check completed.
- **Why:** Data pipeline execution failure: 'service_tier'; component: ingestion
- **What to change:** Option 1 (escalate): Escalate to human review at the approval gate -> logistics-pipeline.human_approval_gate [NOT APPLIED]
- **Confidence:** medium (0.79) - 2 independent source type(s) cited: logs, run_history (evidence: ev:run_history:da8ea7851219652e, ev:logs:65353b2227a64f64).

## Incident

- ID: mon-ing_20261226t201446z_e1f25644-job_failure | Symptom: ingestion job ing-20261226T201446Z-e1f25644 finished with status failed.
- Services: logistics-pipeline | Assets: ops.pipeline_runs
- Severity: critical | Verdict: probable | Domain: data_pipeline
- Window: 2026-12-26T20:10:00Z to 2026-12-26T20:20:00Z

## Timeline

- 2026-12-26T20:14:46.164707Z [change] Change: Run ing-20261226T201446Z-e1f25644 ended with status failed. Data pipeline execution failure: A pipeline run or job stage failed, stalled, or did not deliver its expected output because of an execution-level failure. Recorded failure: 'service_tier'. Observed log chain: ingestion_started: starting... (evidence: ev:git_history:1e549437abcedd17)
- 2026-12-26T20:14:46.782381Z [failure] Failure: run ing-20261226T201446Z-e1f25644 status failed ('service_tier'). (evidence: ev:run_history:da8ea7851219652e)
- 2026-12-26T20:14:46.782381Z [detection] Detection: signal pipeline.job_failure detected ingestion job ing-20261226T201446Z-e1f25644 finished with status failed.. (evidence: ev:metrics:04cc5584200eb598)

## Evidence

- `ev:run_history:da8ea7851219652e` (run_history), `ev:sql_select:20439675b781d02e` (sql_select), `ev:logs:65353b2227a64f64` (logs), `ev:logs:986f9b34b5a39c05` (logs), `ev:git_history:1e549437abcedd17` (git_history), `ev:git_diff:7cf4008b25c820d2` (git_diff), `ev:config:3cab78d4d38eb1c0` (config), `ev:schema:2c09617a2486ba9d` (schema), `ev:sql_select:1986199cc3b77601` (sql_select), `ev:metrics:04cc5584200eb598` (metrics), `ev:lineage:1ce5a8086e7c9802` (lineage), `ev:git_diff:5fc6a623113bb250` (git_diff), `ev:sql_select:81fdbcee74c687d9` (sql_select)
- Raw evidence is in `package.json` under `evidence[]`.

## Rejected causes

- `hyp-no-real-incident` ops.pipeline_runs / logistics-pipeline: The failed ingestion run is an isolated non-production, test, or expected failure artifact without real business data impact. - rejected: Run and log evidence show a failed production ingestion job with an operational KeyError rather than a test or expected validation artifact. (evidence: ev:run_history:da8ea7851219652e, ev:logs:65353b2227a64f64)
- `hyp-code-regression` ingestion/app/ingest.py: A recent change to ingestion/app/ingest.py introduced a code defect that indexes 'service_tier' on a payload that does not guarantee that key. - rejected: The inspected ingest.py and HEAD diffs do not show a service_tier-related change, directly contradicting the predicted code regression. (evidence: ev:git_diff:5fc6a623113bb250, ev:git_diff:7cf4008b25c820d2)
- `hyp-config-mapping` config/pipeline.yaml / ingestion configuration: Pipeline configuration or environment mapping for the carrier ingestion path is invalid or stale for the running code, causing service_tier to be absent after configuration-driven transformation. - rejected: The retrieved pipeline configuration shows no service_tier mapping or setting change, contradicting the predicted configuration inconsistency. (evidence: ev:config:3cab78d4d38eb1c0)

## Options

### opt-1 - escalate: Escalate to human review at the approval gate
- **Target:** `-` | `logistics-pipeline.human_approval_gate` | **Status:** NOT APPLIED (applied=False)
- **Why:** Escalate incident mon-ing_20261226t201446z_e1f25644-job_failure to the owning team for human review before any remediation is approved; this state never applies changes.
- **Impacted (downstream lineage):** none
- **Validation:** Have the owning team review the cited diagnosis evidence and confirm the root cause. | Record explicit human approval before applying any separately reviewed remediation.
- **Rollback:** No change is applied by an escalation, so no rollback is required.
- **If nothing is done:** Without escalation, no human decision is recorded and the incident at ingestion may remain unresolved.
- **Evidence IDs:** ev:run_history:da8ea7851219652e, ev:metrics:04cc5584200eb598, ev:lineage:1ce5a8086e7c9802
- **Proposed diff (NOT APPLIED):**

```diff
NOT APPLIED
# No change proposed: escalate for human review.

```

## Risks

- opt-1: Escalation adds human review latency while the diagnosed condition may continue to affect the impacted components. (evidence: ev:run_history:da8ea7851219652e, ev:lineage:1ce5a8086e7c9802)

## Trace link

- Trace ID: `trc-20261226T201450Z-44ee09e9`
- Trace: `approval_packages/evaluation/ingestion_code_defect/trace.jsonl` (`approval_packages/evaluation/ingestion_code_defect/trace.jsonl`)

Gate: decisions are approve, reject, or send_back with a comment. Approve/reject only append to `approval_packages/decision_log.jsonl`; nothing is executed or applied.
