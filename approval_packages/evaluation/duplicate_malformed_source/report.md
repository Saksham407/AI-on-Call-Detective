# Approval Package v1 - mon-ing_20261226t195957z_95adc8ac-job_failure

Schema `incident-approval-package` v1.0 | Package `pkg-evaluation-duplicate_malformed_source` v1 | Hash `ca3645318c65901dc6763d7778bf1de33cd7cdda3f533a247352fb4da4257702`

## One-screen summary

- **What broke:** Ingestion job ing-20261226T195957Z-95adc8ac attempted to insert shipment_id shp-20261123-00001 into raw.shipments when that key already existed. The insert was rejected, producing 'ingestion failed: UniqueViolation'. The shipment belongs to earlier source coverage ('2026-11-23..2026-12-20 rows=2191'), but the run trigger and carrier payload were not established.
- **Why:** Plain insert of a shipment primary key that already exists in raw.shipments, so the unique constraint rejects the duplicate and fails the ingestion job.; component: raw.shipments ingestion loader
- **What to change:** Option 1 (escalate): Escalate to human review at the approval gate -> logistics-pipeline.human_approval_gate [NOT APPLIED]
- **Confidence:** medium (0.79) - 5 independent source type(s) cited: git_diff, git_history, logs, run_history, sql_select (evidence: ev:logs:0517186f230abeca, ev:run_history:95c7b905c285097f...

## Incident

- ID: mon-ing_20261226t195957z_95adc8ac-job_failure | Symptom: ingestion job ing-20261226T195957Z-95adc8ac finished with status failed.
- Services: logistics-pipeline | Assets: ops.pipeline_runs
- Severity: critical | Verdict: probable | Domain: data_pipeline
- Window: 2026-12-26T19:50:00Z to 2026-12-26T20:10:00Z

## Timeline

- 2026-11-23T00:00:00Z [change] Source shipment coverage begins and includes 2191 rows through 2026-12-20. (evidence: ev:sql_select:1986199cc3b77601)
- 2026-12-26T19:59:59.286969Z [failure] Failure: run ing-20261226T195957Z-95adc8ac status failed (duplicate key value violates unique constraint "shipments_pkey"
DETAIL:  Key (shipment_id)=(shp-20261123-00001) already exists.). (evidence: ev:run_history:95c7b905c285097f)
- 2026-12-26T19:59:59.286969Z [detection] Detection: signal pipeline.job_failure detected ingestion job ing-20261226T195957Z-95adc8ac finished with status failed.. (evidence: ev:metrics:a983008bd7b88c8b)

## Evidence

- `ev:run_history:95c7b905c285097f` (run_history), `ev:sql_select:20439675b781d02e` (sql_select), `ev:logs:0517186f230abeca` (logs), `ev:logs:f9e96dd2e0d0dd0a` (logs), `ev:git_history:ca4478ddcb1a6d90` (git_history), `ev:git_diff:a4230a20ed4cb1aa` (git_diff), `ev:config:3cab78d4d38eb1c0` (config), `ev:schema:2c09617a2486ba9d` (schema), `ev:sql_select:1986199cc3b77601` (sql_select), `ev:metrics:a983008bd7b88c8b` (metrics), `ev:lineage:1ce5a8086e7c9802` (lineage), `ev:sql_select:d1b0611d80571e80` (sql_select), `ev:run_history:328bc58d79f1813e` (run_history)
- Raw evidence is in `package.json` under `evidence[]`.

## Rejected causes

- `hyp-2` shipment ingestion loader code: A recent application/code change removed or bypassed duplicate handling in the shipment ingestion path, causing the insert to fail on existing shipment records. - rejected: The recent diff and history touch common/synthetic.py rather than shipment loading code, contradicting the predicted loader-code mechanism. (evidence: ev:git_diff:a4230a20ed4cb1aa, ev:git_history:ca4478ddcb1a6d90)

## Options

### opt-1 - escalate: Escalate to human review at the approval gate
- **Target:** `-` | `logistics-pipeline.human_approval_gate` | **Status:** NOT APPLIED (applied=False)
- **Why:** Escalate incident mon-ing_20261226t195957z_95adc8ac-job_failure to the owning team for human review before any remediation is approved; this state never applies changes.
- **Impacted (downstream lineage):** ops.data_quality_metrics, staging.stg_shipments, marts.daily_delivery_summary, ops.monitor_signals
- **Validation:** Have the owning team review the cited diagnosis evidence and confirm the root cause. | Record explicit human approval before applying any separately reviewed remediation.
- **Rollback:** No change is applied by an escalation, so no rollback is required.
- **If nothing is done:** Without escalation, no human decision is recorded and the incident at raw.shipments ingestion loader may remain unresolved.
- **Evidence IDs:** ev:logs:0517186f230abeca, ev:run_history:95c7b905c285097f, ev:sql_select:1986199cc3b77601, ev:metrics:a983008bd7b88c8b, ev:lineage:1ce5a8086e7c9802
- **Proposed diff (NOT APPLIED):**

```diff
NOT APPLIED
# No change proposed: escalate for human review.

```

## Risks

- opt-1: Escalation adds human review latency while the diagnosed condition may continue to affect the impacted components. (evidence: ev:logs:0517186f230abeca, ev:run_history:95c7b905c285097f, ev:sql_select:1986199cc3b77601, ev:lineage:1ce5a8086e7c9802)

## Trace link

- Trace ID: `trc-20261226T200001Z-60fce39c`
- Trace: `approval_packages/evaluation/duplicate_malformed_source/trace.jsonl` (`approval_packages/evaluation/duplicate_malformed_source/trace.jsonl`)

Gate: decisions are approve, reject, or send_back with a comment. Approve/reject only append to `approval_packages/decision_log.jsonl`; nothing is executed or applied.
