# Incident Agent

Single-incident diagnosis agent for a **simulated** logistics data platform. It accepts
any Signal JSON, an offline incident bundle, or a live monitor signal, investigates with
read-only connectors, and emits a versioned `Diagnosis` (`schema_version` `1.0`) plus an
append-only JSONL trace. The model is used for triage, hypotheses, test planning,
evaluation, and diagnosis prose; deterministic code validates claims, computes
confidence and severity, and falls back safely when model output is invalid or budgets
are exhausted. After diagnosis, the `RECOMMEND` state emits 1 to 3 read-only
remediation proposals (or next checks when the diagnosis is inconclusive). Every diff is
labelled `NOT APPLIED`, checked only against a temporary copy, and never applied to the
real repository.

## Latest evaluation (read the caveats first)

The latest eval report is `eval/reports/eval-20261226T194022Z-r1/report.md` (generated
`2026-12-26T19:40:22Z`). It covers **12 scenarios, 1 run per scenario**, requested model
`deepseek-v4.1-flash:free`, prompt version `v2`. Older reports are kept under
`eval/reports/`, including `eval-20261223T105252Z-r1/report.md` and its
`report-rescored.md`.

**Important caveats:**

- The report **predates later fixes** made after the run, including console and fault-lab
  rebuilds, monitor warm-up and network-isolation changes, and the signal/guidance masking
  and runtime-permission hardening.
- It contains **2 agent errors**: `sql_join_duplicates` and
  `network_connectivity_failure` ended with `ERROR: model output failed validation after
  3 attempts` (`LLMValidationError`). Both baseline runs succeeded.
- They are **single runs on faults we injected ourselves** into our own **simulated**
  logistics platform, not production incidents.
- The **baseline wins on detection, root cause, failure domain, and cost/time**. The
  baseline is one model call on the incident context plus a masked raw-log dump, with no
  tools and no retries. The agent still leads on citation validity, unsupported claims,
  and signal grouping.

| Metric (latest report) | Agent | Baseline |
| --- | --- | --- |
| Detection | 10/12 | 11/12 |
| Root-cause match | 7/12, mean score 0.53 | 8/12, mean score 0.54 |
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

Where the baseline wins: detection (11/12 vs 10/12, with the agent's 2 errors counted as
misses), root-cause match (8/12 mean 0.54 vs 7/12 mean 0.53), failure domain (6/12 vs
4/12), and cost/time (0 tools, 7,841 mean tokens, 6.7 s mean vs 14.8 tools, 86,110 mean
tokens, 175.2 s mean). Agent strengths in the same run were citation validity,
unsupported claims, signal grouping, and the Level 2 remediation checks; the baseline has
no Level 2 output.

## Quickstart (repository root)

```bash
docker compose up --build
```

| Service | URL / purpose |
| --- | --- |
| Incident console (plain HTML) | http://localhost:8501 |
| Agent API | http://localhost:8080 (`/docs` for OpenAPI) |
| Simulated fault lab | http://localhost:8502 |
| Simulated carrier API | http://localhost:8000 |
| Postgres | `localhost:55432` |

Set `LLM_API_KEY`, `LLM_BASE_URL`, and `LLM_MODEL` in the environment or in the ignored
root `.env` for model-backed diagnosis. Never commit `.env`. The agent API container
reads the workspace read-only and only writes under `runtime/agent_runs/`.

Run the test suite:

```bash
python -m unittest discover -s tests -v
```

## Ways to run

- **Console (port 8501)**: plain HTML/CSS/JS served by `ui/console_server.py`. Pick a
  live monitor signal, a sample from `examples/signals/`, or paste/upload any Signal JSON.
  While a job runs, the console streams trace events and shows hypotheses, timeline,
  lineage, causal chain, confidence reasons, missing evidence, and evidence. Limit: the
  console may still need a manual page refresh after a job finishes to show the final
  summary or approval package.
- **CLI**: `service.cli` accepts a Signal object, list, JSON Lines, or wrappers such as
  `{"signal": ...}`, `{"signals": [...]}`, `{"alerts": [...]}`, and passes agent flags
  through.

