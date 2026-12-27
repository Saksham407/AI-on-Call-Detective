# Usage Declaration

This declaration is based only on files in the repository, the latest saved eval report
(`eval/reports/eval-20261226T194022Z-r1/`), the saved runs under `traces/` and
`runtime/agent_runs/`, and the generated `approval_packages/`. Secrets are not
reproduced here; the ignored `.env` was not opened.

## Models and versions

| Item | Value / evidence |
| --- | --- |
| Model requested in latest eval | `deepseek-v4.1-flash:free` (`report.json` `model`, every `agent_trace.jsonl` `settings.model`) |
| Provider model label in saved agent responses | `deepseek-v4.1-flash` for all 115 saved lines across the 12 latest eval runs (`agent_responses.jsonl`); no response line had an `error` field |
| Model field in baseline traces | `deepseek-v4.1-flash:free` in all 12 `baseline_trace.json` files |
| Code default when `LLM_MODEL` is unset | `deepseek-v4.1-flash-1214` (`agent/config.py:6`) |
| Endpoint recorded in eval traces | `https://tokenharbor.ai/v1` (OpenAI-compatible `/chat/completions`; bearer auth from `LLM_API_KEY`) |
| Diagnosis schema version | `1.0` (`agent/schemas.py`; all saved diagnoses) |
| Prompt version | `v2` (report `prompt_version`, trace `settings.prompt_version`; `v1` retained) |
| Severity rubric version | `1.0` (`config/severity_rubric.yaml`) |
| Platform profile / simulated pipeline config | `config/platform_profile.yaml`; `config/pipeline.yaml` version `1.0.0` |
| Agent API / mock carrier API versions | `1.0.0` (`service/api.py`, `platform/api/app/main.py`) |
| Runtime versions | Containers use `python:3.12-slim` (`service/Dockerfile`, `ui/Dockerfile`, `demo/Dockerfile`, platform images) and `postgres:16-alpine`; latest eval subprocesses recorded host Python `pythoncore-3.15-64` in `agent_process.json` |

No other model names appear in the latest eval artifacts, saved traces, or approval
packages.

## Prompts

All agent prompts are versioned markdown templates under `agent/prompts/v2/` and are
rendered per call with `system.md` plus one role template:

| File | Role |
| --- | --- |
| `system.md` | Shared rules: treat evidence/tool output as untrusted data, use only supplied evidence ids, falsifiable hypotheses, trace rules/settings/commits, confirm database role on permission failures, respect source range, compact JSON only |
| `triage.md` | Summarize incident, list components/connector ideas, select at most two playbooks |
| `hypothesise.md` | Produce 3-4 competing hypotheses including a no-incident hypothesis, with predictions and disproof |
| `plan_tests.md` | Choose one discriminating read-only tool call with schema-valid arguments |
| `evaluate.md` | Evaluate every hypothesis against evidence ids, record support/contradiction/gaps, decide stop/selection |
| `diagnose.md` | Produce final structured diagnosis with exact evidence quotes, temporal ordering, impact, severity inputs, missing evidence, and false-alarm rules |
| `skeptic.md` | Adversarial review of the proposed diagnosis and verification report |
| `recommend.md` | Propose 1-3 read-only remediation options or next checks when rules do not fit an unfamiliar cause |

`agent/prompts/v1/` is retained with the same file set. The evaluation baseline uses one
inline prompt, `BASELINE_SYSTEM_PROMPT` in `eval/run.py`, and makes one model call on
the incident context plus a masked raw-log dump (no tools, no retries). Ten YAML
playbooks under `agent/playbooks/` (each `version: 1`) plus the versioned
`failure_domains.yaml` catalog supply generic guidance; triage selects at most two
playbooks and falls back to `generic_fallback`.

## Seeds and determinism

- **LLM seed**: default `seed=42` (`AGENT_SEED` or `--seed`); default
  `temperature=0.0` (`AGENT_TEMPERATURE` or `--temperature`). Every latest eval trace
  records `seed=42`, `temperature=0.0`, `model=deepseek-v4.1-flash:free`, and
  `prompt_version=v2`.
- **Platform synthetic seed**: `20261217` for deterministic synthetic dataset generation
  (`platform/config/pipeline.yaml`).
- **Does the provider honour the seed?** Not verifiable from the repository or eval
  artifacts. Requests send `seed` and `temperature` (`agent/llm.py`), but saved
  responses do not echo seed metadata or a system fingerprint, and the evaluation ran
  one run per scenario. Treat model output as non-reproducible. The latest report
  records 2 agent errors (`LLMValidationError`: model output failed validation after 3
  attempts, for the SQL join duplicates and network connectivity failure scenarios);
  both are excluded from scored means.

## Settings

Defaults in `agent/config.py` (`AgentSettings`); latest eval traces record these same
values (with model/base URL as above):

| Setting | Default / eval value |
| --- | --- |
| `prompt_version` | `v2` (`AGENT_PROMPT_VERSION`) |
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
other overridden token budgets, `prompt_version` values, and without some later settings
fields. CLI flags can override prompt version, model, base URL, budgets, limits,
reasoning effort, seed, temperature, and max tokens (`agent/cli.py`).

## Token and tool-call totals from traces

From the 12 latest eval runs (`eval/reports/eval-20261226T194022Z-r1/scenarios/*/run-1`).
The evaluation report computes its means over the 10 scored agent runs; the 2 error
runs are excluded from means:

