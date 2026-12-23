# Level 1 Build Plan

Scope: a single-incident diagnosis pipeline that collects telemetry from pluggable
connectors, turns signals into evidence, evaluates competing hypotheses, and emits one
versioned `Diagnosis` object. Target: shippable in under 20 hours (planned work 18.5h +
1h buffer = 19.5h ceiling). Level 2 consumes the `Diagnosis` unchanged; see
"Level 2 contract".

## 1. Assumptions and non-goals

- Input is an incident context (incident_id, affected service(s), time window, optional
  symptom statement). Output is a `Diagnosis` JSON document plus an append-only trace.
- Telemetry access is read-only. Tests and demos run against recorded fixtures so the
  build never depends on live credentials or network availability.
- LLM is optional for the core path: used only to phrase hypotheses and root-cause
  prose. All scoring, ordering, validation and verdict thresholds are deterministic
  code. A template fallback must produce a schema-valid Diagnosis with the LLM disabled.
- Non-goals for Level 1: remediation actions, UI, multi-incident correlation, alerting
  integrations, long-term storage, streaming ingestion. These belong to Level 2+.

## 2. Module list

| Module | Responsibility |
|---|---|
| `app/config.py` | Load `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` and pipeline settings from the environment. Never log, print or persist secret values. |
| `app/schemas.py` | Single source of truth for `Signal`, `Evidence`, `Hypothesis`, `Diagnosis`, `TraceEvent` and supporting types. |
| `app/trace.py` | Append-only trace writer (JSONL) with span ids and stage timings. |
| `app/connectors/base.py` | Connector protocol, query/batch types, capability manifest, error and redaction rules. |
| `app/connectors/fixture.py` | Deterministic replay connector over local fixture files; first connector built and test oracle. |
| `app/connectors/logs.py` | Log connector adapter. |
| `app/connectors/metrics.py` | Metric connector adapter. |
| `app/connectors/deploys.py` | Deploy/change-event connector (file-backed for Level 1). |
| `app/connectors/registry.py` | Register, discover and health-check connectors by capability. |
| `app/evidence/builder.py` | Normalize signals, deduplicate, attach polarity/strength, emit immutable `Evidence`. |
| `app/evidence/store.py` | In-memory evidence index keyed by id; enforces referential integrity. |
| `app/hypotheses/generator.py` | Rule/template hypotheses plus LLM-assisted hypothesis generation, schema-validated with fallback. |
| `app/hypotheses/evaluator.py` | Score hypotheses against evidence, record support/contradictions, reject weak ones with reasons. |
| `app/diagnosis/scorer.py` | Confidence level/score/reasons and verdict thresholds from deterministic features. |
| `app/diagnosis/synthesizer.py` | Assemble root cause, causal chain, timeline, affected assets, rejected hypotheses, missing evidence. |
| `app/diagnosis/validator.py` | Post-synthesis invariant checks (evidence references, ordering, verdict coherence). |
| `app/pipeline/orchestrator.py` | Wire ingest -> evidence -> hypothesize -> score -> synthesize -> validate with trace events. |
| `app/cli.py` | Run one incident from a JSON context, write `diagnosis.json` and `trace.jsonl`. |
| `tests/fixtures/levels/` | Recorded telemetry per golden incident. |
| `tests/golden/` | Expected verdict, failure domain, severity, root-cause component and key evidence per scenario. |

## 3. Shared vocabulary

| Enum | Values |
|---|---|
| `Verdict` | `confirmed`, `probable`, `no_incident`, `insufficient_evidence` |
| `FailureDomain` | `application`, `configuration`, `dependency`, `infrastructure`, `network`, `data`, `security`, `capacity`, `unknown` |
| `Severity` | `critical`, `high`, `medium`, `low`, `info` |
| `ConfidenceLevel` | `high`, `medium`, `low` |
| `SignalKind` | `metric`, `log`, `trace`, `event`, `deploy`, `config`, `alert` |
| `Polarity` | `supports`, `contradicts`, `context` |
| `HypothesisStatus` | `active`, `rejected`, `selected` |
| `TraceStage` | `ingest`, `normalize`, `evidence`, `hypothesize`, `score`, `synthesize`, `validate`, `deliver` |

