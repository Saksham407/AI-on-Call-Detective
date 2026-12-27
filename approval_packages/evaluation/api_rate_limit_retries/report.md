# Approval Package v1 - mon-ing_20261226t195207z_d2c79aac-retry_events

Schema `incident-approval-package` v1.0 | Package `pkg-evaluation-api_rate_limit_retries` v1 | Hash `060e546917ea6bae336fd93e1c46e923442634a8f37168d9b6bb3b298be3c1ae`

## One-screen summary

- **What broke:** Carrier API returned HTTP 429 throttling responses during ingestion run ing-20261226T195207Z-d2c79aac, causing 3 retry events logged as warnings. Retries succeeded within configured max_retries=3, and the run completed successfully with no failed checks or error logs.
- **Why:** Carrier API returned HTTP 429 throttling responses; ingestion client retried after backoff.; component: carrier_api
- **What to change:** Option 1 (escalate): Escalate to human review at the approval gate -> logistics-pipeline.human_approval_gate [NOT APPLIED]
- **Confidence:** high (1.0) - 6 independent source type(s) cited: config, git_diff, git_history, logs, run_history, sql_select (evidence: ev:logs:88ecdaa412ab86ec, ev:run_history:375bf5b0c5880a23...

## Incident

- ID: mon-ing_20261226t195207z_d2c79aac-retry_events | Symptom: ingestion run ing-20261226T195207Z-d2c79aac recorded 3 carrier API retry events.
- Services: logistics-pipeline | Assets: ops.pipeline_logs, ops.pipeline_runs
- Severity: medium | Verdict: confirmed | Domain: api_rate_limit_dependency
- Window: 2026-12-26T19:50:00Z to 2026-12-26T20:00:00Z

## Timeline

- 2026-12-26T19:52:07.840239Z [change] Ingestion run ing-20261226T195207Z-d2c79aac started. (evidence: ev:run_history:375bf5b0c5880a23)
- 2026-12-26T19:50:00Z [failure] Failure: ingestion run ing-20261226T195207Z-d2c79aac recorded 3 carrier API retry events. (evidence: ev:logs:88ecdaa412ab86ec, ev:run_history:375bf5b0c5880a23)
- 2026-12-26T19:52:14.021893Z [detection] Detection: signal pipeline.api_retry_events detected ingestion run ing-20261226T195207Z-d2c79aac recorded 3 carrier API retry events.. (evidence: ev:metrics:4ec51ada2f4dc7c2)

## Evidence

- `ev:run_history:375bf5b0c5880a23` (run_history), `ev:sql_select:20439675b781d02e` (sql_select), `ev:logs:3616429402f1ec37` (logs), `ev:logs:3904e1bfa5725653` (logs), `ev:git_history:a27790c7175e200e` (git_history), `ev:git_diff:a3b5b22d8f86cac0` (git_diff), `ev:config:3cab78d4d38eb1c0` (config), `ev:schema:2c09617a2486ba9d` (schema), `ev:sql_select:1986199cc3b77601` (sql_select), `ev:metrics:4ec51ada2f4dc7c2` (metrics), `ev:lineage:1ce5a8086e7c9802` (lineage), `ev:logs:88ecdaa412ab86ec` (logs)
- Raw evidence is in `package.json` under `evidence[]`.

## Rejected causes

- `hyp-2` carrier_api: The carrier API was transiently slow, unavailable, or returning server errors, causing 3 retry events. - rejected: Logs attribute the retries to 429 throttling, not timeouts or 5xx server errors. (evidence: ev:logs:88ecdaa412ab86ec)
- `hyp-3` logistics-pipeline: Carrier API client configuration such as timeout, retry count, or endpoint is misconfigured or recently changed, causing unnecessary retries. - rejected: Config shows max_retries=3 and timeout_seconds=10, while supplied git evidence shows no relevant retry, timeout, or endpoint change. (evidence: ev:config:3cab78d4d38eb1c0, ev:git_diff:a3b5b22d8f86cac0, ev:git_history:a27790c7175e200e)
- `hyp-4` logistics-pipeline: No real incident occurred: the 3 retry events are normal transient retries within the configured retry budget and did not affect the successful ingestion. - rejected: The 429 throttling retry logs directly contradict treating the event as purely normal transient behavior with no incident. (evidence: ev:logs:88ecdaa412ab86ec)

## Options

### opt-1 - escalate: Escalate to human review at the approval gate
- **Target:** `-` | `logistics-pipeline.human_approval_gate` | **Status:** NOT APPLIED (applied=False)
- **Why:** Escalate incident mon-ing_20261226t195207z_d2c79aac-retry_events to the owning team for human review before any remediation is approved; this state never applies changes.
- **Impacted (downstream lineage):** none
- **Validation:** Have the owning team review the cited diagnosis evidence and confirm the root cause. | Record explicit human approval before applying any separately reviewed remediation.
- **Rollback:** No change is applied by an escalation, so no rollback is required.
- **If nothing is done:** Without escalation, no human decision is recorded and the incident at carrier_api may remain unresolved.
- **Evidence IDs:** ev:logs:88ecdaa412ab86ec, ev:run_history:375bf5b0c5880a23, ev:config:3cab78d4d38eb1c0, ev:metrics:4ec51ada2f4dc7c2, ev:lineage:1ce5a8086e7c9802
- **Proposed diff (NOT APPLIED):**

```diff
NOT APPLIED
# No change proposed: escalate for human review.

```

## Risks

- opt-1: Escalation adds human review latency while the diagnosed condition may continue to affect the impacted components. (evidence: ev:logs:88ecdaa412ab86ec, ev:run_history:375bf5b0c5880a23, ev:config:3cab78d4d38eb1c0, ev:lineage:1ce5a8086e7c9802)

## Trace link

- Trace ID: `trc-20261226T195221Z-e62e544f`
- Trace: `approval_packages/evaluation/api_rate_limit_retries/trace.jsonl` (`approval_packages/evaluation/api_rate_limit_retries/trace.jsonl`)

Gate: decisions are approve, reject, or send_back with a comment. Approve/reject only append to `approval_packages/decision_log.jsonl`; nothing is executed or applied.
