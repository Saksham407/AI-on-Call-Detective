import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from agent.approval import (
    ApprovalConflict,
    ApprovalError,
    ApprovalNotFound,
    ApprovalPackageStore,
    ApprovalValidationError,
    build_approval_package,
    compute_package_hash,
    render_approval_report,
    validate_approval_package,
    validate_decision_payload,
)
from agent.config import AgentSettings
from agent.lineage import walk_lineage
from agent.platform_profile import load_platform_profile
from agent.preflight import DatabasePreflightError
from agent.state_machine import AgentError, IncidentAgent
from safety.masking import redact_text, sanitize_payload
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
        self.incident, _incident_stats = sanitize_payload(incident)
        self.signals, _signal_stats = sanitize_payload(signals or [])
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
        self.approval_store = ApprovalPackageStore(self.job_dir, job_id=job_id)
        self.approval_package_error = None
        self._lock = threading.Lock()
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self.incident_path.write_text(
            json.dumps(self.incident, indent=2, sort_keys=True, default=str),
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
                "approval_package_version": self.approval_store.latest_version(),
                "approval_package_path": (
                    str(self.approval_store.package_path(self.approval_store.latest_version()))
                    if self.approval_store.latest_version() is not None
                    else None
                ),
                "approval_report_path": (
                    str(self.approval_store.report_path(self.approval_store.latest_version()))
                    if self.approval_store.latest_version() is not None
                    else None
                ),
                "approval_decision_log_path": str(self.approval_store.decision_log_path),
                "approval_package_error": self.approval_package_error,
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
            "approval_package_version": self.approval_store.latest_version(),
        }

    def _workspace_relative(self, path):
        try:
            return Path(path).resolve().relative_to(self.root).as_posix()
        except (OSError, ValueError):
            return str(path)

    def _diagnosis_payload(self):
        if self.result is not None and self.result.diagnosis is not None:
            return _jsonable(self.result.diagnosis)
        if self.diagnosis_path.is_file():
            try:
                return json.loads(self.diagnosis_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
        return {}

    def _trace_id(self):
        if self.result is not None:
            return self.result.trace_id
        if self.agent is not None and getattr(self.agent, "trace", None) is not None:
            return self.agent.trace.trace_id
        return None

    def create_approval_package(
        self,
        version=None,
        guidance=None,
        previous_version=None,
        previous_package_hash=None,
    ):
        store = self.approval_store
        if version is None:
            version = (store.latest_version() or 0) + 1
        version = int(version)
        version_dir = store.version_dir(version)
        version_dir.mkdir(parents=True, exist_ok=True)
        diagnosis_dict = self._diagnosis_payload()
        if not diagnosis_dict:
            raise ApprovalConflict("diagnosis is not available for approval package")
        artifact_sources = {
            "trace.jsonl": self.trace_path,
            "diagnosis.json": self.diagnosis_path,
            "incident.json": self.incident_path,
            "model_responses.jsonl": self.responses_path,
        }
        for name, source in artifact_sources.items():
            source_path = Path(source) if source else None
            target = version_dir / name
            if source_path is not None and source_path.is_file():
                if source_path.resolve() != target.resolve():
                    store.copy_artifact(version, name, source_path)
            elif name == "diagnosis.json":
                store.write_artifact_text(
                    version,
                    name,
                    json.dumps(diagnosis_dict, indent=2, sort_keys=True, default=str) + "\n",
                )
            elif name == "incident.json":
                store.write_artifact_text(
                    version,
                    name,
                    json.dumps(self.incident, indent=2, sort_keys=True, default=str) + "\n",
                )
            elif name == "trace.jsonl" and self.result is not None:
                events = _jsonable(list(self.result.trace_events or []))
                if events:
                    store.write_artifact_text(
                        version,
                        name,
                        "\n".join(
                            json.dumps(item, sort_keys=True, default=str) for item in events
                        )
                        + "\n",
                    )
        trace_path = version_dir / "trace.jsonl"
        report_path = store.report_path(version)
        evidence = self._evidence()
        if not evidence:
            evidence = diagnosis_dict.get("evidence") or []
        package = build_approval_package(
            job_id=self.id,
            incident=self.incident,
            diagnosis=diagnosis_dict,
            evidence=evidence,
            hypotheses=self._hypotheses(),
            trace_id=self._trace_id(),
            trace_link=f"/jobs/{self.id}/trace?version={version}",
            trace_path=self._workspace_relative(trace_path),
            report_path=self._workspace_relative(report_path),
            version=version,
            guidance=guidance,
            previous_version=previous_version,
            previous_package_hash=previous_package_hash,
            created_at=_utc_now(),
            package_id=f"pkg-{self.id}",
        )
        validate_approval_package(package)
        report = render_approval_report(package)
        store.save_package(version, package, report)
        return package

    def approval_package_view(self, version=None):
        resolved, package = self.approval_store.load_package(version)
        view = dict(package)
        decisions = self.approval_store.read_decisions()
        package_decisions = [
            item
            for item in decisions
            if item.get("package_id") == package.get("package_id")
            and item.get("package_version") == resolved
        ]
        latest = package_decisions[-1] if package_decisions else None
        status_map = {
            "approve": "approved",
            "reject": "rejected",
            "send_back": "sent_back",
        }
        view["decisions"] = decisions
        view["package_decisions"] = package_decisions
        view["latest_decision"] = latest
        view["decision_status"] = (
            status_map.get(latest.get("decision"), "pending_review")
            if latest
            else "pending_review"
        )
        view["decision_log_path"] = self.approval_store.decision_log_relative()
        view["decision_log_file"] = self._workspace_relative(
            self.approval_store.decision_log_path
        )
        view["report_url"] = (
            f"/jobs/{self.id}/approval-package/report?version={resolved}"
        )
        view["report_path"] = self._workspace_relative(
            self.approval_store.report_path(resolved)
        )
        view["package_path"] = self._workspace_relative(
            self.approval_store.package_path(resolved)
        )
        view["available_versions"] = self.approval_store.versions()
        view["applied"] = False
        view["executed"] = False
        return view

    def approval_report(self, version=None):
        resolved, report = self.approval_store.load_report(version)
        _resolved_package, package = self.approval_store.load_package(resolved)
        return resolved, report, package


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
            try:
                job.create_approval_package(version=1)
                job.approval_package_error = None
            except Exception as exc:
                job.approval_package_error = (
                    f"{type(exc).__name__}: {redact_text(str(exc))[:500]}"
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

    def _require_job(self, job_id):
        job = self.get(job_id)
        if job is None:
            raise ApprovalNotFound("job not found")
        return job

    def _ensure_package(self, job):
        if job.approval_store.latest_version() is None:
            if job.result is None:
                raise ApprovalConflict("approval package is not ready")
            job.create_approval_package(version=1)
            job.approval_package_error = None

    def get_approval_package(self, job_id, version=None):
        job = self._require_job(job_id)
        self._ensure_package(job)
        return job.approval_package_view(version=version)

    def get_approval_report(self, job_id, version=None):
        job = self._require_job(job_id)
        self._ensure_package(job)
        return job.approval_report(version=version)

    def list_approval_decisions(self, job_id):
        job = self._require_job(job_id)
        return job.approval_store.read_decisions()

    def submit_approval_decision(self, job_id, payload):
        job = self._require_job(job_id)
        normalized = validate_decision_payload(payload)
        self._ensure_package(job)
        store = job.approval_store
        requested_version = None
        if isinstance(payload, dict):
            raw_version = payload.get("package_version", payload.get("version"))
            if raw_version not in (None, ""):
                try:
                    requested_version = int(raw_version)
                except (TypeError, ValueError) as exc:
                    raise ApprovalValidationError(
                        "package_version must be an integer"
                    ) from exc
        resolved, package = store.load_package(requested_version)
        actual_hash = package.get("package_hash")
        if compute_package_hash(package) != actual_hash:
            raise ApprovalConflict("approval package hash mismatch")
        if normalized["package_hash"] and normalized["package_hash"] != actual_hash:
            raise ApprovalConflict("package_hash does not match current approval package")
        decisions = store.read_decisions()
        existing = [
            item
            for item in decisions
            if item.get("package_id") == package.get("package_id")
            and item.get("package_version") == resolved
        ]
        if existing:
            raise ApprovalConflict(
                f"approval package v{resolved} already has decision {existing[-1].get('decision')}"
            )
        decision = normalized["decision"]
        comment = normalized["comment"]
        decided_at = _iso_z(_utc_now())
        record = {
            "decision_id": f"dec-{uuid.uuid4().hex[:12]}",
            "decision": decision,
            "reviewer": normalized["reviewer"],
            "time": decided_at,
            "timestamp": decided_at,
            "comment": comment,
            "package_id": package.get("package_id"),
            "package_version": resolved,
            "package_hash": actual_hash,
            "package_sha256": actual_hash,
            "job_id": job_id,
            "applied": False,
            "executed": False,
            "files_modified": [],
            "tables_modified": [],
            "decision_log_path": store.decision_log_relative(),
            "approval_executes_changes": False,
        }
        status_map = {
            "approve": "approved",
            "reject": "rejected",
            "send_back": "sent_back",
        }
        if decision != "send_back":
            store.append_decision(record)
            return {
                "decision": record,
                "decision_status": status_map[decision],
                "package_id": package.get("package_id"),
                "package_version": resolved,
                "package_hash": actual_hash,
                "package_sha256": actual_hash,
                "rerun": False,
                "guidance": None,
                "applied": False,
                "executed": False,
                "executed_actions": [],
                "files_modified": [],
                "tables_modified": [],
                "nothing_applied": True,
                "decision_log_path": store.decision_log_relative(),
                "decisions": store.read_decisions(),
            }
        store.append_decision(record)
        new_version = max(store.latest_version() or 0, resolved) + 1
        new_dir = store.version_dir(new_version)
        new_dir.mkdir(parents=True, exist_ok=True)
        new_trace = new_dir / "trace.jsonl"
        new_responses = new_dir / "model_responses.jsonl"
        new_diagnosis_path = new_dir / "diagnosis.json"
        previous_paths = (job.trace_path, job.diagnosis_path, job.responses_path)
        try:
            settings = AgentSettings.from_env(workspace_root=job.root)
            agent = IncidentAgent(
                settings=settings,
                trace_path=new_trace,
                record_responses_path=new_responses,
                bundle_dir=job.bundle_dir,
            )
            try:
                result = agent.run(job.incident, human_guidance=comment)
            except TypeError as exc:
                if "human_guidance" in str(exc):
                    try:
                        setattr(agent, "human_guidance", comment)
                    except Exception:
                        pass
                    result = agent.run(job.incident)
                else:
                    raise
            job.agent = agent
            job.result = result
            job.status = "completed"
            job.error = None
            job.trace_path = new_trace
            job.diagnosis_path = new_diagnosis_path
            job.responses_path = new_responses
            if result.diagnosis is not None:
                new_diagnosis_path.write_text(
                    json.dumps(_jsonable(result.diagnosis), indent=2, sort_keys=True),
                    encoding="utf-8",
                )
            store.write_artifact_text(
                new_version,
                "incident.json",
                json.dumps(job.incident, indent=2, sort_keys=True, default=str) + "\n",
            )
            new_package = job.create_approval_package(
                version=new_version,
                guidance=comment,
                previous_version=resolved,
                previous_package_hash=actual_hash,
            )
            job.finished_at = _utc_now()
            job.updated_at = job.finished_at
        except Exception as exc:
            job.trace_path, job.diagnosis_path, job.responses_path = previous_paths
            raise ApprovalError(
                f"send_back rerun failed: {type(exc).__name__}: {redact_text(str(exc))[:500]}"
            ) from exc
        new_report_path = store.report_path(new_version)
        return {
            "decision": record,
            "decision_status": "sent_back",
            "package_id": package.get("package_id"),
            "package_version": new_version,
            "previous_package_version": resolved,
            "previous_package_hash": actual_hash,
            "package_hash": new_package.get("package_hash"),
            "package_sha256": new_package.get("package_hash"),
            "new_package": new_package,
            "new_package_version": new_version,
            "new_package_hash": new_package.get("package_hash"),
            "rerun": True,
            "guidance": comment,
            "applied": False,
            "executed": False,
            "executed_actions": [],
            "files_modified": [],
            "tables_modified": [],
            "nothing_applied": True,
            "decision_log_path": store.decision_log_relative(),
            "report_path": job._workspace_relative(new_report_path),
            "report_url": f"/jobs/{job_id}/approval-package/report?version={new_version}",
            "decisions": store.read_decisions(),
        }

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
