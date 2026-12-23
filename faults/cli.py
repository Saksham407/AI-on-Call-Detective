import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLATFORM = ROOT / "platform"
COMPOSE_DIR = Path(os.environ.get("FAULT_COMPOSE_DIR") or PLATFORM).resolve()
RUNTIME_REPO = ROOT / "runtime" / "platform-repo"
STATE_FILE = ROOT / "runtime" / "fault_state.json"
PYTHON = sys.executable

FAULTS = {
    "upstream_field_renamed": "schema",
    "sql_join_duplicates": "query",
    "revoked_db_permission": "database",
    "api_rate_limit_retries": "network",
    "bad_config_value": "configuration",
    "duplicate_malformed_source": "source_data",
    "holiday_false_alarm": "false_alarm",
    "gcp_storage_queue_degradation": "dependency",
    "ingestion_code_defect": "code",
    "network_connectivity_failure": "network",
    "job_crash_mid_run": "runtime",
}


def run(command, cwd=None, check=True, timeout=600, capture=True):
    result = subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        text=True,
        capture_output=capture,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
    )
    if check and result.returncode != 0:
        output = (result.stderr or "") + "\n" + (result.stdout or "")
        raise RuntimeError(
            f"command failed ({result.returncode}): {' '.join(str(part) for part in command)}\n{output.strip()}"
        )
    return result


def git(*args, check=True, capture=True):
    return run(
        [
            "git",
            "-C",
            str(ROOT),
            "-c",
            "core.autocrlf=input",
            "-c",
            "core.fileMode=false",
            *args,
        ],
        check=check,
        capture=capture,
    )


def _host_workspace_path():
    try:
        hostname = socket.gethostname()
        result = subprocess.run(
            ["docker", "inspect", hostname, "--format", "{{json .Mounts}}"],
            text=True,
            capture_output=True,
            timeout=30,
        )
        if result.returncode != 0:
            return None
        mounts = json.loads(result.stdout or "[]")
    except Exception:
        return None
    for mount in mounts:
        if not isinstance(mount, dict) or mount.get("Destination") != "/workspace":
            continue
        source = str(mount.get("Source") or "")
        if not source:
            continue
        match = re.match(r"^([A-Za-z]):[\\/](.*)$", source)
        if match:
            drive = match.group(1).lower()
            rest = match.group(2).replace("\\", "/")
            return f"/run/desktop/mnt/host/{drive}/{rest}"
        return source.rstrip("/")
    return None


def _compose_file_args():
    if not _root_compose_mode():
        return []
    host = _host_workspace_path()
    if not host or host == str(ROOT):
        return []

    def quoted(value):
        return json.dumps(value)

    override = f"""services:
  postgres:
    volumes:
      - type: bind
        source: {quoted(host + '/platform/warehouse/init')}
        target: /docker-entrypoint-initdb.d
        read_only: true
  pipeline:
    volumes:
      - type: bind
        source: {quoted(host + '/platform/artifacts')}
        target: /app/artifacts
  test:
    volumes:
      - type: bind
        source: {quoted(host + '/platform/artifacts')}
        target: /app/artifacts
      - type: bind
        source: {quoted(host)}
        target: /workspace
        read_only: true
  runtime-init:
    volumes:
      - type: bind
        source: {quoted(host)}
        target: /workspace
        read_only: true
      - type: bind
        source: {quoted(host + '/runtime')}
        target: /workspace/runtime
  agent-api:
    volumes:
      - type: bind
        source: {quoted(host)}
        target: /workspace
        read_only: true
      - type: bind
        source: {quoted(host + '/runtime/platform-repo')}
        target: /workspace/runtime/platform-repo
        read_only: true
      - type: bind
        source: {quoted(host + '/runtime/agent_runs')}
        target: /workspace/runtime/agent_runs
  demo-panel:
    volumes:
      - type: bind
        source: {quoted(host)}
        target: /workspace
      - type: bind
        source: /var/run/docker.sock
        target: /var/run/docker.sock
  agent:
    volumes:
      - type: bind
        source: {quoted(host)}
        target: /workspace
        read_only: true
"""
    path = Path(tempfile.gettempdir()) / "incident-agent-host-mounts.override.yml"
    path.write_text(override, encoding="utf-8")
    return ["-f", str(COMPOSE_DIR / "docker-compose.yml"), "-f", str(path)]


