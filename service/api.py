import asyncio
import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from service.jobs import get_manager, load_lineage_document
from service.signals import load_available_signals, parse_signal_payload


app = FastAPI(title="Incident Agent API", version="1.0.0")


async def _read_payload(request: Request) -> Any:
    content_type = (request.headers.get("content-type") or "").lower()
    raw = await request.body()
    if not raw:
        raise HTTPException(status_code=400, detail="request body is required")
    if "application/json" in content_type:
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"invalid JSON: {exc}") from exc
    text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except ValueError:
        return text


def _submit(payload: Any, bundle_dir=None):
    manager = get_manager()
    try:
        job = manager.submit(payload, bundle_dir=bundle_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    snapshot = job.snapshot()
    return {
        "job_id": job.id,
        "status": job.status,
        "incident": snapshot["incident"],
        "signals": snapshot["signals"],
        "job_url": f"/jobs/{job.id}",
        "events_url": f"/jobs/{job.id}/events",
    }


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "incident-agent-api",
        "workspace_root": str(Path(os.environ.get("WORKSPACE_ROOT") or Path.cwd())),
    }


@app.get("/signals")
def list_signals(include_samples: bool = True):
    try:
        return load_available_signals(include_samples=include_samples)
    except Exception as exc:
        return {"signals": [], "samples": [], "error": f"{type(exc).__name__}: {exc}"}


@app.post("/signals", status_code=202)
async def receive_signal(request: Request, bundle_dir: str | None = None):
    payload = await _read_payload(request)
    return _submit(payload, bundle_dir=bundle_dir)


@app.post("/incidents", status_code=202)
async def receive_incident(request: Request, bundle_dir: str | None = None):
    payload = await _read_payload(request)
    return _submit(payload, bundle_dir=bundle_dir)


@app.post("/jobs", status_code=202)
async def create_job(request: Request, bundle_dir: str | None = None):
    payload = await _read_payload(request)
    return _submit(payload, bundle_dir=bundle_dir)


@app.get("/jobs")
def list_jobs():
    return {"jobs": get_manager().list()}


@app.get("/jobs/{job_id}")
def get_job(job_id: str):
    snapshot = get_manager().snapshot(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="job not found")
    return snapshot


@app.get("/jobs/{job_id}/diagnosis")
def get_job_diagnosis(job_id: str):
    snapshot = get_manager().snapshot(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="job not found")
    if snapshot["diagnosis"] is None:
        return JSONResponse(
            status_code=202,
            content={"status": snapshot["status"], "job_id": job_id},
        )
    return snapshot["diagnosis"]


@app.get("/jobs/{job_id}/trace")
def get_job_trace(job_id: str):
    snapshot = get_manager().snapshot(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="job not found")
    return {
        "job_id": job_id,
        "trace_id": snapshot["trace_id"],
        "events": snapshot["trace_events"],
    }


@app.get("/jobs/{job_id}/evidence/{evidence_id:path}")
def get_job_evidence(job_id: str, evidence_id: str):
    snapshot = get_manager().snapshot(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="job not found")
    for item in snapshot["evidence"]:
        if item.get("id") == evidence_id:
            return item
    raise HTTPException(status_code=404, detail="evidence not found")


@app.get("/jobs/{job_id}/events")
async def stream_job_events(job_id: str):
    manager = get_manager()
    if manager.get(job_id) is None:
        raise HTTPException(status_code=404, detail="job not found")

    async def generator():
        last_seq = -1
        last_status = None
        for _ in range(1200):
            snapshot = manager.snapshot(job_id)
            if snapshot is None:
                break
            for event in snapshot["trace_events"]:
                seq = event.get("seq")
                if isinstance(seq, int) and seq > last_seq:
                    last_seq = seq
                    yield (
                        "event: trace\n"
                        f"data: {json.dumps(event, sort_keys=True, default=str)}\n\n"
                    )
            if snapshot["status"] != last_status:
                last_status = snapshot["status"]
                yield (
                    "event: status\n"
                    f"data: {json.dumps({'job_id': job_id, 'status': last_status})}\n\n"
                )
            if snapshot["status"] in ("completed", "failed"):
                yield (
                    "event: done\n"
                    f"data: {json.dumps({'job_id': job_id, 'status': last_status})}\n\n"
                )
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(generator(), media_type="text/event-stream")


@app.get("/lineage")
def get_lineage():
    document = load_lineage_document()
    return {"available": bool(document), "document": document}


@app.post("/preview-incident")
async def preview_incident(request: Request):
    payload = await _read_payload(request)
    try:
        incident = parse_signal_payload(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"incident": incident}