New enum members may be added in Level 2; existing members never change meaning or name.

## 4. Data flow

1. **Incident context** (id, services, UTC window, symptom) enters the orchestrator.
2. **Ingest**: registry selects connectors whose capabilities cover the requested kinds;
   each connector returns a bounded `Batch` of normalized signals plus cursor, errors and
   truncation flag. Each batch emits an `ingest` trace event.
3. **Normalize**: timestamps to UTC, service/asset names canonicalized against the
   provided mapping, dedupe key computed, raw references retained, secrets scrubbed.
4. **Evidence**: builder groups related signals (bursts, first/last occurrence, threshold
   crossings, change events) into immutable `Evidence` items with polarity, strength and
   source references. Evidence ids are content-derived and stable.
5. **Hypothesize**: template/rule generators propose candidate causes from failure-domain
   playbooks; optional LLM proposes extra candidates in strict schema form. Each
   hypothesis lists predicted observations and the evidence it expects to find.
6. **Gather and evaluate**: for each active hypothesis, match supporting and contradicting
   evidence, record absent expected observations as evidence gaps, and mark hypotheses
   with insufficient support as rejected (reason required).
7. **Score and synthesize**: deterministic scorer ranks survivors; winning hypothesis
   drives root cause and an ordered causal chain (trigger -> mechanism -> symptom), with
   timeline built from evidence timestamps. Confidence reasons are evidence-backed.
8. **Validate**: referential and coherence checks. On failure, return
   `insufficient_evidence` with `missing_evidence` populated and validator findings in
   the trace rather than emitting an invalid Diagnosis.
9. **Deliver**: write `diagnosis.json` and `trace.jsonl`. Only these artifacts are
   outputs; Level 2 reads `diagnosis.json`.

Trace invariant: every stage emits at least one `TraceEvent`; ids referenced in trace
outputs must exist in the run's stores.

## 5. Pydantic schemas

All models forbid unexpected fields, use RFC 3339 UTC timestamps, and carry
`schema_version`. Every schema below is specified as fields, not code; `app/schemas.py`
implements exactly these definitions.

### 5.1 `Signal`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes | `sig:{connector}:{dedupe_key}`; stable across replays |
| `schema_version` | string | yes | `"1.0"` |
| `incident_id` | string | yes | Owning incident context |
| `connector` | string | yes | Connector name |
| `kind` | `SignalKind` | yes | |
| `name` | string | yes | Metric name, template id, event type |
| `service` | string | no | Canonical service name when known |
| `asset` | string | no | Host/pod/instance/db identifier |
| `timestamp` | datetime (UTC) | yes | Event time, not ingest time |
| `ingested_at` | datetime (UTC) | yes | Collection time |
| `value` | float | no | Numeric observation for metrics |
| `unit` | string | no | e.g. `ms`, `count`, `ratio` |
| `labels` | map<string,string> | no | Low-cardinality dimensions |
| `attributes` | map<string, any> | no | Structured detail; redacted, size-bounded |
| `raw_ref` | object `{connector, locator, fetched_at}` | yes | Points to raw record; never contains secrets |
| `dedupe_key` | string | yes | Hash of connector + kind + name + asset + timestamp bucket + key attributes |

### 5.2 `Evidence`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes | `ev:{kind}:{short_hash}`; stable and content-derived |
| `schema_version` | string | yes | `"1.0"` |
| `incident_id` | string | yes | |
| `signal_ids` | list<string> | yes | Non-empty; signals merged into this item |
| `title` | string | yes | Short factual label |
| `summary` | string | yes | Deterministic description of what was observed |
| `source_kind` | `SignalKind` | yes | Dominant source kind |
| `service` | string | no | |
| `asset` | string | no | |
| `start_time` | datetime (UTC) | yes | Earliest contributing signal |
| `end_time` | datetime (UTC) | yes | Latest contributing signal, >= start_time |
| `polarity` | `Polarity` | yes | Relative to the hypothesis under evaluation; `context` if neutral |
| `strength` | float 0..1 | yes | Fixed heuristic strength (burst, proximity to onset, directness) |
| `raw_refs` | list<object> | yes | Provenance pointers copied from signals |
| `rationale` | string | yes | Why these signals form one evidence item |
| `tags` | list<string> | no | e.g. `onset`, `cascade`, `change` |
| `created_by` | string | yes | Module/rule that produced it |
| `created_at` | datetime (UTC) | yes | |

