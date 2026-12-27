"""State and fault-process runner for the isolated port 8502 test lab."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FAILURE_NODE = {
    "schema": "source",
    "network": "source",
    "source_data": "source",
    "dependency": "ingestion",
    "code": "ingestion",
    "runtime": "ingestion",
    "database": "postgres",
    "query": "warehouse",
    "configuration": "quality",
    "false_alarm": "monitor",
}

PIPELINE_NODES = [
    {"id": "source", "label": "Carrier API", "detail": "Source data"},
    {"id": "ingestion", "label": "Ingestion", "detail": "Loads and transforms"},
    {"id": "postgres", "label": "Database", "detail": "PostgreSQL storage"},
    {"id": "warehouse", "label": "Warehouse", "detail": "Staging and marts"},
    {"id": "quality", "label": "Quality gate", "detail": "Checks and rules"},
    {"id": "monitor", "label": "Monitor", "detail": "Signals and alerts"},
]

PIPELINE_EDGES = [
    {"from": "source", "to": "ingestion"},
    {"from": "ingestion", "to": "postgres"},
    {"from": "postgres", "to": "warehouse"},
    {"from": "warehouse", "to": "quality"},
    {"from": "quality", "to": "monitor"},
]

TEST_LAB_NOTE = (
    "Test lab only. This panel breaks the pipeline on purpose. "
    "The incident agent has no connector or route to this panel and cannot reach it."
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


ACRONYMS = {
    "api": "API",
    "gcp": "GCP",
    "sql": "SQL",
    "db": "database",
}


def _humanize(value: str) -> str:
    words = []
    for word in str(value or "").replace("_", " ").split():
        lower = word.lower()
        if lower in ACRONYMS:
            words.append(ACRONYMS[lower])
        else:
            words.append(word)
    text = " ".join(words)
    return text[:1].upper() + text[1:] if text else "Other"


def _load_fault_mapping(faults_cli: Path) -> dict[str, str]:
    try:
        tree = ast.parse(faults_cli.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(target, ast.Name) and target.id == "FAULTS" for target in node.targets):
            continue
        try:
            value = ast.literal_eval(node.value)
        except (ValueError, SyntaxError):
            return {}
        if isinstance(value, dict):
            return {str(key): str(item) for key, item in value.items()}
    return {}


def _group_faults(mapping: dict[str, str]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for name, failure_class in sorted(mapping.items()):
        grouped.setdefault(failure_class, []).append(
            {
                "name": name,
                "label": _humanize(name),
                "failure_class": failure_class,
                "node": FAILURE_NODE.get(failure_class, "ingestion"),
                "simulated": True,
            }
        )
    groups = []
    for failure_class in sorted(grouped):
        groups.append(
            {
                "failure_class": failure_class,
                "label": _humanize(failure_class),
                "faults": grouped[failure_class],
            }
        )
    return groups


class PanelState:
    def __init__(self, workspace_root: Path, faults_cli: Path | None = None):
        self.workspace_root = Path(workspace_root).resolve()
        self.faults_cli = Path(faults_cli or self.workspace_root / "faults" / "cli.py")
        self.lock = threading.RLock()
        self.fault_map = _load_fault_mapping(self.faults_cli)
        self.groups = _group_faults(self.fault_map)
        self.active_fault: str | None = None
        self.job = self._idle_job()
        self._started_wall = 0.0
        self._started_monotonic = 0.0

    @staticmethod
    def _idle_job() -> dict[str, Any]:
        return {
            "busy": False,
            "action": None,
            "fault": None,
            "phase": "Ready.",
            "started_at": None,
            "finished_at": None,
            "elapsed_ms": 0,
            "error": None,
            "details": "",
            "success": None,
            "exit_code": None,
        }

    def _fault_label(self, name: str | None) -> str:
        return _humanize(name) if name else "fault"

    def _fault_env(self) -> dict[str, str]:
        env = dict(os.environ)
        compose = self.workspace_root / "docker-compose.yml"
        if "FAULT_COMPOSE_DIR" not in env and compose.is_file():
            env["FAULT_COMPOSE_DIR"] = str(self.workspace_root)
        if "FAULT_UP_SERVICES" not in env and env.get("FAULT_COMPOSE_DIR") == str(self.workspace_root):
            env["FAULT_UP_SERVICES"] = "postgres carrier-api pipeline runtime-init agent-api ui"
        return env

    def _read_json(self, path: Path) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _pipeline_status(self) -> dict[str, Any]:
        data = self._read_json(self.workspace_root / "platform" / "artifacts" / "pipeline_status.json")
        return data if isinstance(data, dict) else {}

    def _latest_signal(self) -> dict[str, Any] | None:
        path = self.workspace_root / "platform" / "artifacts" / "signals.jsonl"
        try:
            lines = [line.strip() for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
        except OSError:
            return None
        for line in reversed(lines):
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            return {
                "id": item.get("id") or item.get("signal_id"),
                "name": item.get("name") or item.get("metric_name") or item.get("event") or "Signal",
                "service": item.get("service"),
                "asset": item.get("asset"),
                "timestamp": item.get("timestamp") or item.get("ts") or item.get("emitted_at"),
                "severity": item.get("severity"),
            }
        return None

    def _fault_state_active(self) -> bool:
        data = self._read_json(self.workspace_root / "runtime" / "fault_state.json")
        return bool(isinstance(data, dict) and data.get("active"))

    def _fault_node(self, fault_name: str | None) -> str | None:
        if not fault_name:
            return None
        for group in self.groups:
            for fault in group.get("faults") or []:
                if fault.get("name") == fault_name:
                    return fault.get("node")
        return None

    def _node_label(self, fault_name: str | None) -> str:
        node_id = self._fault_node(fault_name)
        for node in PIPELINE_NODES:
            if node["id"] == node_id:
                return node["label"]
        return "pipeline stage"

    def pipeline_caption(self, job: dict[str, Any], active_fault: str | None, health: dict[str, Any]) -> str:
        status = str(health.get("status") or "").strip().lower()
        verified = status if status in {"succeeded", "failed"} else "unknown"
        busy = bool(job.get("busy"))
        if busy and job.get("action") == "inject":
            return (
                f"Injecting simulated fault {self._fault_label(job.get('fault'))}: "
                f"lighting up {self._node_label(job.get('fault'))} as the broken stage."
            )
        if busy and job.get("action") == "reset":
            return "Resetting the baseline: healing the pipeline stages."
        if active_fault:
            return (
                f"Simulated fault active: {self._fault_label(active_fault)} breaks "
                f"{self._node_label(active_fault)}. Pipeline status: {verified}."
            )
        if verified == "succeeded":
            return "Pipeline connected and healthy at every stage shown."
        if verified == "failed":
            return "Pipeline failed. Check the health panel for the failing check."
        return "Pipeline health unknown: status could not be verified."

    def health(self) -> dict[str, Any]:
        status = self._pipeline_status()
        checks = status.get("checks") if isinstance(status.get("checks"), dict) else {}
        monitor = status.get("monitor") if isinstance(status.get("monitor"), dict) else {}
        ingestion = status.get("ingestion") if isinstance(status.get("ingestion"), dict) else {}
        return {
            "status": status.get("status") or "missing",
            "updated_at": status.get("updated_at"),
            "pipeline": status.get("pipeline"),
            "duration_ms": status.get("duration_ms"),
            "checks": checks,
            "signals_emitted": monitor.get("signals_emitted"),
            "run_id": ingestion.get("run_id"),
            "fault_active_on_disk": self._fault_state_active(),
        }

    def state_payload(self, console_url: str) -> dict[str, Any]:
        with self.lock:
            job = dict(self.job)
            active_fault = self.active_fault
        health = self.health()
        return {
            "job": job,
            "active_fault": active_fault,
            "active_fault_label": self._fault_label(active_fault) if active_fault else None,
            "fault_groups": self.groups,
            "pipeline_nodes": PIPELINE_NODES,
            "pipeline_edges": PIPELINE_EDGES,
            "health": health,
            "pipeline_caption": self.pipeline_caption(job, active_fault, health),
            "latest_signal": self._latest_signal(),
            "console_url": console_url,
            "note": TEST_LAB_NOTE,
        }

    def start_inject(self, fault_name: str) -> tuple[int, str, dict[str, Any] | None]:
        name = str(fault_name or "").strip()
        with self.lock:
            if self.job["busy"]:
                return 409, "A pipeline job is already running.", None
            if name not in self.fault_map:
                return 400, "Unknown fault.", None
            label = self._fault_label(name)
            self.active_fault = name
            self._started_wall = time.time()
            self._started_monotonic = time.monotonic()
            self.job = {
                "busy": True,
                "action": "inject",
                "fault": name,
                "phase": f"Preparing a clean baseline before injecting {label}.",
                "started_at": _utc_now(),
                "finished_at": None,
                "elapsed_ms": 0,
                "error": None,
                "details": "",
                "success": None,
                "exit_code": None,
            }
            thread = threading.Thread(target=self._run_job, args=("inject", name), daemon=True)
            thread.start()
            return 202, "", None

    def start_reset(self) -> tuple[int, str]:
        with self.lock:
            if self.job["busy"]:
                return 409, "A pipeline job is already running."
            self._started_wall = time.time()
            self._started_monotonic = time.monotonic()
            self.job = {
                "busy": True,
                "action": "reset",
                "fault": None,
                "phase": "Resetting the platform to the clean baseline.",
                "started_at": _utc_now(),
                "finished_at": None,
                "elapsed_ms": 0,
                "error": None,
                "details": "",
                "success": None,
                "exit_code": None,
            }
            thread = threading.Thread(target=self._run_job, args=("reset", None), daemon=True)
            thread.start()
            return 202, ""

    def _update_progress(self, action: str, fault: str | None, started_wall: float) -> None:
        label = self._fault_label(fault)
        status_path = self.workspace_root / "platform" / "artifacts" / "pipeline_status.json"
        fault_state_path = self.workspace_root / "runtime" / "fault_state.json"
        status = self._pipeline_status()
        status_value = status.get("status") or "unknown"
        try:
            status_fresh = status_path.is_file() and status_path.stat().st_mtime >= started_wall - 1
        except OSError:
            status_fresh = False
        fault_state_exists = fault_state_path.is_file()
        if action == "inject":
            if not fault_state_exists:
                phase = f"Resetting the baseline and applying {label}."
            elif status_fresh:
                phase = f"Pipeline run finished with {status_value}. Finishing up."
            else:
                phase = "Fault applied. Rebuilding services and waiting for the pipeline to settle."
        else:
            if not fault_state_exists:
                if status_fresh:
                    phase = f"Baseline pipeline finished with {status_value}. Finishing up."
                else:
                    phase = "Rebuilding services for the clean baseline."
            else:
                phase = "Resetting platform data and services."
        elapsed_ms = int(max(0.0, time.monotonic() - self._started_monotonic) * 1000)
        with self.lock:
            if self.job.get("busy"):
                self.job["phase"] = phase
                self.job["elapsed_ms"] = elapsed_ms

    def _run_job(self, action: str, fault: str | None) -> None:
        args = ["inject", fault] if action == "inject" else ["reset"]
        command = [sys.executable, str(self.faults_cli), *args]
        started_wall = self._started_wall
        output_lines: list[str] = []
        error_short = (
            "Injection failed. The pipeline may need a reset; open details for the error."
            if action == "inject"
            else "Reset failed. Open details for the error."
        )
        returncode = 1
        output = ""
        try:
            process = subprocess.Popen(
                command,
                cwd=str(self.workspace_root),
                env=self._fault_env(),
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )

            def read_output() -> None:
                assert process.stdout is not None
                for line in process.stdout:
                    output_lines.append(line.rstrip("\n"))
                    with self.lock:
                        if self.job.get("busy"):
                            self.job["details"] = "\n".join(output_lines)[-20000:]

            reader = threading.Thread(target=read_output, daemon=True)
            reader.start()
            while process.poll() is None:
                self._update_progress(action, fault, started_wall)
                time.sleep(0.4)
            returncode = process.wait()
            reader.join(timeout=2)
            output = "\n".join(output_lines).strip()
            if returncode == 0:
                status_value = (self._pipeline_status().get("status") or "unknown")
                if action == "inject":
                    phase = f"Injection complete. Pipeline is {status_value}."
                    active_fault = fault
                else:
                    phase = f"Baseline restored. Pipeline is {status_value}."
                    active_fault = None
                with self.lock:
                    self.active_fault = active_fault
                    self.job.update(
                        {
                            "busy": False,
                            "phase": phase,
                            "finished_at": _utc_now(),
                            "elapsed_ms": int(max(0.0, time.monotonic() - self._started_monotonic) * 1000),
                            "error": None,
                            "details": output,
                            "success": True,
                            "exit_code": 0,
                        }
                    )
            else:
                with self.lock:
                    if action == "inject":
                        self.active_fault = None
                    self.job.update(
                        {
                            "busy": False,
                            "phase": "Injection failed." if action == "inject" else "Reset failed.",
                            "finished_at": _utc_now(),
                            "elapsed_ms": int(max(0.0, time.monotonic() - self._started_monotonic) * 1000),
                            "error": error_short,
                            "details": output or f"Command exited with status {returncode}.",
                            "success": False,
                            "exit_code": returncode,
                        }
                    )
        except Exception as exc:  # noqa: BLE001
            message = f"{type(exc).__name__}: {exc}"
            with self.lock:
                if action == "inject":
                    self.active_fault = None
                self.job.update(
                    {
                        "busy": False,
                        "phase": "Injection failed." if action == "inject" else "Reset failed.",
                        "finished_at": _utc_now(),
                        "elapsed_ms": int(max(0.0, time.monotonic() - self._started_monotonic) * 1000),
                        "error": error_short,
                        "details": message,
                        "success": False,
                        "exit_code": 1,
                    }
                )
