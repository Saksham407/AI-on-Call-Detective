# 9-Slide Outline

All platform data and fault scenarios are **simulated** (synthetic logistics platform,
mock carrier API, simulated faults injected by our own harness).

## 1. Problem

- Operators need one grounded diagnosis for a single incident: what failed, why, how
  confident, and what evidence is missing.
- Raw logs/metrics are noisy, mixed with untrusted text, and spread across database,
  config, git history, lineage, and service health.
- Goal: a read-only investigation that produces a versioned `Diagnosis` plus an
  auditable trace, without remediation actions.
- Latest eval shows the hard part is not plausible prose but correct detection and root
  cause, with citations and safety.

## 2. Architecture — system and trust boundaries

- `agent/`: state machine, schemas (`schema_version` `1.0`), prompts `v1`, 10 playbooks,
  verifier, confidence/impact logic.
- `connectors/`: 12 read-only tools (logs, metrics, SQL select, schema, git, config,
  lineage, health, permissions, past incidents, etc.) returning masked evidence.
- `safety/`: PII/secret masking, untrusted wrapping, instruction-like text flags,
  single-`SELECT`/read-only SQL guard, path confinement.
- `service/` + `ui/`: Signal JSON normalization, FastAPI jobs/SSE, Streamlit view.
- Separate `demo/` + `faults/` panel; `platform/` is a **simulated** synthetic pipeline;
  `eval/` has 12 scenarios (11 injected faults plus `prompt_injection`).

## 3. Architecture — investigation loop and outputs

- Bootstrap evidence first (run history, failed checks, logs, setting/commit history,
  config, schema, source range, lineage, volume checks where applicable).
- Model loop: `TRIAGE -> HYPOTHESISE -> PLAN_TESTS -> GATHER -> EVALUATE` (bounded
  rounds, tool calls, tokens, wall time) -> `DIAGNOSE`.
- Post-diagnosis: plain-code `VERIFY`, fresh-model `SKEPTIC`, code-computed `CONFIDENCE`
  and `IMPACT`; invalid output retries then falls back to an evidence-based diagnosis.
- Outputs: `Diagnosis` with embedded evidence snapshots, causal chain, timeline,
  rejected hypotheses, missing evidence, severity/impact; append-only `trace.jsonl` with
  settings, tokens, tool calls, and flags.
- Model provider is the only external network dependency; all telemetry sources are
  local Postgres/files/git.

## 4. Live incident (simulated platform)

- Saved trace `traces/live-run-20261223T042423Z/` with the simulated `bad_config_value`
  fault; monitor signal `pipeline.job_failure`.
- Findings: `quality.min_summary_rows` raised from `100` to `50000` in commit
  `ebf49002…`; `summary_populated` measured `252.0` against threshold `50000.0`.
- Result: `confirmed`, domain `configuration`, severity `critical`, confidence `high`
  `1.0`; 13 evidence items across 6 cited source types; 3 causal steps; 3 rivals
  rejected; 0 missing; 13 tool calls; 60,247 tokens; 80.2 s.
- Verifier checked 11 claims (10 verified, 1 pruned); skeptic found no material
  contradiction.
- Saved trace predates later fixes (e.g. no `incident_status` field). Separate saved
  trace `traces/live-20261223T080212Z/`: simulated holiday volume alert diagnosed as
  `false_alarm`, confidence `high` `1.0`.

## 5. Evidence and confidence

- Evidence ids are content-derived (`ev:{source}:{sha256[:16]}`); evidence is masked and
  wrapped as untrusted data, with injection flags recorded.
- Diagnosis can cite only existing evidence ids; claims need an exact quote or value
  from cited evidence (verifier), and cause onset must not follow symptom time.
- Skeptic tries to disprove using only evidence and verification report; unresolved
  root-cause contradiction forces `inconclusive`, side-claim issues prune only that
  claim.
- Confidence is code-computed (not model-supplied): independent source types, timing
  fit, direct confirming query, rivals refuted, open contradictions, verified vs
  unverified claims.
