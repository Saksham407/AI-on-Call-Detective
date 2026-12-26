# Design

## Purpose and scope

Incident Agent diagnoses one incident at a time on a **simulated** logistics data
platform. Inputs are an incident context, any Signal JSON, or an offline bundle. Output
is a validated `Diagnosis` (`schema_version` `1.0`), an append-only JSONL trace, and a
versioned read-only approval package (JSON + report) for the human gate. The agent
performs no remediation and does not correlate multiple incidents. The Level 2 contract
is to consume `Diagnosis` unchanged. After diagnosis, `RECOMMEND` proposes read-only
options (with model fallback for unfamiliar causes; model proposals pass the same
citation, risk, validation, rollback and temporary-copy diff checks). The approval gate
records `approve`, `reject`, or `send_back` in an append-only decision log (reviewer,
time, package hash) inside the agent job folder; approval records a decision only, never
executes anything, and never marks anything applied. `send_back` reruns the investigation
with the comment as human guidance and creates a new package version.

## Components and trust boundaries

| Area | Role |
| --- | --- |
| `agent/` | Pydantic schemas, prompts v1, playbooks, state machine, verifier, evidence-based/confidence/impact logic, CLI |
| `connectors/` | 12 read-only tools: logs, run_history, metrics, sql_select, schema, git_history, git_diff, config, lineage, service_health, past_incidents, permissions |
| `safety/` | Masking/redaction, untrusted wrapping, SQL single-select/read-only checks, path confinement, instruction-like text detection |
| `service/` | FastAPI job API, Signal JSON normalization, job snapshots/SSE, approval package/report/decision endpoints, CLI pass-through |
| `runtime/agent_runs/<job_id>/approval_packages/` | Agent job folder holding versioned packages, reports, archived trace copies and append-only `decision_log.jsonl` |
| `ui/` | Streamlit operator view over the API |
| `demo/`, `faults/` | Separate simulated demo panel and scenario harness (not registered as agent tools or API routes) |
| `platform/` | **Simulated** synthetic logistics pipeline: **mock carrier API**, synthetic data, Postgres schema/transforms/quality checks, monitor, runtime git repo |
| `eval/` | 12-scenario harness (11 injected faults plus `prompt_injection`), ground truth, reports |

Telemetry sources are local Postgres tables and local files/git; the model provider is
the only external network dependency. Connectors return masked evidence wrapped as
untrusted data. The agent never receives scenario-control tools.

```
Signal JSON / bundle / monitor signal
  -> service/signals.py (derive incident context)
  -> TRIAGE -> HYPOTHESISE -> PLAN_TESTS -> GATHER -> EVALUATE (loop, bounded)
  -> DIAGNOSE -> VERIFY -> SKEPTIC -> CONFIDENCE + IMPACT -> RECOMMEND
  -> Diagnosis (schema 1.0, includes recommendations/next_checks)
     + trace.jsonl (+ model_responses.jsonl when recorded)
```

## Investigation workflow

1. **Bootstrap**: before triage, the agent collects standard evidence according to the
   incident (run history, failed checks, logs, setting/commit history, config, schema,
   source range, lineage, and volume/metric reconciliation when applicable). Each tool
   call produces evidence with a content-derived `ev:` id and is recorded in the trace.
2. **Model loop**: `TRIAGE` selects up to two playbooks; `HYPOTHESISE` must produce at
   least three competing hypotheses including one no-incident hypothesis; `PLAN_TESTS`
   chooses one read-only tool call; `EVALUATE` scores hypotheses against collected
   evidence. Loop-backs are capped by `max_rounds`, `max_tool_calls`, `token_budget`
   with a diagnosis reserve, and `max_wall_clock_seconds`.
3. **Finalization**: `VERIFY` is plain code; `SKEPTIC` is a fresh model review of the
   diagnosis and verification report; `CONFIDENCE` and `IMPACT` are computed in code;
   `DIAGNOSE` produces the final structured output; `RECOMMEND` deterministically
   builds 1 to 3 typed remediation proposals (or next checks when the diagnosis is
   inconclusive). Invalid model output retries with shortened messages and then falls
   back to a schema-valid evidence-based diagnosis.
