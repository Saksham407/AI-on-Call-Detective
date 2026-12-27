# Approval Package v1 - mon-2026-12-18-nova_post-express-shipment_volume

Schema `incident-approval-package` v1.0 | Package `pkg-evaluation-holiday_false_alarm` v1 | Hash `cdcd749aafc5299fa4f1c09dd5210fddbd4731431b4bb5bf2a02ebaa5cb3ccc5`

## One-screen summary

- **What broke:** The NOVA_POST/express shipment_volume alert on 2026-12-18 is a false positive: the same-weekday baseline median 9.0 flagged the observed 1.0, but config/calendar.yaml marks 2026-12-18 as a Regional carrier holiday with 'Lower shipment volume is expected for this date.' Source volume reconciles across layers (2026-11-23..2026-12-20 rows=2111), runs/checks are healthy (failed_checks row_count 0), and no matching baseline-setting change was identified in git_diff/git_history or setting_history.
- **Why:** The monitor baseline compares the 2026-12-18 shipment volume against a same-weekday median without accounting for the configured regional carrier holiday and expected volume reduction.; component: ops.monitor_signals
- **What to change:** Option 1 (escalate): Escalate to human review at the approval gate -> logistics-pipeline.human_approval_gate [NOT APPLIED]
- **Confidence:** high (1.0) - 8 independent source type(s) cited: config, git_diff, git_history, lineage, logs, metrics, run_history, sql_select (evidence: ev:config:eddf9279ea22ee2c...

## Incident

- ID: mon-2026-12-18-nova_post-express-shipment_volume | Symptom: delivery.shipment_volume for NOVA_POST/express on 2026-12-18 (Friday) was 1.0, compared with same-weekday baseline median 9.0 (delta -8.0, z -4.44).
- Services: logistics-pipeline | Assets: marts.daily_delivery_summary
- Severity: medium | Verdict: false_alarm | Domain: infrastructure_config_change
- Window: 2026-12-18T00:00:00Z to 2026-12-26T20:10:00Z

## Timeline

- 2026-12-18T00:00:00Z [change] config/calendar.yaml marks 2026-12-18 as a Regional carrier holiday with lower shipment volume expected. (evidence: ev:config:eddf9279ea22ee2c)
- 2026-12-18T00:00:00Z [failure] Failure: delivery.shipment_volume for NOVA_POST/express on 2026-12-18 (Friday) was 1.0, compared with same-weekday baseline median 9.0 (delta -8.0, z -4.44). (evidence: ev:config:eddf9279ea22ee2c, ev:sql_select:ffeed9bd710b3be1)
- 2026-12-18T00:00:00Z [detection] Detection: signal delivery.shipment_volume detected delivery.shipment_volume for NOVA_POST/express on 2026-12-18 (Friday) was 1.0, compared with same-weekday baseline median 9.0 (delta -8.0, z -4.44).. (evidence: ev:metrics:b6f3a547b1cda2ab, ev:metrics:debb822ed0862bc4)

## Evidence

- `ev:run_history:799a3f77798c67ad` (run_history), `ev:sql_select:20439675b781d02e` (sql_select), `ev:logs:3616429402f1ec37` (logs), `ev:git_history:f26e1ce609847f62` (git_history), `ev:git_diff:47da7dee69fd31fc` (git_diff), `ev:config:aefa6e847c1313d5` (config), `ev:schema:2c09617a2486ba9d` (schema), `ev:sql_select:ffeed9bd710b3be1` (sql_select), `ev:metrics:b6f3a547b1cda2ab` (metrics), `ev:sql_select:cb473477d1030003` (sql_select), `ev:sql_select:8b7533d4e44a3db7` (sql_select), `ev:config:afd9c263e3e06fac` (config), `ev:config:eddf9279ea22ee2c` (config), `ev:lineage:1ce5a8086e7c9802` (lineage), `ev:metrics:debb822ed0862bc4` (metrics)
- Raw evidence is in `package.json` under `evidence[]`.

## Rejected causes

- `hyp-1` marts.daily_delivery_summary / delivery.shipment_volume: Genuine low shipment volume for NOVA_POST/express on 2026-12-18 reflects a real correctly-recorded business drop rather than a pipeline fault. - rejected: The date is a configured Regional carrier holiday with expected lower volume, and source volume reconciles across layers; no source-data anomaly is present. (evidence: ev:config:eddf9279ea22ee2c, ev:sql_select:ffeed9bd710b3be1, ev:lineage:1ce5a8086e7c9802)
- `hyp-3` raw.scan_events / staging.stg_scan_events → marts.daily_delivery_summary: An upstream ingestion or transformation defect caused the recorded 2026-12-18 volume to be undercounted. - rejected: Source volume reconciles across layers, failed_checks row_count is 0, error_logs row_count is 0, and runs are healthy. (evidence: ev:sql_select:ffeed9bd710b3be1, ev:lineage:1ce5a8086e7c9802, ev:sql_select:20439675b781d02e, ev:logs:3616429402f1ec37)
- `hyp-4` delivery.shipment_volume / NOVA_POST/express: No real incident occurred because the 2026-12-18 value is legitimate data variation within source coverage and the alert is a low-signal false positive. - rejected: The reduction is not merely ordinary Friday variation: it matches a configured Regional carrier holiday, while the supported monitor baseline issue explains the false alert. (evidence: ev:config:eddf9279ea22ee2c, ev:metrics:debb822ed0862bc4)

## Options

### opt-1 - escalate: Escalate to human review at the approval gate
- **Target:** `-` | `logistics-pipeline.human_approval_gate` | **Status:** NOT APPLIED (applied=False)
- **Why:** Escalate incident mon-2026-12-18-nova_post-express-shipment_volume to the owning team for human review before any remediation is approved; this state never applies changes.
- **Impacted (downstream lineage):** none
- **Validation:** Have the owning team review the cited diagnosis evidence and confirm the root cause. | Record explicit human approval before applying any separately reviewed remediation.
- **Rollback:** No change is applied by an escalation, so no rollback is required.
- **If nothing is done:** Without escalation, no human decision is recorded and the incident at ops.monitor_signals may remain unresolved.
- **Evidence IDs:** ev:config:eddf9279ea22ee2c, ev:sql_select:ffeed9bd710b3be1, ev:sql_select:20439675b781d02e, ev:metrics:debb822ed0862bc4, ev:run_history:799a3f77798c67ad, ev:lineage:1ce5a8086e7c9802, ev:git_diff:47da7dee69fd31fc, ev:git_history:f26e1ce609847f62, ev:metrics:b6f3a547b1cda2ab
- **Proposed diff (NOT APPLIED):**

```diff
NOT APPLIED
# No change proposed: escalate for human review.

```

## Risks

- opt-1: Escalation adds human review latency while the diagnosed condition may continue to affect the impacted components. (evidence: ev:config:eddf9279ea22ee2c, ev:sql_select:ffeed9bd710b3be1, ev:sql_select:20439675b781d02e, ev:metrics:debb822ed0862bc4, ev:run_history:799a3f77798c67ad, ev:lineage:1ce5a8086e7c9802, ev:git_diff:47da7dee69fd31fc, ev:git_history:f26e1ce609847f62)

## Trace link

- Trace ID: `trc-20261226T200528Z-0cc051a0`
- Trace: `approval_packages/evaluation/holiday_false_alarm/trace.jsonl` (`approval_packages/evaluation/holiday_false_alarm/trace.jsonl`)

Gate: decisions are approve, reject, or send_back with a comment. Approve/reject only append to `approval_packages/decision_log.jsonl`; nothing is executed or applied.
