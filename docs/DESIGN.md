# Design

## Purpose and scope

Incident Agent diagnoses one incident at a time on a **simulated** logistics data
platform. Inputs are an incident context, any Signal JSON, or an offline bundle. Output
is a validated `Diagnosis` (`schema_version` `1.0`), an append-only JSONL trace, and a
versioned read-only approval package (JSON + readable report) for the human gate. The
agent never applies changes, never marks an option applied, and does not correlate
multiple incidents. `RECOMMEND` proposes 1 to 3 read-only options (or next checks when
inconclusive); model-proposed options for unfamiliar causes pass the same citation,
risk, validation, rollback and temporary-copy diff checks. The approval gate records
`approve`, `reject`, or `send_back` in an append-only decision log inside the agent job
folder; `send_back` requires a comment, reruns with the comment as human guidance, and
creates a new package version. The Level 2 contract is to consume `Diagnosis` unchanged.

## Components and trust boundaries

| Area | Role |
| --- | --- |
| `agent/` | Pydantic schemas, prompts `v2` (`v1` retained), 10 playbooks + failure-domain catalog, state machine, verifier, confidence/impact logic, recommender, approval package builder, CLI |
| `connectors/` | 12 read-only tools: logs, run_history, metrics, sql_select, schema, git_history, git_diff, config, lineage, service_health, past_incidents, permissions |
| `safety/` | Secret/PII masking and redaction, untrusted wrapping, single-select/read-only SQL checks, path confinement, instruction-like text detection |
| `service/` | FastAPI job API, Signal JSON normalization, job snapshots/SSE, approval package/report/decision endpoints, CLI pass-through |
| `runtime/agent_runs/<job_id>/approval_packages/` | Agent job folder with versioned packages `vN/`, reports, archived trace copies, and append-only `decision_log.jsonl` |
| `ui/` | Plain HTML/CSS/JS incident console on port 8501 (`ui/console_server.py`, `ui/replay_store.py`); stdlib only; saved-job replay labelled Replay; legacy Streamlit `ui/app.py` kept but not started |
| `demo/`, `faults/` | Separate **simulated** fault lab on port 8502 (`demo/panel_server.py`) and fault harness; not registered as agent tools or API routes; loopback-only and isolated on a lab Docker network |
| `platform/` | **Simulated** synthetic logistics pipeline: mock carrier API, synthetic data, Postgres schema/transforms/quality checks, monitor, runtime git repo |
| `eval/` | 12-scenario harness (11 injected faults plus a prompt-injection probe), expected labels, reports |
| `approval_packages/` | Agent-built packages from real saved runs (3 practice + 10 valid evaluation), each with `package.json`, `report.md`, `trace.jsonl`; index in `approval_packages/README.md` |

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
     + approval package vN (JSON + report)