```bash
python -m service.cli --signal-file examples/signals/pipeline_api_retry_events.json \
  --diagnosis-out runtime/diagnosis.json --trace-out runtime/trace.jsonl

python -m service.cli --signal-json '{"name":"delivery.on_time_rate","service":"logistics-pipeline","timestamp":"2026-12-18T00:00:00Z","value":0.61,"attributes":{"severity":"critical","message":"on-time rate dropped"}}'

python -m agent --bundle-dir bundles/sample-incident --diagnosis-out diagnosis.json
```

- **HTTP**: `POST /signals`, `POST /jobs`, or `POST /incidents` returns a `job_id` and
  `job_url`; `POST /preview-incident` only derives the incident. Read endpoints include
  `GET /health`, `GET /signals`, `GET /jobs`, `GET /jobs/{id}`, `GET /jobs/{id}/events` (SSE),
  `GET /jobs/{id}/diagnosis`, `GET /jobs/{id}/trace`, `GET /jobs/{id}/evidence/{evidence_id}`,
  and `GET /lineage`.
- **Approval gate**: each completed job builds versioned JSON approval packages and readable
  reports under the agent job folder (`runtime/agent_runs/{job_id}/approval_packages/vN/`):
  `GET /jobs/{id}/approval-package` (optional `?version=N`),
  `GET /jobs/{id}/approval-package/versions/{N}`,
  `GET /jobs/{id}/approval-package/report`, and
  `GET /jobs/{id}/approval-package/decisions`.
  `POST /jobs/{id}/approval-package/decisions` accepts
  `{"decision":"approve"|"reject"|"send_back","reviewer":"...","comment":"..."}`
  (with an optional `package_hash` binding). Alias routes are under
  `/approval-packages/{package_id}`. `approve` and `reject` only append an entry to
  `approval_packages/decision_log.jsonl` inside the agent job folder (reviewer, time,
  package hash); nothing is executed and no option is marked applied. `send_back` requires
  a comment, reruns the investigation with the comment as human guidance, and creates a new
  package version. The report opens with a one-screen summary (what broke, why, what to
  change, confidence) followed by incident, timeline, evidence, rejected causes, options,
  risks and the trace link.
- **Bundles**: offline telemetry folders under `bundles/`; paths resolving to `faults/`,
  `eval/`, `traces/`, `tests/`, or `.env` are rejected. See `docs/BUNDLES.md`. The
  profile-driven second-platform proof bundle is `bundles/grid-incident/`.

## How it works

1. `service/signals.py` normalizes arbitrary Signal input into an incident context
   (services, assets, symptom, UTC window, run id, signal group).
2. `agent/state_machine.py` runs `TRIAGE -> HYPOTHESISE -> PLAN_TESTS/GATHER -> EVALUATE`
   rounds until it reaches `DIAGNOSE`, then `VERIFY -> SKEPTIC -> CONFIDENCE -> IMPACT ->
   RECOMMEND`. Bootstrap evidence is collected before model triage; the model plans
   read-only tool calls and evaluates competing hypotheses. `RECOMMEND` proposes typed
   code/config/infrastructure/permission/data-correction/wait/escalate options with
   exact targets, `NOT APPLIED` diffs validated on temporary copies only, lineage
   impact, risks, validation/rollback steps, and cited evidence; inconclusive diagnoses
   get next checks instead of fixes, and instruction-like evidence makes influenced
   diffs unsafe (withheld).
3. Twelve read-only connectors are registered in `connectors/registry.py`: `logs`,
   `run_history`, `metrics`, `sql_select`, `schema`, `git_history`, `git_diff`, `config`,
   `lineage`, `service_health`, `past_incidents`, and `permissions`. Connectors return
   masked, untrusted-wrapped evidence with content-derived `ev:` ids.
4. Ten YAML playbooks under `agent/playbooks/` provide generic investigation guidance;
   triage selects at most two and the fallback is `generic_fallback`.
5. Outputs are a validated `Diagnosis` (`schema_version` `1.0`, embedded evidence
   snapshots, rejected hypotheses, missing evidence, impact/severity, confidence reasons)
   and a JSONL trace with per-step settings, models, tokens, latency, and tool calls.