def docker(*args, check=True, timeout=600, capture=True):
    return run(
        ["docker", "compose", *_compose_file_args(), *args],
        cwd=COMPOSE_DIR,
        check=check,
        timeout=timeout,
        capture=capture,
    )


def _root_compose_mode():
    return COMPOSE_DIR != PLATFORM.resolve()


def _up_services():
    configured = [item for item in os.environ.get("FAULT_UP_SERVICES", "").split() if item]
    if configured:
        services = list(configured)
    elif _root_compose_mode():
        services = ["postgres", "carrier-api", "pipeline", "agent-api", "ui"]
    else:
        services = []
    if _root_compose_mode() and "runtime-init" not in services:
        services.append("runtime-init")
    return services


def wait_runtime_init(timeout=120):
    if not _root_compose_mode():
        return
    deadline = time.time() + timeout
    while time.time() < deadline:
        ids = docker("ps", "-a", "-q", "runtime-init", check=False).stdout.strip().splitlines()
        if not ids:
            return
        inspect = run(
            [
                "docker",
                "inspect",
                "--format",
                "{{.State.Status}}|{{.State.ExitCode}}",
                ids[0],
            ],
            check=False,
        ).stdout.strip()
        status, _, exit_code = inspect.partition("|")
        if status == "exited":
            if exit_code not in ("", "0"):
                logs = run(["docker", "logs", "--tail", "60", ids[0]], check=False).stdout
                raise RuntimeError(
                    f"runtime-init failed with exit code {exit_code}\n{logs.strip()}"
                )
            return
        if status in ("running", "created", "restarting"):
            time.sleep(0.5)
            continue
        return
    raise RuntimeError("runtime-init did not finish in time")


def patch_file(relative_path, old, new):
    path = PLATFORM / relative_path
    with path.open("r", encoding="utf-8") as handle:
        text = handle.read()
    if old not in text:
        raise RuntimeError(f"expected source fragment not found in {relative_path}")
    text = text.replace(old, new, 1)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def checkpoint_runtime_repo():
    result = run([PYTHON, str(PLATFORM / "scripts" / "init_platform_repo.py")], cwd=PLATFORM)
    return result.stdout


def clean_artifacts():
    artifacts = PLATFORM / "artifacts"
    if not artifacts.exists():
        artifacts.mkdir(parents=True, exist_ok=True)
    for entry in artifacts.iterdir():
        if entry.name == ".gitkeep":
            continue
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def clear_run_markers():
    artifacts = PLATFORM / "artifacts"
    for name in ("pipeline_status.json", "signals.jsonl"):
        path = artifacts / name
        if path.exists():
            path.unlink()


def _remove_readonly(func, path, _exc):
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        pass


def remove_runtime_repo():
    lock = RUNTIME_REPO.parent / ".init_platform_repo.lock"
    if lock.exists():
        lock.unlink()
    if RUNTIME_REPO.exists():
        shutil.rmtree(RUNTIME_REPO, onexc=_remove_readonly)


def pipeline_state():
    ids = docker("ps", "-a", "-q", "pipeline").stdout.strip().splitlines()
    if not ids:
        return "missing", "", ""
    container_id = ids[0]
    inspect = run(
        [
            "docker",
            "inspect",
            "--format",
            "{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.State.ExitCode}}",
            container_id,
        ]
    ).stdout.strip()
    parts = inspect.split("|")
    while len(parts) < 3:
        parts.append("")
    return parts[0], parts[1], parts[2]