Evidence is immutable once created. When polarity is hypothesis-relative, the builder
stores polarity at generation time from the rule that matched; the raw observed content
(attributes) is never rewritten.

### 5.3 `Hypothesis`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes | `hyp:{short_hash}` |
| `schema_version` | string | yes | `"1.0"` |
| `incident_id` | string | yes | |
| `statement` | string | yes | One-sentence causal claim |
| `failure_domain` | `FailureDomain` | yes | |
| `component` | string | yes | Suspected service/asset/dependency |
| `mechanism` | string | yes | How the failure produces the symptom |
| `trigger` | string | no | Suspected initiating change/event |
| `predicted_observations` | list<string> | yes | What should be visible if true |
| `supporting_evidence_ids` | list<string> | no | |
| `contradicting_evidence_ids` | list<string> | no | |
| `missing_evidence` | list<string> | no | Predicted observations with no matching evidence |
| `prior` | float 0..1 | yes | Rule/template prior |
| `score` | float 0..1 | yes | Posterior after evaluation |
| `status` | `HypothesisStatus` | yes | Exactly one `selected` when verdict is confirmed/probable |
| `rejection_reason` | string | no | Required when `status` is `rejected` |
| `generator` | string | yes | `rule:{id}`, `template:{id}` or `llm:{model}` |
| `created_at` | datetime (UTC) | yes | |

### 5.4 `TraceEvent`

| Field | Type | Required | Notes |
|---|---|---|---|
| `id` | string | yes | `trc:{seq}` unique within run |
| `schema_version` | string | yes | `"1.0"` |
| `trace_id` | string | yes | One per pipeline run |
| `incident_id` | string | yes | |
| `span_id` | string | yes | |
| `parent_span_id` | string | no | Null for root span |
| `seq` | int >= 0 | yes | Strictly increasing append order |
| `timestamp` | datetime (UTC) | yes | |
| `stage` | `TraceStage` | yes | |
| `module` | string | yes | Emitting module |
| `action` | string | yes | e.g. `collect`, `score_hypothesis`, `validate` |
| `status` | enum `ok`, `error`, `skipped`, `fallback` | yes | `fallback` when LLM path degrades |
| `duration_ms` | float >= 0 | no | Required for timed operations |
| `input_refs` | list<string> | no | Signal/evidence/hypothesis ids only, never raw secrets |
| `output_refs` | list<string> | no | |
| `message` | string | no | Human-readable, redacted |
| `error` | object `{type, message}` | no | Required when status is `error` |
| `attributes` | map<string, any> | no | Non-secret counters, model name, rule ids |

Trace is append-only JSONL; events are never edited or deleted.

### 5.5 `Diagnosis`

Top-level fields (all required unless noted):

| Field | Type | Notes |
|---|---|---|
| `schema_version` | string | `"1.0"` |
| `incident_id` | string | Matches input context |
| `trace_id` | string | Links to trace file |
| `generated_at` | datetime (UTC) | |
| `window` | object `{start, end}` | UTC diagnosis window |
| `verdict` | `Verdict` | |
| `failure_domain` | `FailureDomain` | |
| `severity` | `Severity` | |
| `root_cause` | `RootCause` | Object, below |
| `causal_chain` | list<`CausalStep`> | Ordered trigger -> mechanism -> symptom |
| `timeline` | list<`TimelineEntry`> | Chronological, ties allowed broken by evidence id |
| `affected_assets` | list<`AffectedAsset`> | Non-empty for confirmed/probable |
| `confidence` | `Confidence` | `{level, score, reasons}` |
| `rejected_hypotheses` | list<`RejectedHypothesis`> | Empty list allowed if none considered |
| `missing_evidence` | list<`MissingEvidence>` | Required non-empty for `insufficient_evidence` |
| `evidence` | list<`Evidence`> | Embedded immutable snapshots of all evidence referenced anywhere in this object |
| `metadata` | object `{pipeline_version, generator, llm_used, signal_count, duration_ms}` | `generator` names model or `none`; never includes credentials |