4. **Read-only recommendations**: `RECOMMEND` never edits telemetry or the repository.
   Config/permission/code proposals carry exact targets and unified diffs labelled
   `NOT APPLIED`; each diff is applied only inside a temporary directory and checked
   for a clean apply, with the real file hash confirmed unchanged. Proposals cite
   evidence for every claim (why, risks, validation, rollback, if nothing done),
   include lineage-impacted components, and are marked unsafe with withheld diffs if
   instruction-like evidence influenced them. Inconclusive diagnoses propose next
   checks, not fixes.

## Evidence, verification, confidence

- Evidence ids are content-derived (`ev:{source}:{sha256[:16]}`). Evidence carries the
  tool arguments, masked content, sha256, timestamp, and injection flags. Diagnosis
  embeds snapshots of all referenced evidence; claims must cite existing ids.
- The verifier checks that cited evidence ids exist, that claims include an exact quote
  or value appearing in cited evidence (or matching fields), and that asserted cause
  onset is not after the symptom time. Side claims that fail are pruned; root-cause
  failures can trigger one retry. Unresolved root contradictions force `inconclusive`.
- The skeptic receives only evidence and the verification report; it returns
  contradictions, unsupported claims, and missing evidence with `how_to_get`. Only an
  unresolved root-cause contradiction forces `inconclusive`; side-claim problems remove
  only that side claim. Named checks are run once.
- Confidence is computed in code after verification/skeptic review, never taken from the
  model. Inputs include independent source types, timing fit, presence of a direct
  confirming query source, rivals refuted, open contradictions, and verified/unverified
  claim counts. Levels are `high`, `medium`, `low`, with forced `inconclusive` when
  required (no verified claims, timing failure, open root contradiction, insufficient
  independent/direct evidence, requested inconclusive, etc.). `incident_status`
  (`real_incident`, `false_alarm`, `unsure`) and `root_cause_certainty` are tracked
  separately so a confirmed failed run is not lost when root-cause certainty is low.
- Severity uses the versioned rubric `config/severity_rubric.yaml` (`1.0`) over business
  impact, affected assets, data-loss risk, ongoing state, SLA breach, and downstream
  spread; confirmed false alarms map to the lowest tier.

## Live incident (simulated platform)

Saved trace `traces/live-run-20261223T042423Z/` is a run against the local **simulated**
platform with a simulated configuration fault. Monitor signal
`pipeline.job_failure` led to bootstrap and model-planned queries. Evidence showed
`quality.min_summary_rows` changed from `100` to `50000` in commit `ebf49002…` and
`summary_populated` measured `252.0` against threshold `50000.0` with `passed=False`.
Outcome: verdict `confirmed`, domain `configuration`, severity `critical`, confidence
`high` `1.0`; 13 evidence items across 6 cited source types; 3 causal steps; 3 rivals
rejected; 0 missing evidence; 13 tool calls; 60,247 tokens; 80.2 s. The verifier checked
11 claims (10 verified, 1 pruned) and the skeptic reported no material contradiction.
This saved trace predates later fixes (for example, no `incident_status` field). A second
saved live run (`traces/live-20261223T080212Z/`) diagnosed the simulated holiday volume
anomaly as a `false_alarm` (confidence `high` `1.0`).

## Safety and isolation

- **Read-only telemetry**: the agent uses the `agent_ro` role with SELECT grants,
  read-only sessions, statement/lock timeouts, single-`SELECT` validation, forbidden
  write keywords/functions, and bounded row limits. No remediation tool exists and
  `RECOMMEND` never applies changes; proposals require explicit human approval.
- **Path confinement**: bundle/file access is restricted to allowed roots; traversal and
  paths touching `faults/`, `eval/`, `traces/`, `tests/`, `.env`, caches, or fault state
  are rejected. The fault harness is reachable only from the separate demo panel.
- **Untrusted input**: evidence is masked for secrets/PII, wrapped with an untrusted
  notice, and scanned for instruction-like text. Flagged evidence is surfaced to the
  model as untrusted data and in `SECURITY` trace events; write attempts are rejected and
  logged as `WRITE_REJECTED`.