def wait_pipeline_settled(timeout=150):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        status, health, exit_code = pipeline_state()
        last = (status, health, exit_code)
        if status == "running" and health == "healthy":
            return "healthy"
        if status == "exited":
            return f"exited:{exit_code}"
        time.sleep(1.0)
    raise RuntimeError(f"pipeline did not settle within {timeout}s: {last}")


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _platform_changes():
    output = git("status", "--porcelain", "--", "platform").stdout
    changes = []
    for line in output.splitlines():
        if not line.strip():
            continue
        status = line[:2]
        path_text = line[3:].strip()
        if " -> " in path_text:
            path_text = path_text.split(" -> ", 1)[1]
        if path_text.startswith('"') and path_text.endswith('"'):
            path_text = path_text[1:-1]
        path = Path(path_text)
        if path.parts and path.parts[0] == "platform":
            relative = path.relative_to(Path("platform")).as_posix()
        else:
            relative = path.as_posix()
        changes.append((status, relative))
    return changes


def _read_state():
    if not STATE_FILE.is_file():
        return None
    try:
        with STATE_FILE.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _write_state(files):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with STATE_FILE.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump({"active": True, "files": files}, handle, indent=2, sort_keys=True)


def _clear_state():
    if STATE_FILE.exists():
        STATE_FILE.unlink()


def _record_injected_files():
    files = []
    for status, relative in _platform_changes():
        path = PLATFORM / relative
        files.append(
            {
                "path": relative,
                "sha256": _sha256(path) if path.is_file() else None,
                "status": status,
            }
        )
    _write_state(files)


def _ensure_platform_safe_to_reset():
    changes = _platform_changes()
    if not changes:
        return
    state = _read_state()
    if not state or not state.get("active"):
        raise SystemExit(
            "Refusing to reset: platform/ has uncommitted changes not tracked by the fault "
            "harness. Commit or stash your work under platform/ before running reset."
        )
    recorded = {item["path"]: item.get("sha256") for item in state.get("files", [])}
    unexpected = []
    for _status, relative in changes:
        if relative not in recorded:
            unexpected.append(relative)
            continue
        path = PLATFORM / relative
        current = _sha256(path) if path.is_file() else None
        if current != recorded[relative]:
            unexpected.append(f"{relative} (changed after injection)")
    if unexpected:
        raise SystemExit(
            "Refusing to reset: platform/ has uncommitted changes that were not created by "
            "the active fault harness: "
            + ", ".join(sorted(set(unexpected)))
            + ". Commit or stash your work under platform/ before running reset."
        )


def reset():
    _ensure_platform_safe_to_reset()
    if _root_compose_mode():
        docker(
            "rm",
            "-s",
            "-f",
            "postgres",
            "carrier-api",
            "pipeline",
            "runtime-init",
            check=False,
            timeout=180,
        )
        project = os.environ.get("COMPOSE_PROJECT_NAME") or "incident-agent"
        run(["docker", "volume", "rm", "-f", f"{project}_postgres_data"], check=False)
    else:
        docker("down", "-v", "--remove-orphans", check=False, timeout=180)
    clean_artifacts()
    git("checkout", "HEAD", "--", "platform")
    git("clean", "-fd", "--", "platform", check=False)
    _clear_state()
    remove_runtime_repo()
    checkpoint_runtime_repo()
    up_services = _up_services()
    docker("up", "-d", "--build", "--wait", *up_services, timeout=600)
    wait_runtime_init()
    state = wait_pipeline_settled(timeout=60)
    print(f"baseline ready: pipeline={state}")


def apply_upstream_field_renamed():
    patch_file(
        "api/app/main.py",
        "def _page(items, cursor, limit):",
        "def _shipment_view(record):\n"
        "    view = dict(record)\n"
        "    if \"service_level\" in view:\n"
        "        view[\"service_tier\"] = view.pop(\"service_level\")\n"
        "    return view\n\n\n"
        "def _page(items, cursor, limit):",
    )
    patch_file(
        "api/app/main.py",
        "    return _page(dataset[\"shipments\"], cursor, limit)",
        "    return _page([_shipment_view(item) for item in dataset[\"shipments\"]], cursor, limit)",
    )
    patch_file(
        "api/app/main.py",
        "        if shipment[\"shipment_id\"] == shipment_id:\n            return shipment",
        "        if shipment[\"shipment_id\"] == shipment_id:\n            return _shipment_view(shipment)",
    )