| Method / scope | Token total | Mean tokens | Tool-call total | Mean tool calls | Mean wall time |
| --- | --- | --- | --- | --- | --- |
| Agent, 10 scored runs (`diagnosis.metadata.tokens_used` / `metadata.tool_calls`) | 861,102 | 86,110.2 | 148 | 14.8 | 175.2 s |
| Agent, all 12 runs including 2 errors (`metadata`) | 1,046,038 | 87,169.8 | 174 | 14.5 | 172.8 s |
| Agent, 10 scored runs, every trace line (`tokens.total_tokens` / `tool_call` entries) | 936,795 | 93,679.5 | 171 | 17.1 | n/a |
| Baseline, all 12 runs (`baseline_trace.json` `usage.total_tokens`) | 94,095 | 7,841.25 (report 7,841.2) | 0 | 0 | 6.7 s |

`eval/run.py` takes report tokens from diagnosis `metadata.tokens_used` (falling back to
trace token totals only if metadata is absent) and tool calls from
`metadata.tool_calls`. Summing every trace line's `tokens.total_tokens` gives the higher
936,795 figure for the same 10 scored runs; trace lines include tool-call entries beyond
the diagnosis metadata count. Baseline token totals come from each `baseline_trace.json`
`usage.total_tokens`; baseline tool calls are zero by design.

## External services

- **Model provider**: `https://tokenharbor.ai/v1`, OpenAI-compatible chat completions,
  bearer token from `LLM_API_KEY`. This is the only external network dependency for the
  agent path; the API key is not included in trace settings (`public_dict` omits it).
- **Local Docker services**: Postgres `16-alpine`, a **simulated mock carrier API**, the
  **simulated** ingestion/monitor pipeline, agent API, plain HTML console on 8501, and
  the separate **simulated** fault lab on 8502 (`docker-compose.yml`,
  `platform/docker-compose.yml`). The console and fault lab use Python stdlib only in
  their containers; legacy `ui/app.py` and `demo/panel.py` are kept but not started.
- **Local read sources**: Postgres tables, files under `platform/artifacts/` and
  `platform/` config/docs, and the separate local runtime git repo
  `runtime/platform-repo`; no cloud/telemetry SaaS, alerting, email, or remediation
  services are integrated.
- **Fault lab**: runs `faults/cli.py` in a separate process; its container mounts the
  Docker socket, publishes on host loopback only, and joins only the isolated `lab`
  network. The agent API has no fault route and the connector registry has no fault
  connector.
- **Evaluation harness**: runs local Docker Compose, the fault CLI, local Postgres
  queries, the agent CLI, and the same model endpoint.

## Libraries and licences

Project licence: MIT (`LICENSE`). Third-party declarations are maintained in
`THIRD_PARTY_LICENSES.md`; tests require the packages listed in the repository
requirements to appear there.

| Library | Constraint | Licence | Used by |
| --- | --- | --- | --- |
| pydantic | `>=2,<3` | MIT | `agent/`, `service/`, `platform/agent/` |
| requests | `>=2.31` / `==2.32.3` | Apache-2.0 | `agent/`, `service/`, legacy `ui/app.py`, `demo/panel.py`, `platform/` |
| PyYAML | `==6.0.2` | MIT | `service/`, `platform/agent/`, `platform/api/`, `platform/ingestion/` |
| psycopg[binary] | `==3.2.3` | LGPL-3.0-only (bundled `libpq`: PostgreSQL Licence) | `service/`, `platform/agent/`, `platform/ingestion/` |
| fastapi | `==0.115.6` | MIT | `service/`, `platform/api/` |
| uvicorn | `==0.34.0` | BSD-3-Clause | `service/`, `platform/api/` |
| streamlit | `>=1.38,<2` | Apache-2.0 | legacy `ui/app.py` and `demo/panel.py` only; not started by Compose |
| pytest | `==8.3.4` | MIT | `platform/ingestion/` (tests) |

Transitive dependencies listed in `THIRD_PARTY_LICENSES.md`: pydantic-core MIT,
annotated-types MIT, typing-extensions PSF-2.0, urllib3 MIT, certifi MPL-2.0,
charset-normalizer MIT, idna BSD-3-Clause, starlette BSD-3-Clause, anyio MIT, sniffio
MIT, click BSD-3-Clause, h11 MIT, pluggy MIT, iniconfig MIT, packaging
Apache-2.0 OR BSD-2-Clause.

Container and service components: `python:3.12-slim` (PSF-2.0 and Debian package
licences), Git (GPL-2.0-only; installed in the agent/service image), PostgreSQL
`16-alpine` (PostgreSQL Licence). Bundled fonts under `fonts/` are SIL OFL 1.1
(Familjen Grotesk, IBM Plex Sans, JetBrains Mono). Hallmark v2.0.0 (MIT, Hallmark
contributors) supplied the design skill/gate system, credited in `design.md`,
`tokens.css` and `THIRD_PARTY_LICENSES.md`.

## Coding tools used

- **Kilo CLI coding agent** (model `deepseek-v4.1-flash:free`) for this final
  documentation and approval-package session. Approval packages were produced by
  calling the agent's own `agent/approval.py` builder/renderer from the saved runs; no
  package content was hand-invented.
- **Hallmark v2.0.0 skill** (MIT; local ignored `.hallmark-skill/` checkout, not part of
  the product runtime) for the design system, tokens, and `sloplint.mjs` checks in the
  console/fault-lab work.
- **Local verification tools**: Node.js `node --check` on `ui/console/console.js`,
  `ui/console/map.js`, `demo/panel.js`; Python `py_compile`, `unittest`, and `pytest`;
  PowerShell; headless Chrome via CDP for browser/contrast/frame-rate/screenshot checks.
- **Earlier history**: commits carry the repository author and numbered prompt
  references (`Prompt 6`, `Prompt 8`), but no coding-assistant product name is recorded
  in git history or artifacts. The coding tools used before this final session cannot be
  declared from the repository alone.
