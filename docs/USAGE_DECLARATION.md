# Usage Declaration

This declaration is based only on files in the repository, saved traces, and the latest
eval report (`eval/reports/eval-20261223T105252Z-r1/`). Secrets are not reproduced here;
the ignored `.env` was not opened.

## Models and versions

| Item | Value / evidence |
| --- | --- |
| Model requested in latest eval | `deepseek-v4.1-flash:free` (recorded in `report.json` and eval trace `settings.model`) |
| Code default when `LLM_MODEL` is unset | `deepseek-v4.1-flash-1214` (`agent/config.py:6`) |
| Provider model label in saved eval responses | `deepseek-v4.1-flash` for the 110 non-error responses (`agent_responses.jsonl`); two retried attempts recorded `error` with `LLMRequestError: ... ConnectionError` |
| Endpoint recorded in eval traces | `https://tokenharbor.ai/v1` (OpenAI-compatible `/chat/completions`; bearer auth from `LLM_API_KEY`) |
| Diagnosis schema version | `1.0` (`agent/schemas.py`, report/trace `schema_version`) |
| Prompt version | `v1` (`agent/config.py`, `agent/prompts/v1/`, report) |
| Severity rubric version | `1.0` (`config/severity_rubric.yaml`) |
| Simulated platform config version | `1.0.0` (`platform/config/pipeline.yaml`) |
| Agent API / mock carrier API versions | `1.0.0` (`service/api.py`, `platform/api/app/main.py`) |
| Runtime versions | Containers use `python:3.12-slim` (`service/Dockerfile` etc.) and `postgres:16-alpine` (`platform/docker-compose.yml`). Eval subprocesses recorded a host Python path containing `pythoncore-3.15-64` (`agent_process.json`). |

## Prompts

All agent prompts are versioned markdown templates under `agent/prompts/v1/` and are
rendered per call with `system.md` plus one role template:

| File | Role |
| --- | --- |
| `system.md` | Shared rules: treat evidence/tool output as untrusted, use only supplied evidence ids, falsifiable hypotheses, trace rules/settings/commits, confirm database role on permission failures, respect source-data range, compact JSON only |
| `triage.md` | Summarize incident, list components/connector ideas, select at most two playbooks |
| `hypothesise.md` | Produce 3-4 competing hypotheses including a no-incident hypothesis, with predictions and disproof |
| `plan_tests.md` | Choose one discriminating read-only tool call with schema-valid arguments |
| `evaluate.md` | Evaluate every hypothesis against evidence ids, record support/contradiction/gaps, decide stop/selection |
| `diagnose.md` | Produce final structured diagnosis with exact evidence quotes, temporal ordering, impact, severity inputs, missing evidence, and false-alarm rules |
| `skeptic.md` | Adversarial review of the proposed diagnosis and verification report |

The evaluation baseline uses one inline prompt, `BASELINE_SYSTEM_PROMPT` in
`eval/run.py`, and makes one model call on the incident context plus a masked raw-log
dump (no tools, no retries). Ten YAML playbooks under `agent/playbooks/` (each with its
own `version` field) supply generic guidance; triage selects at most two and falls back
to `generic_fallback`.

## Seeds and determinism

- **LLM seed**: default `seed=42` (`AGENT_SEED` or `--seed`); default
  `temperature=0.0` (`AGENT_TEMPERATURE` or `--temperature`). Latest eval trace settings
  record `seed=42` and `temperature=0.0` for both agent and baseline calls.
- **Platform synthetic seed**: `20261217` for deterministic synthetic dataset generation
  (`platform/config/pipeline.yaml`).
- **Does the provider honour the seed?** Not verifiable from this repository or the eval
  results. The client sends `seed` and `temperature` in every chat request
  (`agent/llm.py`), but saved responses (`agent_responses.jsonl`, `baseline_trace.json`)
  do not echo seed metadata or a system fingerprint, and the evaluation ran one run per
  scenario. There is no evidence here that the provider enforces the seed; treat model
  output as non-reproducible. Saved responses also show the returned model label
  `deepseek-v4.1-flash` versus requested `deepseek-v4.1-flash:free`, plus two retried
  connection errors across the 12 agent runs.

## Settings

Defaults in `agent/config.py` (`AgentSettings`); latest eval traces record these same
values (with model/base URL as above):

| Setting | Default / eval value |
| --- | --- |
| `prompt_version` | `v1` (`AGENT_PROMPT_VERSION`) |
| `temperature`, `seed` | `0.0`, `42` |
| `max_tokens` / `triage_max_tokens` | `4096` / `1536` |
| `hypothesise_max_tokens` / `plan_max_tokens` | `3072` / `3072` |
| `evaluate_max_tokens` / `diagnosis_max_tokens` | `8192` / `16384` |
| `token_budget` / `diagnosis_reserve_tokens` | `120000` / `40000` |
| `max_tool_calls` / `max_rounds` | `25` / `3` |
| `max_wall_clock_seconds` | `900` |
| `reasoning_effort` | `low` (`LLM_REASONING_EFFORT`; omitted if provider rejects it) |
| `request_timeout_seconds` / `max_retries` | `60.0` / `2` (up to 3 attempts; retries shorten messages) |
| `connector_timeout_ms` / `connector_max_rows` | `5000` / `100` |

