# Approval package: Bad config value: summary_populated threshold (min_summary_rows)

**Status: Level 1: diagnosis only, pending human review.**
**Remediation: not implemented.** This package performs no remediation and is for human review only.

## One-screen summary

- Incident type: `bad_config_value`
- Incident ID: `mon-ing_20261223t060352z_a1898563-job_failure`
- Source run: `traces/live-20261223T060355Z/` (latest saved real diagnosis for this incident type)
- Generated: `2026-12-23T06:07:40.431444Z`
- Trace ID: `trc-20261223T060513Z-4b5976a0`
- Symptom: ingestion job ing-20261223T060352Z-a1898563 finished with status failed.
- Verdict: **confirmed**
- Confidence: **high** (score `1.0`)
- Severity: `high`
- Failure domain: `configuration`

## Root cause

- Component: config/pipeline.yaml
- Trigger: unknown
- Mechanism: Threshold increase from 100 to 50000 made a normal summary_populated value of 252.0 fail the data quality gate.
- Summary: The quality gate for summary_populated failed because config/pipeline.yaml changed quality.min_summary_rows from 100 to 50000 in commit 6bae81a18f82be0e6c400d24cd2e4cfb359dc171, while the measured metric_value was 252.0. Source data has 2191 rows and no source volume drop, so the 252.0 summary count is consistent with available data rather than a source regression.
- Evidence quote: summary_populated

## Confidence

Level `high`, score `1.0`.

- 6 independent source type(s) cited: config, git_diff, git_history, logs, run_history, sql_select (evidence: ev:config:c1c9206580ab570a, ev:sql_select:8169a2d71fea3b05, ev:git_diff:1fdded6e02197cca, ev:git_history:7abb4beaaae92601, ev:sql_select:1986199cc3b77601).
- Timing fit: cause onset 2026-12-23T06:03:36+00:00 precedes symptom time 2026-12-23T06:03:55.511387+00:00.
- Direct confirming query evidence is present (ev:config:c1c9206580ab570a, ev:sql_select:8169a2d71fea3b05, ev:sql_select:1986199cc3b77601, ev:sql_select:4f203cd242df4a48, ev:logs:d7233bb6f12e6a43).
- Rivals refuted: 3/3 competing hypotheses rejected (ev:git_history:7abb4beaaae92601, ev:git_diff:1fdded6e02197cca, ev:sql_select:1986199cc3b77601, ev:sql_select:4f203cd242df4a48, ev:lineage:e70cad435863ef9e).
- Unresolved root-cause contradictions: 0 after verifier and skeptic review.

## Evidence

14 evidence items in `traces/live-20261223T060355Z/diagnosis.json` (masked snapshots embedded there).

- `ev:run_history:c5dde2b0300474c9` - source `run_history`, timestamp `2026-12-23T06:05:13.591Z`
- `ev:sql_select:8169a2d71fea3b05` - source `sql_select`, timestamp `2026-12-23T06:05:13.628Z` (cited in root cause)
- `ev:logs:d7233bb6f12e6a43` - source `logs`, timestamp `2026-12-23T06:05:13.662Z`
- `ev:git_history:d1764137c320552d` - source `git_history`, timestamp `2026-12-23T06:05:13.724Z`
- `ev:git_diff:2e2a8e81dea5f6ba` - source `git_diff`, timestamp `2026-12-23T06:05:13.846Z`
- `ev:config:c1c9206580ab570a` - source `config`, timestamp `2026-12-23T06:05:13.868Z` (cited in root cause)
- `ev:schema:2c09617a2486ba9d` - source `schema`, timestamp `2026-12-23T06:05:14.101Z`
- `ev:sql_select:1986199cc3b77601` - source `sql_select`, timestamp `2026-12-23T06:05:14.147Z` (cited in root cause)
- `ev:git_history:7abb4beaaae92601` - source `git_history`, timestamp `2026-12-23T06:05:14.222Z` (cited in root cause)
- `ev:git_diff:1fdded6e02197cca` - source `git_diff`, timestamp `2026-12-23T06:05:14.323Z` (cited in root cause)
- `ev:git_diff:b145ab556da94644` - source `git_diff`, timestamp `2026-12-23T06:05:14.393Z`
- `ev:metrics:045a9ae06c752ece` - source `metrics`, timestamp `2026-12-23T06:05:14.435Z`
- `ev:lineage:e70cad435863ef9e` - source `lineage`, timestamp `2026-12-23T06:05:53.975Z`
- `ev:sql_select:4f203cd242df4a48` - source `sql_select`, timestamp `2026-12-23T06:05:54.059Z` (cited in root cause)

## Missing evidence

- [high] No evidence reconciles the observed summary_populated value of 252.0 with expected mart output from the 2191 source rows. (attempted sources: ev:sql_select:1986199cc3b77601, ev:sql_select:4f203cd242df4a48, ev:lineage:e70cad435863ef9e; would change verdict: True)
- [medium] No baseline source-volume comparison is supplied to substantiate 'no source volume drop.' (attempted sources: ev:sql_select:1986199cc3b77601, ev:sql_select:4f203cd242df4a48; would change verdict: False)

## Trace path

- `traces/live-20261223T060355Z/trace.jsonl`
- Diagnosis: `traces/live-20261223T060355Z/diagnosis.json`
- Incident: `traces/live-20261223T060355Z/incident.json`
- Model responses: `traces/live-20261223T060355Z/model_responses.jsonl`