`RootCause`:

| Field | Type | Notes |
|---|---|---|
| `summary` | string | 1-3 sentence explanation |
| `component` | string | Primary failing component |
| `mechanism` | string | Failure mechanism |
| `trigger` | string | Initiating event/change or `unknown` |
| `onset_at` | datetime (UTC) | Inferred start |
| `evidence_ids` | list<string> | Non-empty for confirmed/probable |

`CausalStep`:

| Field | Type | Notes |
|---|---|---|
| `step` | int >= 1 | Contiguous ordering |
| `claim` | string | One link in the causal chain |
| `component` | string | |
| `mechanism` | string | |
| `at` | datetime (UTC) | Approximate time of this link |
| `evidence_ids` | list<string> | Required, non-empty; every id resolves in `Diagnosis.evidence` |

`TimelineEntry`:

| Field | Type | Notes |
|---|---|---|
| `timestamp` | datetime (UTC) | |
| `phase` | enum `onset`, `propagation`, `detection`, `mitigation`, `unknown` | |
| `description` | string | |
| `service` | string | Optional |
| `asset` | string | Optional |
| `evidence_ids` | list<string> | Resolves in `Diagnosis.evidence` |

`AffectedAsset`:

| Field | Type | Notes |
|---|---|---|
| `asset` | string | Canonical asset id |
| `service` | string | Optional |
| `impact` | string | Observed impact |
| `first_seen` | datetime (UTC) | |
| `evidence_ids` | list<string> | Resolves in `Diagnosis.evidence` |

`Confidence`:

| Field | Type | Notes |
|---|---|---|
| `level` | `ConfidenceLevel` | Deterministic mapping from `score` and verdict |
| `score` | float 0..1 | Deterministic weighted score |
| `reasons` | list<string> | Non-empty; each reason cites evidence ids or states an evidence gap |

`RejectedHypothesis`:

| Field | Type | Notes |
|---|---|---|
| `hypothesis_id` | string | Matches a generated hypothesis id |
| `statement` | string | |
| `failure_domain` | `FailureDomain` | |
| `component` | string | |
| `reason_rejected` | string | Required, factual |
| `contradicting_evidence_ids` | list<string> | Resolves in `Diagnosis.evidence` or empty |
| `score_at_rejection` | float 0..1 | |

`MissingEvidence`:

| Field | Type | Notes |
|---|---|---|
| `description` | string | What could not be established |
| `importance` | enum `high`, `medium`, `low` | Impact on verdict |
| `would_change_verdict` | bool | |
| `attempted_sources` | list<string> | Connectors/queries tried |
| `related_hypothesis_ids` | list<string> | Optional |

`Diagnosis` invariants enforced by `validator.py`:

- Every evidence id appearing in `root_cause`, `causal_chain`, `timeline`,
  `affected_assets` or `rejected_hypotheses` exists in `evidence`; no orphan entries.
- `causal_chain` steps are contiguous from 1 and every step has at least one evidence id.
- `timeline` is sorted ascending; `causal_chain` times are non-decreasing.
- `confirmed`/`probable`: `root_cause.evidence_ids` non-empty, `affected_assets`
  non-empty, exactly one selected hypothesis reflected in root cause.
- `insufficient_evidence`: `missing_evidence` non-empty and `confidence.level` is `low`
  or `medium`.
- `no_incident`: causal chain and affected assets may be empty; confidence reasons must
  state why signals were judged benign.
- `confidence.reasons` never empty; `score` in `[0,1]`.
- Embedded evidence snapshots equal the store records referenced by id.

## 6. Connector interface