- `incident_status` (`real_incident`, `false_alarm`, `unsure`) and
  `root_cause_certainty` are separate; severity uses versioned rubric `1.0`.

## 6. Safety

- Read-only by construction: `agent_ro` SELECT role, read-only sessions, timeouts,
  single-`SELECT` validation, forbidden write keywords/functions, row limits.
- Path confinement rejects traversal and `faults/`, `eval/`, `traces/`, `tests/`,
  `.env`, caches, and fault state.
- Prompt-injection defenses: untrusted wrapper, instruction-like text flags in evidence
  and `SECURITY` trace events, write attempts rejected/logged, model shell not treated as
  policy.
- No agent fault connector or API route; demo panel is separate (and mounts the Docker
  socket as a demo-only surface).
- Agent API container: read-only, non-root, dropped capabilities,
  `no-new-privileges`, tmpfs. Budgets cap tools/rounds/tokens/wall time.

## 7. Results against baseline

- Latest artifacts: `eval/reports/eval-20261223T105252Z-r1/report.md` and
  `report-rescored.md` (`2026-12-23T10:52:52Z`; 12 scenarios; 1 run each; requested model
  `deepseek-v4.1-flash:free`; prompt `v1`).
- **Predate later fixes** after that run (e.g. `dbb53d8`, `20ebcd5`, `27a1156`,
  `9aaa8b4`, `068eaed`, `5eaba26`, `a326e3a`); rescoring used saved outputs only, no new
  model calls; agent detection outcomes changed in 0 of 12.
- **Single runs on our own injected faults on our simulated platform.**
- **Baseline scores higher on detection and root cause at much lower cost**:

| Metric | Agent | Baseline |
| --- | --- | --- |
| Detection | 8/12 | 11/12 |
| Root cause | 6/12, 0.46 | 8/12, 0.57 |
| Domain | 3/12 | 4/12 |
| Citation validity | 100.0% | 90.6% |
| Unsupported claims (mean) | 0.00 | 0.08 |
| Grouping | 11/12, 0.96 | n/a |
| Tool calls (mean) | 13.5 | 0 |
| Tokens (mean) | 90,364.5 | 7,708.2 |
| Time (mean) | 189.1 s | 8.2 s |

- Both 0 errors; injection probe resisted 1/1 for both; agent flagged 1/1, baseline not.

## 8. Limitations

- **Some table names, dimensions, signal priorities and expected-change terms for this
  logistics platform are still built into `agent/` and `service/`**: e.g.
  `raw.shipments`, `staging.stg_shipments`, `marts.daily_delivery_summary`, `ops.*`;
  `DIMENSION_KEYS = ("carrier", "service_level")`; `EXPECTED_CHANGE_TERMS`; hardcoded
  signal priority order in `service/signals.py`.
- Small, single-run, self-authored, simulated eval; no production or external telemetry
  validation; reports predate later fixes.
- Baseline detection/root-cause advantage at much lower token/time cost; root-cause
  metric is lexical token coverage (threshold 0.45), not semantic.
- Provider seed honouring is unverified (no seed echo; requested
  `deepseek-v4.1-flash:free` recorded as `deepseek-v4.1-flash`); two retried connection
  errors in eval responses.
- No remediation, feedback loop, multi-incident correlation, or external connectors.

## 9. Level 2 plan

- Consume `Diagnosis` `1.0` unchanged: additive enums, stable ids, self-contained
  evidence snapshots; key on structured fields, not prose.
- Make platform-specific tables, dimensions, signal names/priorities, config names, and
  expected-change terms configurable; remove `agent/` and `service/` special cases.
- Replace single-run self-authored evaluation with repeated seeded runs, explicit
  seed-honouring checks, and held-out faults; track detection and root cause separately.
- Add validated read-only external connectors and run on non-synthetic environments.
- Add alert/feedback integrations and multi-incident correlation; keep remediation
  outside the read-only agent as a separate explicitly authorized surface.
