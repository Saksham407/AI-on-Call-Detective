# Approval package: Holiday false alarm: delivery.shipment_volume drop

**Status: Level 1: diagnosis only, pending human review.**
**Remediation: not implemented.** This package performs no remediation and is for human review only.

## One-screen summary

- Incident type: `holiday_false_alarm`
- Incident ID: `mon-2026-12-18-orbit_freight-express-shipment_volume`
- Source run: `traces/live-20261223T080212Z/` (latest saved real diagnosis for this incident type)
- Generated: `2026-12-23T08:04:24.228621Z`
- Trace ID: `trc-20261223T080213Z-da4a1c48`
- Symptom: delivery.shipment_volume for ORBIT_FREIGHT/express on 2026-12-18 (Friday) was 1.0, compared with same-weekday baseline median 9.0 (delta -8.0, z -4.44).
- Verdict: **false_alarm**
- Confidence: **high** (score `1.0`)
- Severity: `info`
- Failure domain: `data_pipeline`

## Root cause

- Component: ORBIT_FREIGHT/express (delivery.shipment_volume)
- Trigger: Declared holiday in config/calendar.yaml for 2026-12-18
- Mechanism: Declared Regional carrier holiday reduces genuine pickup and sorting activity, producing a benign volume dip below the same-weekday baseline.
- Summary: The observed low shipment volume for ORBIT_FREIGHT/express is expected holiday behavior: config/calendar.yaml declares 2026-12-18 as a Regional carrier holiday with lower expected volume. Source, staging, and mart counts reconcile and pipeline runs and quality checks are healthy, so no data or pipeline failure occurred.
- Evidence quote: Lower shipment volume is expected for this date.

## Confidence

Level `high`, score `1.0`.

- 5 independent source type(s) cited: config, git_diff, logs, run_history, sql_select (evidence: ev:config:eddf9279ea22ee2c, ev:sql_select:1828cf53eebe0e88, ev:run_history:ef2d30ad5626dcf2, ev:sql_select:5a6772f228dbc270, ev:sql_select:a4f39544bc0efac8).
- No incident: no causal timing assertion is required.
- Direct confirming query evidence is present (ev:config:eddf9279ea22ee2c, ev:sql_select:1828cf53eebe0e88, ev:run_history:ef2d30ad5626dcf2, ev:sql_select:5a6772f228dbc270, ev:logs:3616429402f1ec37).
- Rivals refuted: 3/3 competing hypotheses rejected (ev:logs:3616429402f1ec37, ev:config:eddf9279ea22ee2c, ev:sql_select:1828cf53eebe0e88, ev:git_diff:7b52b348860df727, ev:run_history:ef2d30ad5626dcf2).
- Unresolved root-cause contradictions: 0 after verifier and skeptic review.
- False alarm guard passed: layer counts reconcile, latest runs and quality checks are healthy, and cited evidence explains the expected volume change.

## Evidence

15 evidence items in `traces/live-20261223T080212Z/diagnosis.json` (masked snapshots embedded there).

- `ev:run_history:ef2d30ad5626dcf2` - source `run_history`, timestamp `2026-12-23T08:02:13.234Z` (cited in root cause)
- `ev:sql_select:20439675b781d02e` - source `sql_select`, timestamp `2026-12-23T08:02:13.253Z`
- `ev:logs:3616429402f1ec37` - source `logs`, timestamp `2026-12-23T08:02:13.271Z`
- `ev:git_history:cff7348e8a7b012d` - source `git_history`, timestamp `2026-12-23T08:02:13.308Z`
- `ev:git_diff:7b52b348860df727` - source `git_diff`, timestamp `2026-12-23T08:02:13.382Z`
- `ev:config:aefa6e847c1313d5` - source `config`, timestamp `2026-12-23T08:02:13.395Z`
- `ev:schema:2c09617a2486ba9d` - source `schema`, timestamp `2026-12-23T08:02:13.509Z`
- `ev:sql_select:ffeed9bd710b3be1` - source `sql_select`, timestamp `2026-12-23T08:02:13.531Z`
- `ev:metrics:392d15501a2d1dc5` - source `metrics`, timestamp `2026-12-23T08:02:13.570Z`
- `ev:sql_select:1828cf53eebe0e88` - source `sql_select`, timestamp `2026-12-23T08:02:13.654Z` (cited in root cause)
- `ev:sql_select:5a6772f228dbc270` - source `sql_select`, timestamp `2026-12-23T08:02:13.687Z` (cited in root cause)
- `ev:config:afd9c263e3e06fac` - source `config`, timestamp `2026-12-23T08:02:13.693Z`
- `ev:config:eddf9279ea22ee2c` - source `config`, timestamp `2026-12-23T08:02:13.698Z` (cited in root cause)
- `ev:lineage:e70cad435863ef9e` - source `lineage`, timestamp `2026-12-23T08:02:57.741Z`
- `ev:sql_select:a4f39544bc0efac8` - source `sql_select`, timestamp `2026-12-23T08:02:57.794Z`

## Missing evidence

- None reported in the diagnosis.

## Trace path

- `traces/live-20261223T080212Z/trace.jsonl`
- Diagnosis: `traces/live-20261223T080212Z/diagnosis.json`
- Incident: `traces/live-20261223T080212Z/incident.json`
- Model responses: `traces/live-20261223T080212Z/model_responses.jsonl`
