from contextlib import asynccontextmanager
import os

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse

from common.config import load_config
from common.synthetic import generate_dataset

CONFIG = load_config()
API_CONFIG = CONFIG["carrier_api"]
DATASET = {}


def _load_dataset():
    global DATASET
    if not DATASET:
        DATASET = generate_dataset(CONFIG)
    return DATASET


def _expected_token():
    token_env = API_CONFIG.get("token_env", "CARRIER_API_TOKEN")
    token = os.environ.get(token_env)
    if not token:
        raise RuntimeError(f"{token_env} is not configured")
    return token


def _require_auth(authorization):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    supplied = authorization.split(" ", 1)[1].strip()
    expected = _expected_token()
    if len(supplied) != len(expected) or not all(a == b for a, b in zip(supplied, expected)):
        raise HTTPException(status_code=403, detail="invalid bearer token")


def _page(items, cursor, limit):
    total = len(items)
    start = cursor
    if start < 0 or start > total:
        raise HTTPException(status_code=400, detail="invalid cursor")
    bounded_limit = max(1, min(limit, 1000))
    end = min(start + bounded_limit, total)
    next_cursor = str(end) if end < total else None
    return {"items": items[start:end], "next_cursor": next_cursor, "total": total}


@asynccontextmanager
async def lifespan(app):
    _load_dataset()
    _expected_token()
    yield


app = FastAPI(title="Mock Carrier Tracking API", version="1.0.0", lifespan=lifespan)


@app.get("/health")
def health():
    dataset = _load_dataset()
    meta = dataset["metadata"]
    return {
        "status": "ok",
        "service": "carrier-api",
        "version": "1.0.0",
        "token_configured": bool(os.environ.get(API_CONFIG.get("token_env", "CARRIER_API_TOKEN"))),
        "dataset": {
            "seed": meta["seed"],
            "start_date": meta["start_date"],
            "end_date": meta["end_date"],
            "shipments": meta["shipment_count"],
            "scans": meta["scan_count"],
        },
    }


@app.get("/")
def root():
    return {
        "service": "carrier-api",
        "endpoints": ["/health", "/v1/shipments", "/v1/scans"],
    }


@app.get("/v1/shipments")
def list_shipments(
    cursor: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    dataset = _load_dataset()
    return _page(dataset["shipments"], cursor, limit)


@app.get("/v1/shipments/{shipment_id}")
def get_shipment(shipment_id: str, authorization: str | None = Header(default=None)):
    _require_auth(authorization)
    dataset = _load_dataset()
    for shipment in dataset["shipments"]:
        if shipment["shipment_id"] == shipment_id:
            return shipment
    raise HTTPException(status_code=404, detail="shipment not found")


@app.get("/v1/shipments/{shipment_id}/scans")
def get_shipment_scans(shipment_id: str, authorization: str | None = Header(default=None)):
    _require_auth(authorization)
    dataset = _load_dataset()
    scans = [scan for scan in dataset["scans"] if scan["shipment_id"] == shipment_id]
    return {"items": scans, "total": len(scans), "next_cursor": None}


@app.get("/v1/scans")
def list_scans(
    cursor: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    authorization: str | None = Header(default=None),
):
    _require_auth(authorization)
    dataset = _load_dataset()
    return _page(dataset["scans"], cursor, limit)


@app.exception_handler(RuntimeError)
def runtime_error_handler(request, exc):
    return JSONResponse(status_code=503, content={"status": "error", "detail": str(exc)})