Connectors are the only code allowed to touch external telemetry. The interface is
specified as behavior; `base.py` codifies it.

**Descriptor (static):** name, version, supported `SignalKind`s, raw-fetch support,
pagination support, max query window, rate limit, auth requirements by environment
variable *name only* (never value).

**Operations:**

- `validate_config()` -> list of missing/invalid settings, no secret values echoed.
- `health_check()` -> status plus latency; safe to call without credentials (returns
  `unconfigured`).
- `collect(query)` -> `Batch`. `query` contains incident_id, UTC window, service list,
  asset selectors, kinds, limit and opaque cursor. `Batch` contains normalized `Signal`
  list (may be empty), `next_cursor`, `truncated`, and `errors` list of
  `{code, message, retryable}` for partial failure. Pagination repeats `collect` with
  the cursor until `next_cursor` is null or a per-incident cap is reached.
- `fetch_raw(raw_ref)` -> raw record or `unavailable`; used only for provenance
  debugging, never required by pipeline logic.

**Guarantees required of every connector:**

- Read-only; no writes to telemetry systems.
- Deterministic ids and `dedupe_key` for identical input records across replays.
- All timestamps converted to UTC, all values typed, unknown fields kept in
  `attributes` with size caps.
- Secrets resolved from environment by the config layer, never placed in signals,
  `raw_ref`, errors, trace or logs; redaction applied to message/attributes fields.
- Bounded work: per-call timeout, max records, max pages, retry with backoff only for
  retryable errors.
- Partial failure is reported through `Batch.errors` and traced; it must not silently
  return an empty success.
- `ServiceUnavailable`/auth failures map to `insufficient_evidence` gaps upstream, not
  crashes.

**Test contract:** every connector has a fixture-replay suite that feeds recorded
responses through the same interface and asserts signal count, schema validity, UTC
timestamps, stable dedupe keys, redaction of known secret fixtures, and partial-failure
behavior. `FixtureConnector` implements the same interface and is the reference used by
pipeline tests.

## 7. Build order and acceptance tests

Planned effort totals 18.5h, leaving a 1h buffer against the 20h ceiling.

| Step | Work | Hours | Acceptance test |
|---|---|---|---|
| 0 | Schemas and vocabulary: implement all section 5 models, enums, and example Diagnosis fixture; set up test runner and lint. | 1.5 | A fully populated Diagnosis fixture round-trips through serialization validation; a diagnosis missing any required field, a causal step with empty `evidence_ids`, or an unknown field is rejected; enum and timestamp UTC checks pass. |
| 1 | Trace writer and evidence store: append-only JSONL trace, span ids, store keyed by id with lookup and integrity errors. | 1.5 | A scripted run emits ordered trace events for every stage with strictly increasing `seq`; appending after finalize does not rewrite existing lines; lookup of a missing evidence id raises a typed error; no secret fixture value appears in trace output. |
| 2 | Connector contract, registry and `FixtureConnector`: descriptors, query/batch types, replay from fixture files, capability selection. | 2.0 | Fixture connector returns the expected signal count and ids for each golden scenario; replaying twice yields identical ids and dedupe keys; requesting an unsupported kind returns an empty batch plus an explicit error entry; surface/registry tests pass. |
| 3 | Logs, metrics and deploy connectors against recorded fixtures: time parsing, pagination, limits, partial failure, redaction. | 3.0 | Each connector's fixture suite passes: UTC timestamps, bounded record caps, truncated flag on capped pages, injected partial failure produces `Batch.errors` and an error trace event, and no secret fixture values leak into signals or raw refs. |
| 4 | Evidence builder and timeline extraction: grouping, dedupe, polarity/strength heuristics, stable ids, raw refs carried over. | 2.5 | For each golden scenario the builder emits the expected evidence count exactly once per content group across duplicate inputs; ids are stable across reordering of input signals; every evidence has non-empty `signal_ids` and provenance; timeline is sorted ascending with contiguous resolution to evidence. |
| 5 | Hypothesis generation and evaluation: rule/template generators, optional LLM path with strict schema validation and fallback, support/contradiction matching, rejection reasons, predicted-observation gaps. | 2.5 | Across three golden scenarios the expected failure domain appears in the active hypothesis set and the true hypothesis ranks first or second before scoring; malformed or timed-out LLM responses trigger trace status `fallback` and still yield schema-valid hypotheses identical to no-LLM mode for those scenarios; every rejected hypothesis has a reason. |
| 6 | Scoring, confidence and synthesis: deterministic verdict thresholds, causal chain from selected hypothesis, rejected list, missing evidence, metadata. | 2.5 | Synthesized Diagnosis passes the validator in every golden scenario; repeated runs on the same fixtures produce byte-identical Diagnosis except timestamps/trace id; confidence reasons reference existing evidence or declared gaps; `insufficient_evidence` cases populate `missing_evidence`, `no_incident` cases explain benign signals; selected hypothesis count rules hold. |
| 7 | Orchestrator and CLI end-to-end: incident context -> diagnosis.json + trace.jsonl; offline golden harness; reference doc. | 1.5 | One CLI invocation per golden scenario finishes offline in under 60 seconds (no live credentials, no network) and writes a validator-clean diagnosis; all five golden scenarios match expected verdict, failure domain, severity and root-cause component; trace contains at least one event per stage and links every diagnosis evidence id to an originating signal. |
| 8 | Hardening and handoff: lint/type checks, secret scan, README quickstart, demo script, final fixture pass, buffer consumption. | 1.5 | Clean checkout installs, runs the full test suite offline, and reproduces all golden scenarios; `git check-ignore .env` prints `.env`; repository scan finds no secret values or `.env` tracked; all planned tests pass with at least the 1h buffer intact. |

