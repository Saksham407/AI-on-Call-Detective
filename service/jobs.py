import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from agent.config import AgentSettings
from agent.lineage import walk_lineage
from agent.platform_profile import load_platform_profile
from agent.preflight import DatabasePreflightError
from agent.state_machine import AgentError, IncidentAgent
from safety.masking import redact_text
from safety.paths import PathAccessError, resolve_bundle_dir
from service.signals import parse_signal_payload

try:
    import yaml
except ImportError:
    yaml = None


def _utc_now():
    return datetime.now(timezone.utc)


def _iso_z(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _repo_root():
    return Path(__file__).resolve().parents[1]


def _workspace_root():
    return Path(os.environ.get("WORKSPACE_ROOT") or _repo_root()).resolve()


def _jsonable(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, datetime):
        return _iso_z(value)
    return value


def load_lineage_document(workspace_root=None, bundle_dir=None):
    root = Path(workspace_root or _workspace_root()).resolve()
    platform_root = Path(os.environ.get("PLATFORM_ROOT") or root / "platform").resolve()
    profile = load_platform_profile(
        workspace_root=root,
        platform_root=platform_root,
        bundle_dir=bundle_dir,
    )
    configured = profile.path("lineage", "docs/lineage.yaml")
    candidates = []
    if bundle_dir:
        bundle = Path(bundle_dir).resolve()
        candidates.append(bundle / configured)
        candidates.append(bundle / Path(configured).name)
    candidates.append(platform_root / configured)
    path = next((item for item in candidates if item.is_file()), None)
    if path is None or yaml is None:
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def lineage_for_incident(incident, workspace_root=None):
    document = load_lineage_document(workspace_root)
    if not document:
        return {"available": False, "nodes": [], "edges": [], "seeds": [], "upstream_order": []}
    incident = incident or {}
    terms = []
    for key in ("services", "assets"):
        value = incident.get(key)
        if isinstance(value, list):
            terms.extend(str(item) for item in value if item)
    symptom = incident.get("symptom")
    if symptom:
        terms.append(str(symptom))
    try:
        return walk_lineage(document, terms)
    except Exception:
        return {"available": False, "nodes": [], "edges": [], "seeds": [], "upstream_order": []}


class Job:
    def __init__(self, job_id, incident, signals, bundle_dir=None, root=None):
        self.id = job_id
        self.status = "queued"
        self.created_at = _utc_now()
        self.updated_at = self.created_at
        self.started_at = None
        self.finished_at = None
        self.incident = incident
        self.signals = signals or []
        self.bundle_dir = bundle_dir
        self.root = Path(root or _workspace_root()).resolve()
        self.job_dir = self.root / "runtime" / "agent_runs" / job_id
        self.trace_path = self.job_dir / "trace.jsonl"
        self.diagnosis_path = self.job_dir / "diagnosis.json"
        self.incident_path = self.job_dir / "incident.json"
        self.responses_path = self.job_dir / "model_responses.jsonl"
        self.agent = None
        self.result = None
        self.error = None
        self._lineage = None
        self._lock = threading.Lock()
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self.incident_path.write_text(
            json.dumps(incident, indent=2, sort_keys=True, default=str),
            encoding="utf-8",
        )

    def _events(self):
        events = []
        if self.result is not None:
            events = list(self.result.trace_events or [])
        elif self.agent is not None and getattr(self.agent, "trace", None) is not None:
            events = list(self.agent.trace.events or [])
        output = []
        for event in events:
            data = _jsonable(event)
            if isinstance(data, dict):
                data = dict(data)
                data.pop("evidence", None)
                data.pop("settings", None)
            output.append(data)
        return output

    def _evidence(self):
        items = []
        if self.result is not None:
            items = list(self.result.diagnosis.evidence or [])
        elif self.agent is not None:
            store = getattr(self.agent, "evidence_store", {}) or {}
            order = getattr(self.agent, "evidence_order", []) or []
            items = [store[evidence_id] for evidence_id in order if evidence_id in store]
        seen = set()
        output = []
        for item in items:
            if not isinstance(item, dict):
                continue
            evidence_id = item.get("id")
            if evidence_id in seen:
                continue
            seen.add(evidence_id)
            output.append(
                {
                    "id": evidence_id,
                    "source": item.get("source"),
                    "arguments": item.get("arguments") or {},
                    "timestamp": item.get("timestamp"),
                    "sha256": item.get("sha256"),
                    "injection_flags": item.get("injection_flags") or [],
                    "masked_content": item.get("masked_content", item.get("content")),
                }
            )
        return output

    def _hypotheses(self):
        items = []
        if self.result is not None:
            items = list(self.result.hypotheses or [])
        elif self.agent is not None:
            items = list(getattr(self.agent, "hypotheses", []) or [])
        return [_jsonable(item) for item in items]

    def _update_lineage(self, events):
        for event in events:
            if not isinstance(event, dict):
                continue
            attributes = event.get("attributes")
            if not isinstance(attributes, dict):
                continue
            lineage = attributes.get("lineage")
            if isinstance(lineage, dict) and (lineage.get("nodes") or lineage.get("edges")):
                self._lineage = lineage
        if self._lineage is None:
            self._lineage = lineage_for_incident(self.incident, self.root)

    def snapshot(self):
        with self._lock:
            events = self._events()
            self._update_lineage(events)
            evidence = self._evidence()
            hypotheses = self._hypotheses()
            diagnosis = (
                _jsonable(self.result.diagnosis)
                if self.result is not None
                else None
            )
            agent_state = None
            if self.agent is not None and getattr(self.agent, "state", None) is not None:
                state = self.agent.state
                agent_state = state.value if hasattr(state, "value") else str(state)
            trace_id = None
            if self.result is not None:
                trace_id = self.result.trace_id
            elif self.agent is not None and getattr(self.agent, "trace", None) is not None:
                trace_id = self.agent.trace.trace_id
            snapshot = {
                "job_id": self.id,
                "status": self.status,
                "created_at": _iso_z(self.created_at),
                "updated_at": _iso_z(self.updated_at),
                "started_at": _iso_z(self.started_at) if self.started_at else None,
                "finished_at": _iso_z(self.finished_at) if self.finished_at else None,
                "state": agent_state,
                "incident": self.incident,
                "signals": self.signals,
                "trace_id": trace_id,
                "trace_events": events,
                "hypotheses": hypotheses,
                "evidence": evidence,
                "lineage": self._lineage
                or {"available": False, "nodes": [], "edges": [], "seeds": [], "upstream_order": []},
                "diagnosis": diagnosis,
                "error": self.error,
                "trace_path": str(self.trace_path),
                "diagnosis_path": str(self.diagnosis_path) if self.diagnosis_path.exists() else None,
                "model_responses_path": str(self.responses_path)
                if self.responses_path.exists()
                else None,
                "stopped_reason": (
                    self.result.stopped_reason
                    if self.result is not None
                    else (getattr(self.agent, "stopped_reason", "") if self.agent else "")
                ),
                "tool_calls": (
                    self.result.tool_calls
                    if self.result is not None
                    else (getattr(self.agent, "tool_calls", 0) if self.agent else 0)
                ),
                "tokens_used": (
                    self.result.tokens_used
                    if self.result is not None
                    else (getattr(self.agent, "tokens_used", 0) if self.agent else 0)
                ),
                "tokens_by_step": (
                    self.result.tokens_by_step
                    if self.result is not None
                    else (
                        getattr(self.agent, "_tokens_by_step", lambda: {})()
                        if self.agent is not None
                        else {}
                    )
                ),
            }
            return snapshot

    def summary(self):
        diagnosis = self.result.diagnosis if self.result is not None else None
        return {
            "job_id": self.id,
            "status": self.status,
            "created_at": _iso_z(self.created_at),
            "updated_at": _iso_z(self.updated_at),
            "incident_id": self.incident.get("incident_id"),
            "symptom": self.incident.get("symptom"),
            "verdict": diagnosis.verdict.value if diagnosis else None,
            "failure_domain": diagnosis.failure_domain.value if diagnosis else None,
            "severity": diagnosis.severity.value if diagnosis else None,
            "confidence": diagnosis.confidence.level.value if diagnosis else None,
        }


class JobManager:
    def __init__(self, max_jobs=50):
        self.max_jobs = max_jobs
        self._jobs = {}
        self._order = []
        self._lock = threading.Lock()

    def resolve_bundle_dir(self, bundle_dir, root=None):
        if not bundle_dir:
            return None
        root_path = Path(root or _workspace_root()).resolve()
        try:
            return resolve_bundle_dir(bundle_dir, root=root_path)
        except (PathAccessError, FileNotFoundError, ValueError) as exc:
            raise ValueError(str(exc)) from exc

    def submit(self, payload, bundle_dir=None, window=None):
        root = _workspace_root()
        resolved_bundle = self.resolve_bundle_dir(bundle_dir, root=root)
        profile = load_platform_profile(
            workspace_root=root,
            platform_root=Path(os.environ.get("PLATFORM_ROOT") or root / "platform"),
            bundle_dir=resolved_bundle,
        )
        incident = parse_signal_payload(payload, window=window, profile=profile)
        signals = []
        if isinstance(incident.get("metadata"), dict):
            signal = incident["metadata"].get("signal")
            if isinstance(signal, dict):
                signals = list(incident["metadata"].get("signals") or [signal])
        job_id = f"job-{_utc_now().strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
        job = Job(job_id, incident, signals, bundle_dir=resolved_bundle, root=root)
        with self._lock:
            self._jobs[job_id] = job
            self._order.append(job_id)
            while len(self._order) > self.max_jobs:
                old = self._order.pop(0)
                self._jobs.pop(old, None)
        thread = threading.Thread(
            target=self._run_job,
            args=(job,),
            name=f"agent-{job_id}",
            daemon=True,
        )
        thread.start()
        return job

    def _run_job(self, job):
        job.status = "running"
        job.started_at = _utc_now()
        job.updated_at = job.started_at
        try:
            settings = AgentSettings.from_env(workspace_root=job.root)
            job.responses_path = job.job_dir / "model_responses.jsonl"
            agent = IncidentAgent(
                settings=settings,
                trace_path=job.trace_path,
                record_responses_path=job.responses_path,
                bundle_dir=job.bundle_dir,
            )
            job.agent = agent
            result = agent.run(job.incident)
            job.result = result
            if result.diagnosis is not None:
                job.diagnosis_path.write_text(
                    json.dumps(
                        result.diagnosis.model_dump(mode="json"),
                        indent=2,
                        sort_keys=True,
                    ),
                    encoding="utf-8",
                )
            job.status = "completed"
        except (DatabasePreflightError, AgentError) as exc:
            job.status = "failed"
            job.error = {
                "type": type(exc).__name__,
                "message": redact_text(str(exc))[:1000],
            }
        except Exception as exc:
            job.status = "failed"
            job.error = {
                "type": type(exc).__name__,
                "message": redact_text(str(exc))[:1000],
            }
        finally:
            job.finished_at = _utc_now()
            job.updated_at = job.finished_at

    def get(self, job_id):
        with self._lock:
            return self._jobs.get(job_id)

    def list(self):
        with self._lock:
            jobs = [self._jobs[job_id] for job_id in reversed(self._order) if job_id in self._jobs]
        return [job.summary() for job in jobs]

    def snapshot(self, job_id):
        job = self.get(job_id)
        return job.snapshot() if job is not None else None


_manager = None
_manager_lock = threading.Lock()


def get_manager():
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = JobManager()
        return _manager