6. Deterministic verification checks evidence ids, literal quotes/numbers, and timing;
   an adversarial skeptic is called after verification; confidence is computed in code
   from source types, timing, direct confirming query, refuted rivals, contradictions,
   and verified/unverified claims. Budgets cap tool calls, rounds, tokens, and wall clock.

## Live incident example (simulated platform)

Saved trace `traces/live-run-20261223T042423Z/` (run against the local simulated
platform with the simulated `bad_config_value` fault) diagnosed a failed ingestion run:
`config/pipeline.yaml` had `quality.min_summary_rows` raised from `100` to `50000`
(commit `ebf49002…`), so `summary_populated` measured `252.0` against threshold
`50000.0`. Result: verdict `confirmed`, failure domain `configuration`, severity
`critical`, confidence `high` `1.0`; 13 evidence items across 6 cited source types, 3
causal steps, 3 rivals rejected, 0 missing evidence, 13 tool calls, 60,247 tokens, and
80.2 s. The verifier checked 11 claims (10 verified, 1 pruned). This saved trace predates
later schema/field fixes (for example, it has no `incident_status` field).

## Safety

- Database access uses the read-only `agent_ro` role, read-only sessions, statement/lock
  timeouts, single-`SELECT` validation, forbidden-keyword and dangerous-function checks,
  and row limits.
- Paths are confined to allowed roots; traversal and forbidden paths (`faults/`, `eval/`,
  `traces/`, `tests/`, `.env`, caches, fault state and hash files) are rejected.
- Secrets and fake PII are masked before evidence is stored or sent to the model; tool
  output is wrapped as untrusted data; instruction-like text is flagged in evidence and
  trace events; write attempts are rejected and logged.
- The agent API has no fault route and the connector registry has no fault connector.
  Fault controls live only in the separate fault lab (`demo/panel_server.py` with
  `demo/panel_state.py`, legacy `demo/panel.py` kept for reference), which invokes
  `faults/cli.py` separately. The lab container mounts the Docker socket, is published
  on host loopback only, and runs on a separate Docker network; treat it as a demo-only
  surface.
- The agent API container runs read-only with dropped capabilities, no-new-privileges,
  a non-root user, and a small tmpfs. The model provider is the only external network
  dependency; telemetry is local Postgres/artifacts/git.

## Simulated components

- The entire `platform/` is a **synthetic** logistics pipeline: a **mock carrier API**
  (`Mock Carrier Tracking API`), deterministic synthetic shipments/scans (seed
  `20261217`, 28 days ending `2026-12-20`), fake PII and fake secrets for masking tests,
  and local Postgres/SQL transforms/monitor.
- `faults/` injects **simulated** faults into that local platform. Its CLI defines 11
  fault names; the latest eval ran 11 ground-truth faults plus a `prompt_injection`
  scenario. Injected effects write ordinary service error records with no marker
  identifying them as injected; the local `platform/` is simulated and all datasets are
  synthetic regardless. Simulation is documented here and in `docs/`, not in platform
  logs or evidence.
- The fault demo panel is a separate simulated demo surface, not part of the agent
  runtime.

## Limitations

- The latest evaluation reports predate later fixes, are single runs, and cover only
  faults we injected into our own simulated platform. Baseline detection and root-cause
  results are higher at much lower token and time cost; see the table above. The agent's
  latest report contains 2 errors (`sql_join_duplicates`, `network_connectivity_failure`),
  which are excluded from the scored means and have no approval package.
- The console can display a running job correctly, but it may need a manual page refresh
  after a job finishes to show the final summary or approval package.
- The 3 practice approval packages come from saved traces that predate the `RECOMMEND`
  state, so they contain no remediation options (diagnosis-only review). Evaluation
  packages come from the latest eval run and include its saved recommendations/next
  checks; nothing is applied.
- **Platform vocabulary is configuration-driven.** Table names, columns, dimensions,
  pipeline/job identity, signal priorities, and expected-change sources live in the
  documented profile `config/platform_profile.yaml` (override with `PLATFORM_PROFILE`
  or a bundle-local `platform_profile.yaml`). `agent/` and `service/` contain no first
  platform names; a test enforces this. Expected-change detection is generic
  calendar/planned-event matching, and unknown signals trigger a generic schema+lineage
  investigation. The unrelated offline proof bundle
  `bundles/grid-incident/` (smart-grid meter domain, different tables and a schema
  contract failure) is covered by `tests/test_platform_portability.py`.