Each step's tests remain in the suite; later steps do not delete earlier acceptance
coverage.

## 8. Three biggest risks

| Risk | Why it hurts | Mitigation in this plan |
|---|---|---|
| Telemetry access and shape drift: live sources need credentials, have rate limits, or return schemas that differ from fixtures, consuming hours late in the build. | Steps 3 and 7 stall and the golden harness loses its oracle. | Build fixture replay first (step 2), keep live adapters thin over the same interface, and treat partial failure as a first-class result. Golden tests never require network. |
| LLM unreliability: non-JSON output, schema violations, hallucinated evidence ids, cost or provider outage. | Invalid or non-reproducible diagnoses and failed acceptance at steps 5-7. | LLM never scores or selects; its output is validated strictly and discarded on failure; template fallback produces the same schema; every LLM claim must attach existing evidence ids or be dropped; deterministic ordering everywhere. |
| Schedule overrun from breadth: three connectors plus causal reasoning plus synthesis can exceed 20h and leave no time for the validator and golden tests. | Unsafe Diagnosis with dangling evidence refs or no verified path to green tests. | Timeboxes per step with kill criteria; fixture connector and one or two real adapters prioritized; validator and golden harness are fixed scope and are never cut; cuts are predefined in section 9. |

## 9. If time runs out: cut list (in order)

Cut from the top, stop as soon as the schedule recovers. The `Diagnosis` schema and its
required fields are never cut or simplified, because Level 2 depends on them.

1. Live deploy connector and raw-fetch debugging: use file-backed deploy events only;
   disable `fetch_raw` with `unavailable`.
2. LLM-assisted hypothesis and prose generation: run rules/templates only; set
   `metadata.llm_used=false`; Diagnosis shape is identical.
3. Trace connector and Kubernetes-event connector: leave unimplemented behind
   capability descriptors; explicit error entries flow into `missing_evidence`.
4. Scoring sophistication: fixed documented weights instead of tuned features;
   keep confidence reasons and verdict mapping deterministic.
5. Live multi-service parallel queries: sequential with smaller windows and lower caps;
   golden fixtures unaffected.
6. Timeline phase classification: keep `unknown` phase where inference is ambiguous.
7. README polish, demo script and extra fixtures: keep minimal run instructions and the
   five golden scenarios that back the acceptance gates.

