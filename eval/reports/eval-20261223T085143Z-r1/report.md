# Incident Diagnosis Evaluation

- Generated: 2026-12-23T08:51:43.508758Z
- Runs per scenario: 1
- Model: deepseek-v4.1-flash:free
- Prompt version: v1
- Scenarios: 1

## Results

| Scenario         | Method   | Detect | RootCause | Domain | Citation | Unsup | Grouping  | Tools | Tokens | Time(s) | Status          |
| ---------------- | -------- | ------ | --------- | ------ | -------- | ----- | --------- | ----- | ------ | ------- | --------------- |
| bad_config_value | agent    | PASS   | PASS 0.83 | PASS   | 100.0%   | 0.00  | FAIL 1.00 | 14    | 63364  | 102.1   | ok              |
| bad_config_value | baseline | PASS   | FAIL 0.42 | FAIL   | 85.7%    | 0.00  | n/a       | 0     | 9041   | 5.0     | ok              |
| OVERALL          | agent    | PASS   | PASS 0.83 | PASS   | 100.0%   | 0.00  | FAIL 1.00 | 14    | 63364  | 102.1   | runs=1 errors=0 |
| OVERALL          | baseline | PASS   | FAIL 0.42 | FAIL   | 85.7%    | 0.00  | n/a       | 0     | 9041   | 5.0     | runs=1 errors=0 |

## Harness and failure notes

- None.

## Scenario details

### bad_config_value
- Expected verdict class: `confirmed_incident`; failure domain: `configuration`
- Monitor signals: delivery.shipment_volume, pipeline.data_quality_failures, pipeline.job_failure
- agent: verdict=`confirmed`, domain=`infrastructure_config_change`, root_cause=`quality.min_summary_rows in config/pipeline.yaml was raised from 100 to 50000, so the summary_populated check compared a measured value of 252.0 against threshold 50000.0 and failed. The ingestion job then failed with critical data quality failures: summary_populated, while the bounded source range supports the observed summary rather than an execution error. | config/pipeline.yaml quality.min_sum`
- baseline: verdict=`confirmed`, domain=`data_quality`, root_cause=`The ingestion run ing-20261223T085256Z-95f22069 failed because a critical data quality check, summary_populated, evaluated as false after the raw->staging->marts transforms completed, causing the job to abort with a RuntimeError. The transforms log reports summary_rows 252, yet the quality check reports summary_populated false, indicating the mart summary table population was not confirmed as expe`

## Scoring notes

- Detection accuracy: confirmed/probable count as confirmed incident; no_incident/false_alarm count as false alarm; inconclusive is a miss.
- Root cause match: significant-token coverage of the ground-truth root cause at threshold 0.45; score is also reported.
- Failure domain: ground-truth aliases normalized through the `FailureDomain` enum; `none` is satisfied by a false-alarm/no-incident verdict.
- Citation validity: fraction of cited evidence ids that resolve in embedded evidence (baseline: fraction of citations whose quote appears in the masked dump).
- Unsupported claims: diagnosis claims without supporting cited evidence or verified quote; baseline root-cause claim without valid quoted support.
- Signal grouping: fraction of expected/actual monitor signal names covered by agent `signal_groups` and presence of at least one group.
- Baseline: one model call on incident context plus a secret/PII-masked raw log dump; no tools or retries.