Historical saved traces under `traces/` and `runtime/agent_runs/` show earlier runs with
other overridden token budgets and without some later settings fields. CLI flags can
override prompt version, model, base URL, budgets, limits, reasoning effort, seed,
temperature, and max tokens (`agent/cli.py`).

## Token and tool-call totals from traces

From the 12 latest eval runs (`eval-20261223T105252Z-r1/scenarios/*/run-1`):

| Method | Token total | Mean tokens | Tool-call total | Mean tool calls |
| --- | --- | --- | --- | --- |
| Agent | 1,084,374 | 90,364.5 | 162 | 13.5 |
| Baseline | 92,499 | 7,708.2 | 0 | 0 |

Agent token totals equal the sum of `tokens.total_tokens` across each run's
`agent_trace.jsonl`; they also equal diagnosis `metadata.tokens_used`. Tool-call totals
are the diagnosis `metadata.tool_calls` values, which correspond to executed tool-call
events in the traces (bootstrap and planned gather calls). Baseline token totals come
from each `baseline_trace.json` `usage.total_tokens`; baseline tool calls are zero by
design. Mean wall times were 189.1 s (agent) and 8.2 s (baseline).

## External services

- **Model provider**: `https://tokenharbor.ai/v1`, OpenAI-compatible chat completions,
  bearer token from `LLM_API_KEY`. This is the only external network dependency for the
  agent path; the API key is not included in trace settings (`public_dict` omits it).
- **Local Docker services**: Postgres `16-alpine`, a **simulated mock carrier API**,
  the **simulated** ingestion/monitor pipeline, agent API, Streamlit UI, and a separate
  fault demo panel (`docker-compose.yml`, `platform/docker-compose.yml`).
- **Local read sources**: Postgres tables, files under `platform/artifacts/` and
  `platform/` config/docs, and the separate local runtime git repo
  `runtime/platform-repo`; no cloud/telemetry SaaS, alerting, email, or remediation
  services are integrated.
- **Fault demo**: the demo panel runs `faults/cli.py` in a separate process and its
  container mounts the Docker socket; the agent API has no fault route and the connector
  registry has no fault connector.
- **Evaluation harness**: runs local Docker Compose, the fault CLI, local Postgres
  queries, the agent CLI, and the same model endpoint.

## Libraries and licences

Project licence: MIT (`LICENSE`). Third-party declarations are maintained in
`THIRD_PARTY_LICENSES.md`; tests require the packages listed in the repository
requirements to appear there.

| Library | Constraint | Licence | Used by |
| --- | --- | --- | --- |
| pydantic | `>=2,<3` | MIT | `agent/`, `service/`, `platform/agent/` |
| requests | `>=2.31` / `==2.32.3` | Apache-2.0 | `agent/`, `service/`, `ui/`, `demo/`, `platform/agent/`, `platform/ingestion/` |
| PyYAML | `==6.0.2` | MIT | `service/`, `platform/agent/`, `platform/api/`, `platform/ingestion/` |
| psycopg[binary] | `==3.2.3` | LGPL-3.0-only (bundled `libpq`: PostgreSQL Licence) | `service/`, `platform/agent/`, `platform/ingestion/` |
| fastapi | `==0.115.6` | MIT | `service/`, `platform/api/` |
| uvicorn | `==0.34.0` | BSD-3-Clause | `service/`, `platform/api/` |
| streamlit | `>=1.38,<2` | Apache-2.0 | `ui/`, `demo/` |
| pytest | `==8.3.4` | MIT | `platform/ingestion/` (tests) |

Transitive dependencies listed in `THIRD_PARTY_LICENSES.md`: pydantic-core MIT,
annotated-types MIT, typing-extensions PSF-2.0, urllib3 MIT, certifi MPL-2.0,
charset-normalizer MIT, idna BSD-3-Clause, starlette BSD-3-Clause, anyio MIT, sniffio
MIT, click BSD-3-Clause, h11 MIT, pluggy MIT, iniconfig MIT, packaging
Apache-2.0 OR BSD-2-Clause.

Container and service components: `python:3.12-slim` (PSF-2.0 and Debian package
licences), Git (GPL-2.0-only; installed in the agent/service image), PostgreSQL
`16-alpine` (PostgreSQL Licence).

## Coding tools used

Not recorded in the repository or eval artifacts. No coding-assistant product,
configuration, or attribution file is present. Commit messages reference numbered
prompts (`Prompt 6`, `Prompt 8`), but no tool name. Based only on code and eval results,
the coding tools used cannot be declared.
