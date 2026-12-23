# Incident Agent

Single-incident diagnosis agent with a Streamlit UI, a FastAPI signal API, a CLI that
accepts any Signal JSON, and a separate fault-injection demo panel. Diagnosis logic lives
in `agent/` and is unchanged.

## Quickstart (from the repository root)

```bash
docker compose up --build
```

This starts the platform data plane, the agent API, the Streamlit UI, and the separate
demo panel:

| Service | URL / purpose |
| --- | --- |
| UI | http://localhost:8501 |
| Agent API | http://localhost:8080 (docs at `/docs`) |
| Fault demo panel | http://localhost:8502 |
| Carrier API | http://localhost:8000 |
| Postgres | `localhost:55432` |

The UI can pick a live monitor signal, pick a sample signal from `examples/signals/`, or
accept any pasted/uploaded Signal JSON. While the agent runs, the UI polls the job and
streams trace events live, then shows the hypothesis board (supported / refuted), timeline,
lineage graph, causal chain with clickable evidence, confidence reasons, missing evidence,
and an evidence inspector.

Set `LLM_API_KEY`, `LLM_BASE_URL`, and `LLM_MODEL` in the environment or in the ignored
root `.env` for model-backed diagnosis. Never commit `.env`.

## Accept any Signal JSON

### CLI

```bash
python -m service.cli --signal-file examples/signals/pipeline_api_retry_events.json \
  --diagnosis-out runtime/diagnosis.json --trace-out runtime/trace.jsonl

python -m service.cli --signal-json '{"name":"delivery.on_time_rate","service":"logistics-pipeline","timestamp":"2026-12-18T00:00:00Z","value":0.61,"attributes":{"severity":"critical","message":"on-time rate dropped"}}'

cat signal.json | python -m service.cli --print-incident
```

`service.cli` accepts a single Signal object, a list of Signal objects, JSON Lines, and
wrappers such as `{"signal": ...}`, `{"signals": [...]}`, or `{"alerts": [...]}`. Agent
CLI flags (`--bundle-dir`, `--replay-from`, `--model`, `--diagnosis-out`, `--trace-out`,
etc.) pass through. Use `--print-incident` to inspect the derived incident context without
calling a model. Existing `python -m agent ...` usage still works.

### HTTP

```bash
curl -X POST http://localhost:8080/signals \
  -H 'Content-Type: application/json' \
  --data @examples/signals/pipeline_api_retry_events.json
```

The response returns `job_id`, the derived `incident`, and a `job_url`. The same payload
works with `POST /jobs` and `POST /incidents`; `POST /preview-incident` only returns the
derived incident. `text/plain` request bodies are accepted as JSON or JSON Lines.

Useful endpoints:

- `GET /health`
- `GET /signals` - live monitor signals from the read-only database/artifacts plus samples
- `POST /signals` - submit any Signal JSON (HTTP 202 + job id)
- `GET /jobs` and `GET /jobs/{job_id}` - live snapshot: trace events, hypotheses, evidence,
  lineage, diagnosis
- `GET /jobs/{job_id}/events` - Server-Sent Events stream of trace events and status
- `GET /jobs/{job_id}/diagnosis`, `/trace`, `/evidence/{evidence_id}`
- `GET /lineage` - platform lineage document

## Fault injection demo panel

Fault controls are deliberately isolated in `demo/panel.py` (http://localhost:8502). The
agent API has no fault route, and the agent connector registry has no connector that can
reach the panel or the fault harness. The panel runs `python faults/cli.py list|inject|reset`
as a separate process.

The panel container mounts the workspace and the Docker socket so it can call the harness.
On Docker Desktop, if nested Compose cannot resolve container-side bind mount paths, run
the panel on the host with the same commands:

```bash
python -m streamlit run demo/panel.py --server.port 8502
```

## Tests

```bash
python -m unittest discover -s tests -v
```

`tests/` covers the existing diagnosis pipeline plus the new Signal JSON normalization,
CLI, API/job snapshot, and UI helper behavior.

## Plugging in a new data source

See [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md).