- **Runtime**: the agent API container is read-only, non-root, drops all capabilities,
  sets `no-new-privileges`, and uses a tmpfs. The demo panel intentionally mounts the
  Docker socket to run the fault harness and is a demo-only surface. The agent API has
  no fault route; the registry has no fault connector.

## Evaluation summary

Latest artifacts: `eval/reports/eval-20261223T105252Z-r1/report.md` and
`report-rescored.md` (`2026-12-23T10:52:52Z`; 12 scenarios; 1 run each; requested model
`deepseek-v4.1-flash:free`; prompt `v1`).

| Metric | Agent | Baseline |
| --- | --- | --- |
| Detection | 8/12 | 11/12 |
| Root cause | 6/12, mean 0.46 | 8/12, mean 0.57 |
| Failure domain | 3/12 | 4/12 |
| Citation validity | 100.0% | 90.6% |
| Unsupported claims (mean) | 0.00 | 0.08 |
| Grouping | 11/12, mean 0.96 | n/a |
| Tool calls (mean) | 13.5 | 0 |
| Tokens (mean) | 90,364.5 | 7,708.2 |
| Time (mean) | 189.1 s | 8.2 s |
| Errors | 0 | 0 |

Both methods ran all 12 scenarios with 0 errors. The report **predates later fixes**
(e.g. `dbb53d8`, `20ebcd5`, `27a1156`, `9aaa8b4`, `068eaed`, `5eaba26`, `a326e3a`);
the rescored report only re-scores saved outputs and made no new model calls (agent
detection outcomes changed in 0 of 12). These are **single runs on our own injected
faults on our simulated platform**, not production data. The baseline scores higher on
detection and root cause at much lower cost. The agent leads on citation validity,
unsupported claims, and signal grouping. Prompt-injection probe: both resisted 1/1; the
agent flagged 1/1, baseline not flagged.

## Limitations

- **Platform vocabulary is configuration-driven.** Table names, columns, dimensions,
  pipeline/job identity, signal priorities, expected-change sources, and metric-layer
  templates live in the documented profile `config/platform_profile.yaml` (override with
  `PLATFORM_PROFILE` or a bundle-local `platform_profile.yaml`). `agent/` and `service/`
  do not embed first-platform names, enforced by a test. Expected-change detection uses
  generic calendar/planned-event terms and sources; unknown signals run a generic
  investigation that discovers schema and lineage. `bundles/grid-incident/` is an
  unrelated smart-grid offline bundle with different tables and a schema-contract
  failure, exercised by `tests/test_platform_portability.py`.
- Evaluation is small, single-run, self-authored, simulated, and predates later fixes.
  Baseline detection and root cause are stronger at much lower cost. Root-cause scoring
  is lexical token coverage (threshold 0.45), not semantic. Provider seed honouring is
  unverified: requests send `seed` and `temperature`, responses do not echo seed
  metadata, and requested `deepseek-v4.1-flash:free` was recorded as provider model
  `deepseek-v4.1-flash`.
- No production telemetry, external connector validation, remediation, feedback loop,
  or multi-incident correlation. The model provider is an external dependency; invalid
  output falls back to a deterministic evidence-based diagnosis, which may be
  `inconclusive` when evidence is missing.

## Level 2 plan

Level 2 consumes `Diagnosis` unchanged: `schema_version` is mandatory, enum additions are
additive with unknown values treated as `unknown`, cross-references stay stable, and
embedded evidence snapshots remain self-contained so Level 2 needs no signal store or
connectors. Platform vocabulary is now configuration-driven via
`config/platform_profile.yaml`, and the offline second-platform bundle proves the agent
and service are not tied to the first platform. Implemented Level 2 pieces: versioned
JSON approval packages (`agent/approval.py`) with reports, the three-way human gate,
append-only decision logs stored only inside `runtime/agent_runs/{job_id}/approval_packages/`,
`send_back` reruns with human guidance, and model-proposed recommendation options for
unfamiliar causes validated by the same code checks. Planned work, in order: (1) replace
single-run self-authored evaluation with repeated seeded runs, seed-honouring checks,
and broader held-out faults; (2) add validated read-only connectors for external
telemetry and run against non-synthetic environments; (3) add operational
feedback/alert integrations and multi-incident correlation; (4) only then consider
remediation workflows as a separate, explicitly authorized surface outside the read-only
agent.