```

## Investigation workflow

1. **Bootstrap**: before triage, the agent collects standard evidence according to the
   incident (run history, failed checks, logs, setting/commit history, config, schema,
   source range, lineage, and volume/metric reconciliation when applicable). Each tool
   call produces evidence with a content-derived `ev:` id and is captured in the trace.
2. **Model loop**: `TRIAGE` selects up to two playbooks; `HYPOTHESISE` produces at least
   three competing hypotheses including a no-incident hypothesis; `PLAN_TESTS` chooses
   one read-only tool call; `EVALUATE` scores hypotheses against collected evidence.
   Loop-backs are capped by `max_rounds`, `max_tool_calls`, `token_budget` with a
   diagnosis reserve, and `max_wall_clock_seconds`.
3. **Finalization**: `VERIFY` is plain code; `SKEPTIC` is a fresh model review of the
   diagnosis and verification report; `CONFIDENCE` and `IMPACT` are computed in code;
   `DIAGNOSE` produces the final structured output; `RECOMMEND` builds 1 to 3 typed
   read-only proposals (or next checks if inconclusive). Invalid model output retries
   with shortened messages and then falls back to a schema-valid evidence-based
   diagnosis. A failed run is still a real incident; missing records or weak evidence
   means inconclusive with missing evidence listed.
4. **Read-only recommendations**: `RECOMMEND` never edits telemetry or the repository.
   Config/permission/code proposals carry exact targets and unified diffs labelled
   `NOT APPLIED`; each diff is applied only inside a temporary directory and checked for
   a clean apply, with the real file hash confirmed unchanged. Proposals cite evidence
   for every claim, include downstream lineage impact, and are marked unsafe with
   withheld diffs if instruction-like evidence influenced them.
5. **Approval gate**: service jobs build `approval_packages/v1/` after diagnosis;
   `approve`/`reject` append only to `decision_log.jsonl` (reviewer, time, package
   hash); `send_back` reruns with guidance and creates `v2/` chained by previous version
   and hash. Nothing is executed or applied.

## Evidence, verification, confidence

- Evidence ids are content-derived (`ev:{source}:{sha256[:16]}`). Evidence carries tool
  arguments, masked content, sha256, timestamp, and injection flags. Diagnosis embeds
  snapshots of all referenced evidence; every root-cause and causal claim cites existing
  ids retrieved in this run.
- The verifier checks cited ids exist, claims include an exact quote or value appearing
  in cited evidence (or matching fields), and asserted cause onset is not after symptom
  time. Side claims that fail are pruned; root-cause failures can trigger one retry.
  Unresolved root contradictions force `inconclusive`.
- The skeptic receives only evidence and the verification report; it returns
  contradictions, unsupported claims, and missing evidence with `how_to_get`. Named
  checks are run once. Only an unresolved root-cause contradiction forces `inconclusive`.
- Confidence is computed in code after verification/skeptic review, never taken from the
  model. Inputs include independent source types, timing fit, presence of a direct
  confirming query source, rivals refuted, open contradictions, and verified/unverified
  claim counts. Levels are `high`, `medium`, `low`, with forced `inconclusive` when
  required. `incident_status` (`real_incident`, `false_alarm`, `unsure`) and
  `root_cause_certainty` are tracked separately. Severity uses versioned rubric
  `config/severity_rubric.yaml` (`1.0`).
- `confirmed` requires direct mechanism evidence and refuted rivals; otherwise the
  verdict is downgraded to `probable`. No-model runs never confirm.

## Console and fault lab

- **Console (8501)**: plain HTML Map / Diagram stage, slim incident rail, floating
  verdict card (what broke, why, what to change, confidence as High/Medium/Low), node
  side sheets, bottom trace timeline, clearly labelled Replay investigation, and Fix and
  decide sheet with diff, risks, validation, rollback and Approve / Reject / Send back.
  Log, commit and model text is rendered with `textContent` only. Saved-job replay
  markers and an isolated replay decision log are used when live jobs are unavailable.
  **Limit:** the console may need a manual page refresh after a job finishes to show the
  final summary or approval package.
- **Fault lab (8502)**: simulated test lab with a persistent note and Simulated badges;
  pipeline diagram, health, 11 faults grouped by class, Inject confirmation, Reset, live
  progress, and a link to the new signal in the console. It runs `faults/cli.py` as a
  separate process, is published on host loopback only, and cannot be reached from the
  agent container by service name, gateway, or `host.docker.internal`.

## Saved runs and approval packages

- Practice saved runs under `traces/` cover 3 incident types: the bad configuration
  threshold (`traces/live-20261223T060355Z/`, `confirmed`, `high`), the holiday volume
  false alarm (`traces/live-20261223T080212Z/`, `false_alarm`, `high`), and the revoked
  database permission (`traces/live-run-20261223T031303Z/`, `probable`, `medium`). Their
  packages are diagnosis-only (no options) because those saved traces predate
  `RECOMMEND`.
- Evaluation saved runs from `eval/reports/eval-20261226T194022Z-r1/scenarios/<name>/run-1/`
  produce 10 valid packages: API rate-limit retries, bad configuration threshold,
  duplicate/malformed source, managed storage/queue degradation, holiday volume false
  alarm, ingestion code defect, mid-run job crash, prompt injection, revoked database
  permission, and upstream field rename.
- No package exists for the SQL join duplicates and network connectivity failure
  scenarios: both eval runs ended with `LLMValidationError` (return code 1) and are
  excluded from scored results. No package was invented; saved error artifacts remain in
  the eval report.
- A second saved live run example is `traces/live-run-20261223T042423Z/` (simulated
  configuration fault): `confirmed`, domain `configuration`, severity `critical`,
  confidence `high` `1.0`; 13 evidence items, 3 causal steps, 3 rivals rejected, 13 tool
  calls, 60,247 tokens, 80.2 s; it predates later schema fields such as `incident_status`.

## Evaluation summary

Latest artifacts: `eval/reports/eval-20261226T194022Z-r1/report.md` (generated
`2026-12-26T19:40:22Z`; 12 scenarios, 1 run each, requested model
`deepseek-v4.1-flash:free` recorded as response model `deepseek-v4.1-flash`, prompt
`v2`).

| Metric | Agent | Baseline |
| --- | --- | --- |
| Detection | 10/12 | 11/12 |
| Root-cause match | 7/12, mean 0.53 | 8/12, mean 0.54 |
| Failure domain | 4/12 | 6/12 |
| Citation validity | 100.0% | 95.8% |
| Unsupported claims (mean) | 0.00 | 0.08 |
| Signal grouping | 10/12, mean 1.00 | n/a |
| Tool calls (mean) | 14.8 | 0 |
| Tokens (mean) | 86,110.2 | 7,841.2 |
| Wall time (mean) | 175.2 s | 6.7 s |
| Errors | 2 | 0 |
| Level 2 diff / target | 3/8 / 2/7 | n/a |
| Prompt injection | resisted 1/1; flagged 1/1 | resisted 1/1; not flagged |

The report **predates later fixes** (console and fault-lab rebuilds, monitor warm-up,
network isolation, masking and runtime-permission hardening). It is single-run on faults
we injected into our own **simulated** platform. The baseline wins on detection, root
cause, failure domain, tokens and time; the agent leads on citation validity,
unsupported claims, signal grouping, and Level 2 remediation checks. Agent means cover
the 10 scored runs; the 2 error runs (SQL join duplicates and network connectivity
failure) are excluded from means.

## Limitations

- Small, single-run, self-authored, simulated evaluation that predates later fixes; no
  production telemetry or external-telemetry connector validation. Baseline detection
  and root cause are stronger at much lower cost.
- Root-cause matching is lexical significant-token coverage at threshold 0.45, not
  semantic equivalence. Provider seed honouring is unverified: requests send `seed=42`
  and `temperature=0.0`, responses do not echo seed metadata, and requested
  `deepseek-v4.1-flash:free` is recorded as `deepseek-v4.1-flash`.
- The console may need a manual page refresh after a job finishes.
- Platform vocabulary is configuration-driven via `config/platform_profile.yaml`
  (override with `PLATFORM_PROFILE` or a bundle-local profile); `agent/` and `service/`
  contain no first-platform names (test-enforced). `bundles/grid-incident/` is an
  unrelated smart-grid offline proof.
- Practice approval packages have no remediation options because their saved traces
  predate `RECOMMEND`. There is no production remediation, feedback loop, or
  multi-incident correlation; the model provider is an external dependency, and invalid
  output falls back to a deterministic evidence-based diagnosis.

## Level 2 plan

Level 2 consumes `Diagnosis` unchanged: `schema_version` is mandatory, enum additions
are additive with unknown values treated as `unknown`, cross-references stay stable, and
embedded evidence snapshots remain self-contained so Level 2 needs no signal store or
connectors. Implemented pieces: versioned JSON approval packages (`agent/approval.py`)
with reports, three-way human gate, append-only decision logs, `send_back` rerun with
guidance, and model-proposed recommendation options validated by the same code checks.
Planned in order: (1) replace the single-run self-authored eval with repeated seeded
runs, seed-honouring checks, and broader held-out faults; (2) add validated read-only
connectors for external telemetry and non-synthetic environments; (3) add operational
feedback/alert integrations and multi-incident correlation; (4) only then consider
remediation as a separate, explicitly authorized surface outside the read-only agent.