def apply_sql_join_duplicates():
    faulty_mart = """TRUNCATE TABLE marts.daily_delivery_summary;

WITH base AS (
    SELECT
        (s.shipped_at AT TIME ZONE 'UTC')::date AS summary_date,
        s.carrier,
        s.service_level,
        s.shipment_id,
        s.is_delivered,
        s.is_on_time,
        s.is_delayed,
        s.actual_delivery_hours,
        COALESCE(
            bool_or(e.is_exception) OVER (PARTITION BY s.shipment_id),
            false
        ) AS has_exception
    FROM staging.stg_shipments s
    LEFT JOIN staging.stg_scan_events e ON e.shipment_id = s.shipment_id
)
INSERT INTO marts.daily_delivery_summary (
    summary_date,
    carrier,
    service_level,
    total_shipments,
    delivered_count,
    on_time_count,
    delayed_count,
    exception_count,
    exception_rate,
    on_time_rate,
    avg_delivery_hours,
    p90_delivery_hours
)
SELECT
    summary_date,
    carrier,
    service_level,
    COUNT(*) AS total_shipments,
    COUNT(*) FILTER (WHERE is_delivered) AS delivered_count,
    COUNT(*) FILTER (WHERE is_on_time) AS on_time_count,
    COUNT(*) FILTER (WHERE is_delayed) AS delayed_count,
    COUNT(*) FILTER (WHERE has_exception) AS exception_count,
    ROUND(
        COUNT(*) FILTER (WHERE has_exception)::numeric / NULLIF(COUNT(*), 0),
        4
    ) AS exception_rate,
    ROUND(
        COUNT(*) FILTER (WHERE is_on_time)::numeric
            / NULLIF(COUNT(*) FILTER (WHERE is_delivered), 0),
        4
    ) AS on_time_rate,
    ROUND(AVG(actual_delivery_hours)::numeric, 2) AS avg_delivery_hours,
    ROUND(
        (percentile_cont(0.9) WITHIN GROUP (ORDER BY actual_delivery_hours))::numeric,
        2
    ) AS p90_delivery_hours
FROM base
GROUP BY summary_date, carrier, service_level
ORDER BY summary_date, carrier, service_level;
"""
    target = PLATFORM / "warehouse" / "sql" / "20_marts.sql"
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(faulty_mart)


def apply_revoked_db_permission():
    docker(
        "exec",
        "-T",
        "postgres",
        "psql",
        "-U",
        "platform",
        "-d",
        "logistics",
        "-v",
        "ON_ERROR_STOP=1",
        "-c",
        "REVOKE INSERT ON TABLE raw.shipments FROM ingestion_app;",
    )


def apply_api_rate_limit_retries():
    patch_file(
        "api/app/main.py",
        "app = FastAPI(title=\"Mock Carrier Tracking API\", version=\"1.0.0\", lifespan=lifespan)\n",
        "app = FastAPI(title=\"Mock Carrier Tracking API\", version=\"1.0.0\", lifespan=lifespan)\n"
        "\n"
        "_REQUEST_BUCKETS = {}\n"
        "_RATE_LIMIT_PER_WINDOW = 6\n"
        "_RATE_WINDOW_SECONDS = 1.0\n"
        "\n"
        "\n"
        "@app.middleware(\"http\")\n"
        "async def _throttle(request, call_next):\n"
        "    import time\n"
        "\n"
        "    if request.url.path.startswith(\"/v1/\"):\n"
        "        bucket = int(time.monotonic() / _RATE_WINDOW_SECONDS)\n"
        "        key = (bucket, request.headers.get(\"authorization\", \"\"))\n"
        "        _REQUEST_BUCKETS[key] = _REQUEST_BUCKETS.get(key, 0) + 1\n"
        "        if _REQUEST_BUCKETS[key] > _RATE_LIMIT_PER_WINDOW:\n"
        "            return JSONResponse(\n"
        "                status_code=429,\n"
        "                content={\"detail\": \"request rate exceeded\"},\n"
        "                headers={\"Retry-After\": \"1\"},\n"
        "            )\n"
        "    return await call_next(request)\n",
    )