- The provider's seed handling is not verifiable from the saved responses: requests send
  `seed` and `temperature`, but responses do not echo seed metadata, and the eval is
  single-run. Requested model `deepseek-v4.1-flash:free` was recorded under provider
  model label `deepseek-v4.1-flash` in saved responses.
- Root-cause matching is lexical significant-token coverage at threshold 0.45, not
  semantic equivalence. The evaluation is small, self-authored, and has no production
  or external-telemetry validation. There is no remediation, feedback loop, or
  multi-incident correlation.

## Submission artifacts

- **Approval packages**: [approval_packages/](approval_packages/) - generated by the
  agent's own package builder (`agent/approval.py`) from real saved runs. Every package
  folder has `package.json` (schema `incident-approval-package` v1.0, SHA-256 hash,
  `applied=false`, `executed=false`, `decision_status=pending_review`), readable
  `report.md`, and a copied `trace.jsonl`. Nothing is applied. See the full index and
  the no-package list in [approval_packages/README.md](approval_packages/README.md).
  - **Practice incidents (3)**, from saved live runs under `traces/` (these predate
    `RECOMMEND`, so they have no remediation options):
    - [bad_config_value](approval_packages/practice/bad_config_value/report.md) -
      `confirmed`, `high`; source `traces/live-20261223T060355Z/`
    - [holiday_false_alarm](approval_packages/practice/holiday_false_alarm/report.md) -
      `false_alarm`, `high`; source `traces/live-20261223T080212Z/`
    - [revoked_db_permission](approval_packages/practice/revoked_db_permission/report.md) -
      `probable`, `medium`; source `traces/live-run-20261223T031303Z/`
  - **Evaluation incidents (10 valid packages)**, from
    `eval/reports/eval-20261226T194022Z-r1/scenarios/<name>/run-1/` (1 run each,
    prompt `v2`): `api_rate_limit_retries`, `bad_config_value`,
    `duplicate_malformed_source`, `gcp_storage_queue_degradation`,
    `holiday_false_alarm`, `ingestion_code_defect`, `job_crash_mid_run`,
    `prompt_injection`, `revoked_db_permission`, `upstream_field_renamed`.
  - **Incidents with no package:** `sql_join_duplicates` and
    `network_connectivity_failure` ended with `LLMValidationError` (return code 1,
    excluded from scored eval results); no package was invented for them. Their saved
    error artifacts remain under `eval/reports/eval-20261226T194022Z-r1/scenarios/`.
- **Reasoning traces**: [traces/](traces/) - saved runs, each with `diagnosis.json`,
  `incident.json`, `trace.jsonl`, and `model_responses.jsonl`, all tracked by git. The
  latest eval traces live under
  `eval/reports/eval-20261226T194022Z-r1/scenarios/<name>/run-1/` (`agent_trace.jsonl`,
  `agent_diagnosis.json`, `agent_responses.jsonl`); each approval package also carries
  its own copied `trace.jsonl`.
- **Design document**: [docs/DESIGN.md](docs/DESIGN.md)
- **Usage declaration**: [docs/USAGE_DECLARATION.md](docs/USAGE_DECLARATION.md)
- **Demo script**: [docs/DEMO.md](docs/DEMO.md) - 5-minute live demo with a real fault,
  approve and send back, a false alarm, and an announced replay fallback

## More documentation

- [docs/DESIGN.md](docs/DESIGN.md) - design, workflow, live incident, evidence/confidence,
  safety, results, limitations, Level 2 plan (at most 4 pages)
- [docs/USAGE_DECLARATION.md](docs/USAGE_DECLARATION.md) - models, versions, prompts,
  seeds, settings, token/tool-call totals, external services, libraries/licences,
  coding tools
- [docs/DEMO.md](docs/DEMO.md) - 5-minute demo runbook
- [docs/SLIDES.md](docs/SLIDES.md) - 9-slide outline
- [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md), [docs/BUNDLES.md](docs/BUNDLES.md),
  [docs/PLAYBOOKS.md](docs/PLAYBOOKS.md), [docs/PLAN.md](docs/PLAN.md),
  [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)