Never cut: `Diagnosis` fields and invariants, evidence provenance and embedded evidence
snapshots, rejected hypotheses and missing-evidence reporting, validator, offline golden
acceptance suite, `.env` ignore and secret hygiene, trace of stages.

## 10. Level 2 contract

Level 2 will consume the serialized `Diagnosis` unchanged. Therefore:

- `schema_version` is mandatory and bumped only for breaking changes; Level 1 ships
  `"1.0"` with all section 5.5 fields present, including `rejected_hypotheses` and
  `missing_evidence` even when empty.
- Enum additions are additive; consumers must treat unknown future values as `unknown`
  categories. Existing names and semantics never change.
- All cross-references (`evidence_ids`, `hypothesis_id`, `related_hypothesis_ids`,
  `trace_id`) are stable identifiers within the document or its paired trace file.
- `evidence` is a self-contained snapshot; Level 2 must not need the signal store or
  connectors to interpret a Diagnosis. `raw_refs` are optional provenance, not required
  inputs.
- Interpretive text fields (`summary`, `claim`, `reason_rejected`) are human-readable
  only; Level 2 logic must key on structured fields (verdict, failure_domain, severity,
  components, ids, confidence).
- No Level 1-only fields are essential to Level 2, and no Level 2 behavior (remediation,
  feedback, multi-incident correlation) is assumed by Level 1.

## 11. Verification, skeptic review, and confidence rules

After `DIAGNOSE`, plain code runs the verifier before a second, fresh-context skeptic
model call:

1. Every cited evidence id must exist in the current run.
2. Every root-cause, causal-chain, timeline, affected-asset, and rejected-hypothesis claim
   must carry a short `evidence_quote` or value that literally appears in one of its
   cited evidence records, including the evidence item's arguments and metadata (for
   example a run ID); unsupported non-root claims are removed, and root/timing failures
   are sent back to `DIAGNOSE` at most once.
3. The asserted cause onset must not be later than the symptom time in the timeline.
4. The skeptic tries to disprove the diagnosis using only supplied evidence and returns
   contradictions, unsupported claims, and missing evidence with `how_to_get`. Each
   objection must cite existing evidence or name a concrete missing check; named checks
   are run once. Side-claim problems remove only those side claims; only an unresolved
   contradiction of the root cause itself forces `inconclusive`.
5. Bootstrap must collect rule-definition and setting-history evidence when failed-check
   rows are unavailable (falling back to failed-check names in run evidence and changed
   config settings in git), and expose rule trace, measured value/threshold, and setting
   history to `TRIAGE`, `DIAGNOSE`, and `SKEPTIC`.

Confidence is computed in code after verification and skeptic review; model confidence is
ignored. Inputs: count of distinct cited evidence source types, timing fit, presence of a
direct confirming query source (`sql_select`, `permissions`, `logs`, `run_history`,
`config`, `metrics`, `schema`, `service_health`), rivals refuted, open contradictions, and
verified/unverified claim counts.

| Level | Rules |
|---|---|
| High | >= 3 independent source types; timing fit (or no incident); direct confirming query present; all rivals refuted (or none remain); 0 open contradictions; 0 unverified claims; >= 1 verified claim. Score 0.80-1.00. |
| Medium | >= 2 independent source types; timing fit (or no incident); direct confirming query present; all rivals refuted or >= 1 rival refuted; 0 open root-cause contradictions; <= 1 unverified claim; >= 1 verified claim. Score 0.55-0.79. |
| Low | Not High, Medium, or Inconclusive; >= 1 verified claim; timing fit (or no incident); 0 open root-cause contradictions; score 0.20-0.54. |
| Inconclusive | Verdict is forced to `inconclusive` with confidence low when: 0 verified claims; cause timing is invalid for an incident; >= 1 unresolved root-cause contradiction; no direct confirming query and < 2 source types; the model requested inconclusive; no verified affected asset remains for confirmed/probable; or the root cause itself is unverified. `missing_evidence` is mandatory and every entry must include `how_to_get` describing the concrete source or query to obtain it. Score <= 0.30. |

The model cannot override the computed level, score, or the Inconclusive forced-verdict
rule.