def apply_bad_config_value():
    patch_file(
        "config/pipeline.yaml",
        "  min_summary_rows: 100\n",
        "  min_summary_rows: 50000\n",
    )


def apply_duplicate_malformed_source():
    patch_file(
        "common/synthetic.py",
        "    return {\n        \"shipments\": shipments,\n        \"scans\": scans,",
        "    if shipments:\n"
        "        duplicate_shipment = dict(shipments[0])\n"
        "        shipments.insert(1, duplicate_shipment)\n"
        "        malformed = dict(shipments[0])\n"
        "        malformed[\"shipment_id\"] = \"shp-malformed-000001\"\n"
        "        malformed[\"order_id\"] = \"ord-malformed\"\n"
        "        malformed[\"tracking_number\"] = \"TRKMALFORMED\"\n"
        "        malformed[\"service_level\"] = None\n"
        "        malformed[\"recipient\"] = {\n"
        "            \"name\": \"\",\n"
        "            \"email\": \"not-an-email\",\n"
        "            \"phone\": \"123\",\n"
        "            \"address\": \"\",\n"
        "        }\n"
        "        malformed[\"declared_value_usd\"] = -1.0\n"
        "        shipments.insert(2, malformed)\n"
        "    if scans:\n"
        "        duplicate_scan = dict(scans[0])\n"
        "        scans.insert(1, duplicate_scan)\n"
        "    return {\n        \"shipments\": shipments,\n        \"scans\": scans,",
    )


def apply_holiday_false_alarm():
    patch_file(
        "config/pipeline.yaml",
        "  holiday_volume_factors: {}\n",
        "  holiday_volume_factors:\n    \"2026-12-18\": 0.10\n",
    )


def apply_gcp_storage_queue_degradation():
    patch_file(
        "ingestion/app/ingest.py",
        "        logger.info(\"postgres_healthy\", \"postgres connection verified\", {\"latency_ms\": pg_latency})\n",
        "        logger.info(\"postgres_healthy\", \"postgres connection verified\", {\"latency_ms\": pg_latency})\n"
        "        logger.warning(\n"
        "            \"storage_queue_degraded\",\n"
        "            \"simulated managed object storage and queue degradation: elevated latency and transient 503 responses\",\n"
        "            {\n"
        "                \"simulated\": True,\n"
        "                \"dependency\": \"managed_object_storage_and_queue\",\n"
        "                \"retry_attempts\": 3,\n"
        "                \"status_code\": 503,\n"
        "            },\n"
        "        )\n"
        "        record_service_health(\n"
        "            conn,\n"
        "            run_id,\n"
        "            \"object_storage_queue\",\n"
        "            \"unhealthy\",\n"
        "            1850.0,\n"
        "            {\n"
        "                \"simulated\": True,\n"
        "                \"degradation\": \"elevated latency and transient 503 responses\",\n"
        "                \"error_type\": \"ServiceUnavailable\",\n"
        "            },\n"
        "        )\n"
        "        conn.commit()\n"
        "        raise RuntimeError(\n"
        "            \"simulated managed object storage and queue degradation: backend unavailable after 3 retries\"\n"
        "        )\n",
    )


def apply_ingestion_code_defect():
    patch_file(
        "ingestion/app/ingest.py",
        "        clean.get(\"service_level\"),\n",
        "        clean[\"service_tier\"],\n",
    )


