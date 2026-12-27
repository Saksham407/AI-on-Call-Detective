# Approval Package v1 - mon-2026-12-18-orbit_freight-express-shipment_volume

Schema `incident-approval-package` v1.0 | Package `pkg-practice-holiday_false_alarm` v1 | Hash `e9cb31a953c4107682b7759c159e4a433f51de5107cc018c8d042449dbb85f82`

## One-screen summary

- **What broke:** The observed low shipment volume for ORBIT_FREIGHT/express is expected holiday behavior: config/calendar.yaml declares 2026-12-18 as a Regional carrier holiday with lower expected volume. Source, staging, and mart counts reconcile and pipeline runs and quality checks are healthy, so no data or pipeline failure occurred.
- **Why:** Declared Regional carrier holiday reduces genuine pickup and sorting activity, producing a benign volume dip below the same-weekday baseline.; component: ORBIT_FREIGHT/express (delivery.shipment_volume)
- **What to change:** No change proposed; verdict is false_alarm. Continue monitoring with the cited evidence.
- **Confidence:** high (1.0) - 5 independent source type(s) cited: config, git_diff, logs, run_history, sql_select (evidence: ev:config:eddf9279ea22ee2c, ev:sql_select:1828cf53eebe0e88...

## Incident

- ID: mon-2026-12-18-orbit_freight-express-shipment_volume | Symptom: delivery.shipment_volume for ORBIT_FREIGHT/express on 2026-12-18 (Friday) was 1.0, compared with same-weekday baseline median 9.0 (delta -8.0, z -4.44).
- Services: logistics-pipeline | Assets: marts.daily_delivery_summary
- Severity: medium | Verdict: false_alarm | Domain: data_pipeline
- Window: 2026-12-18T00:00:00Z to 2026-12-23T08:10:00Z

## Timeline

- 2026-12-18T00:00:00Z [change] Declared Regional carrier holiday in config/calendar.yaml expects lower shipment volume. (evidence: ev:config:eddf9279ea22ee2c)
- 2026-12-18T00:00:00Z [failure] Failure: delivery.shipment_volume for ORBIT_FREIGHT/express on 2026-12-18 (Friday) was 1.0, compared with same-weekday baseline median 9.0 (delta -8.0, z -4.44). (evidence: ev:config:eddf9279ea22ee2c, ev:sql_select:1828cf53eebe0e88)
- 2026-12-18T00:00:00Z [detection] Detection: signal delivery.shipment_volume detected delivery.shipment_volume for ORBIT_FREIGHT/express on 2026-12-18 (Friday) was 1.0, compared with same-weekday baseline median 9.0 (delta -8.0, z -4.44).. (evidence: ev:metrics:392d15501a2d1dc5)

## Evidence

- `ev:run_history:ef2d30ad5626dcf2` (run_history), `ev:sql_select:20439675b781d02e` (sql_select), `ev:logs:3616429402f1ec37` (logs), `ev:git_history:cff7348e8a7b012d` (git_history), `ev:git_diff:7b52b348860df727` (git_diff), `ev:config:aefa6e847c1313d5` (config), `ev:schema:2c09617a2486ba9d` (schema), `ev:sql_select:ffeed9bd710b3be1` (sql_select), `ev:metrics:392d15501a2d1dc5` (metrics), `ev:sql_select:1828cf53eebe0e88` (sql_select), `ev:sql_select:5a6772f228dbc270` (sql_select), `ev:config:afd9c263e3e06fac` (config), `ev:config:eddf9279ea22ee2c` (config), `ev:lineage:e70cad435863ef9e` (lineage), `ev:sql_select:a4f39544bc0efac8` (sql_select)
- Raw evidence is in `package.json` under `evidence[]`.

## Rejected causes

- `hyp-2-source-regression` raw.scan_events / raw.shipments ingestion for ORBIT_FREIGHT/express: An upstream ingestion or source-data anomaly reduced raw shipment records for ORBIT_FREIGHT/express on 2026-12-18, which propagated to staging and mart. - rejected: No ingestion gap: error logs have 0 rows, the drop is consistent with a declared holiday, and counts reconcile across layers. (evidence: ev:logs:3616429402f1ec37, ev:config:eddf9279ea22ee2c, ev:sql_select:1828cf53eebe0e88)
- `hyp-3-pipeline-filter` logistics-pipeline transformation logic / marts.daily_delivery_summary: Transformation or business-rule filtering in logistics-pipeline incorrectly dropped ORBIT_FREIGHT/express records before the mart. - rejected: Raw, staging, and mart counts reconcile, and no relevant pipeline config change is shown in the diff. (evidence: ev:sql_select:1828cf53eebe0e88, ev:git_diff:7b52b348860df727)
- `hyp-4-baseline-miscalibration` delivery.shipment_volume monitoring baseline for ORBIT_FREIGHT/express: The monitoring baseline or threshold is miscalibrated for holiday/seasonal days, flagging a normal holiday dip as an anomaly. - rejected: The baseline deviation is explained by the declared holiday, and no recent baseline setting change was traced. (evidence: ev:config:eddf9279ea22ee2c, ev:run_history:ef2d30ad5626dcf2)

## Options

- No remediation options proposed.
## Risks

- None recorded.

## Trace link

- Trace ID: `trc-20261223T080213Z-da4a1c48`
- Trace: `approval_packages/practice/holiday_false_alarm/trace.jsonl` (`approval_packages/practice/holiday_false_alarm/trace.jsonl`)

Gate: decisions are approve, reject, or send_back with a comment. Approve/reject only append to `approval_packages/decision_log.jsonl`; nothing is executed or applied.
