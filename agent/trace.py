import json
from datetime import datetime, timezone
from pathlib import Path

from agent.schemas import TraceEvent
from safety.masking import redact_text, sanitize_payload


def utc_now():
    return datetime.now(timezone.utc)


class TraceWriter:
    def __init__(self, path, trace_id, incident_id, settings, seed=None):
        self.path = Path(path) if path else None
        self.trace_id = trace_id
        self.incident_id = incident_id
        self.settings = settings.public_dict() if hasattr(settings, "public_dict") else dict(settings or {})
        self.seed = seed
        self.seq = 0
        self.events = []
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists():
                self.path.write_text("", encoding="utf-8")

    def emit(
        self,
        step,
        *,
        state=None,
        status="ok",
        decision_summary="",
        tool_call=None,
        evidence_id=None,
        evidence_ids=None,
        evidence=None,
        tokens=None,
        latency_ms=None,
        model=None,
        seed=None,
        error=None,
        attributes=None,
        timestamp=None,
    ):
        if tool_call is not None:
            tool_call, _ = sanitize_payload(tool_call)
        if error is not None:
            error, _ = sanitize_payload(error)
        if attributes is not None:
            attributes, _ = sanitize_payload(attributes)
        event = TraceEvent(
            trace_id=self.trace_id,
            incident_id=self.incident_id,
            seq=self.seq,
            timestamp=timestamp or utc_now(),
            step=step,
            state=state if state is not None else step,
            status=status,
            decision_summary=redact_text(str(decision_summary or "")),
            tool_call=tool_call,
            evidence_id=evidence_id,
            evidence_ids=list(evidence_ids or []),
            evidence=evidence,
            tokens=tokens or {},
            latency_ms=latency_ms,
            model=model,
            settings=self.settings,
            seed=seed if seed is not None else self.seed,
            error=error,
            attributes=attributes or {},
        )
        self.seq += 1
        self.events.append(event)
        if self.path is not None:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event.model_dump(mode="json"), sort_keys=True) + "\n")
        return event