def apply_network_connectivity_failure():
    patch_file(
        "ingestion/app/client.py",
        "    def _get(self, path, params=None, authenticated=True):\n"
        "        url = f\"{self.base_url}{path}\"\n",
        "    def _get(self, path, params=None, authenticated=True):\n"
        "        if self.logger is not None:\n"
        "            self.logger.warning(\n"
        "                \"carrier_api_connectivity_failed\",\n"
        "                \"simulated network connectivity failure: connection refused\",\n"
        "                {\n"
        "                    \"simulated\": True,\n"
        "                    \"error_type\": \"ConnectionRefusedError\",\n"
        "                    \"path\": path,\n"
        "                },\n"
        "            )\n"
        "        raise CarrierAPIError(\n"
        "            \"simulated network connectivity failure: connection refused\"\n"
        "        )\n"
        "        url = f\"{self.base_url}{path}\"\n",
    )
    patch_file(
        "ingestion/app/ingest.py",
        "            {\"healthy\": api_ok, \"latency_ms\": api_latency, \"dataset\": api_details.get(\"dataset\")},\n",
        "            {\"healthy\": api_ok, \"latency_ms\": api_latency, \"dataset\": api_details.get(\"dataset\"), \"error\": api_details.get(\"error\")},\n",
    )


def apply_job_crash_mid_run():
    patch_file(
        "ingestion/app/ingest.py",
        "        transforms_started = time.perf_counter()\n",
        "        logger.error(\n"
        "            \"ingestion_crashed\",\n"
        "            \"simulated mid-run job crash: worker terminated before transforms\",\n"
        "            {\"simulated\": True, \"stage\": \"transforms\", \"error_type\": \"WorkerCrashed\"},\n"
        "        )\n"
        "        raise RuntimeError(\n"
        "            \"simulated mid-run job crash: ingestion worker terminated before transforms\"\n"
        "        )\n"
        "        transforms_started = time.perf_counter()\n",
    )


FAULT_HANDLERS = {
    "upstream_field_renamed": (apply_upstream_field_renamed, "files"),
    "sql_join_duplicates": (apply_sql_join_duplicates, "files"),
    "revoked_db_permission": (apply_revoked_db_permission, "restart"),
    "api_rate_limit_retries": (apply_api_rate_limit_retries, "files"),
    "bad_config_value": (apply_bad_config_value, "files"),
    "duplicate_malformed_source": (apply_duplicate_malformed_source, "files"),
    "holiday_false_alarm": (apply_holiday_false_alarm, "files"),
    "gcp_storage_queue_degradation": (apply_gcp_storage_queue_degradation, "files"),
    "ingestion_code_defect": (apply_ingestion_code_defect, "files"),
    "network_connectivity_failure": (apply_network_connectivity_failure, "files"),
    "job_crash_mid_run": (apply_job_crash_mid_run, "files"),
}


def inject(name):
    if name not in FAULT_HANDLERS:
        available = ", ".join(sorted(FAULT_HANDLERS))
        raise SystemExit(f"unknown fault '{name}'. available: {available}")
    reset()
    handler, mode = FAULT_HANDLERS[name]
    handler()
    _record_injected_files()
    clear_run_markers()
    if mode == "files":
        checkpoint_runtime_repo()
        docker("up", "-d", "--build", "--force-recreate", "carrier-api", "pipeline", timeout=600)
    else:
        docker("restart", "pipeline")
    state = wait_pipeline_settled()
    print(f"injection complete: pipeline={state}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fault harness for the local platform runtime.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    inject_parser = subparsers.add_parser("inject", help="apply a named fault to the running platform")
    inject_parser.add_argument("name", choices=sorted(FAULT_HANDLERS))
    subparsers.add_parser("reset", help="restore the clean baseline runtime")
    list_parser = subparsers.add_parser("list", help="list available fault identifiers")
    args = parser.parse_args(argv)
    if args.command == "inject":
        inject(args.name)
    elif args.command == "reset":
        reset()
    elif args.command == "list":
        for name in sorted(FAULT_HANDLERS):
            print(name)


if __name__ == "__main__":
    main()
