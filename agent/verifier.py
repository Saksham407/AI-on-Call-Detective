import json
import re
from dataclasses import dataclass, field
from datetime import datetime

from agent.accuracy import collect_numbers, extract_numbers_with_raw, normalize_number
from agent.schemas import (
    HypothesisStatus,
    TimelinePhase,
    Verdict,
    parse_datetime_value,
)


PLACEHOLDER_TEXTS = {"", "unknown", "none", "n/a", "na", "null", "unknown."}
STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "these", "those", "was",
    "were", "are", "has", "have", "had", "been", "being", "into", "onto", "over",
    "under", "before", "after", "during", "while", "when", "where", "which", "what",
    "than", "then", "also", "only", "more", "most", "less", "least", "such", "same",
    "other", "another", "about", "across", "between", "through", "against",
    "without", "within", "would", "could", "should", "might", "must", "can", "will",
    "shall", "may", "does", "did", "doing", "done", "not", "but", "its", "their",
    "there", "they", "them", "his", "her", "our", "your", "you", "all", "any",
    "each", "every", "some", "none", "yes", "no", "root", "cause", "claim",
    "evidence", "incident", "diagnosis", "diagnosed", "observed", "indicates",
    "indicated", "shows", "showed", "showing", "caused", "leading", "likely",
    "probably", "possible", "appears", "appeared", "component", "components",
    "produced", "producing", "stopped", "unknown",
    "one", "two", "three", "row", "rows", "value", "values", "table", "tables",
}
TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.:/-]{2,}")
QUOTE_RE = re.compile(r'"([^"]{2,300})"|\'([^\']{2,300})\'|`([^`]{2,300})`')
TARGET_RE = re.compile(
    r"^(root_cause|causal_chain|causal_step|timeline|affected_assets|affected_asset|"
    r"rejected_hypotheses|rejected_hypothesis|timeline_entry)(?:\.|\[|_|\s)*(\d+)?",
    re.IGNORECASE,
)


@dataclass
class ClaimCheck:
    kind: str
    index: int | None
    path: str
    text: str
    evidence_ids: list[str] = field(default_factory=list)
    quote: str = ""
    status: str = "verified"
    matched_evidence_id: str | None = None
    matched_quote: str = ""
    reason: str = ""

    def to_dict(self):
        return {
            "kind": self.kind,
            "index": self.index,
            "path": self.path,
            "text": self.text,
            "evidence_ids": list(self.evidence_ids),
            "quote": self.quote,
            "status": self.status,
            "matched_evidence_id": self.matched_evidence_id,
            "matched_quote": self.matched_quote,
            "reason": self.reason,
        }


@dataclass
class VerificationReport:
    claims: list[ClaimCheck] = field(default_factory=list)
    unknown_evidence_ids: list[str] = field(default_factory=list)
    timing_ok: bool = True
    timing_message: str = ""
    cause_time: str | None = None
    symptom_time: str | None = None
    needs_retry: bool = False
    verified_claims: int = 0
    unverified_claims: int = 0
    open_contradictions: int = 0
    root_contradictions: int = 0
    contradiction_notes: list[str] = field(default_factory=list)
    pruned: list[str] = field(default_factory=list)
    root_unsupported: bool = False

    def refresh_counts(self):
        self.verified_claims = sum(
            1 for claim in self.claims if claim.status == "verified"
        )
        self.unverified_claims = sum(
            1 for claim in self.claims if claim.status == "unsupported"
        )

    def to_dict(self):
        return {
            "claims": [claim.to_dict() for claim in self.claims],
            "unknown_evidence_ids": list(self.unknown_evidence_ids),
            "timing_ok": self.timing_ok,
            "timing_message": self.timing_message,
            "cause_time": self.cause_time,
            "symptom_time": self.symptom_time,
            "needs_retry": self.needs_retry,
            "verified_claims": self.verified_claims,
            "unverified_claims": self.unverified_claims,
            "open_contradictions": self.open_contradictions,
            "root_contradictions": self.root_contradictions,
            "contradiction_notes": list(self.contradiction_notes),
            "pruned": list(self.pruned),
            "root_unsupported": self.root_unsupported,
        }


def _normalize_text(value):
    return re.sub(r"\s+", " ", str(value or "").strip().strip("\"'`")).lower()


def evidence_is_unavailable(evidence):
    if not isinstance(evidence, dict):
        return False
    content = evidence.get("masked_content")
    if content is None:
        content = evidence.get("content")
    if isinstance(content, dict) and content.get("trust") == "untrusted" and "data" in content:
        content = content["data"]
    if not isinstance(content, dict):
        return False
    return content.get("available") is False or content.get("missing") is True


def _evidence_search_payload(evidence):
    if not isinstance(evidence, dict):
        return {}
    content = evidence.get("masked_content")
    if content is None:
        content = evidence.get("content")
    if isinstance(content, dict) and content.get("trust") == "untrusted" and "data" in content:
        content = content["data"]
    payload = {
        "id": evidence.get("id"),
        "source": evidence.get("source"),
        "arguments": evidence.get("arguments") or {},
        "metadata": evidence.get("metadata") or {},
        "timestamp": evidence.get("timestamp"),
        "content": content,
    }
    return payload


def _evidence_search_text(evidence):
    return json.dumps(
        _evidence_search_payload(evidence),
        sort_keys=True,
        default=str,
        ensure_ascii=False,
    )


def _evidence_numbers(evidence):
    return {str(item) for item in collect_numbers(_evidence_search_payload(evidence))}


def _support_hit(text, evidence_ids, evidence_store):
    if not evidence_ids:
        return None, "", "no cited evidence ids"
    cleaned = str(text or "").strip()
    if cleaned.lower() in PLACEHOLDER_TEXTS:
        return None, "", "placeholder text"
    quoted = []
    for match in QUOTE_RE.finditer(cleaned):
        snippet = next((group for group in match.groups() if group), None)
        if snippet:
            quoted.append(snippet.strip())
    numbers = [raw for raw, _ in extract_numbers_with_raw(cleaned)]
    tokens = []
    for token in TOKEN_RE.findall(cleaned):
        normalized = token.strip(".,:;()[]{}").lower()
        if len(normalized) < 3 or normalized in STOPWORDS:
            continue
        if normalized not in tokens:
            tokens.append(normalized)
    for evidence_id in evidence_ids:
        evidence = evidence_store.get(evidence_id)
        if not isinstance(evidence, dict):
            continue
        evidence_text = _normalize_text(_evidence_search_text(evidence))
        evidence_numbers = _evidence_numbers(evidence)
        for snippet in quoted:
            if _normalize_text(snippet) and _normalize_text(snippet) in evidence_text:
                return evidence_id, snippet[:200], ""
            snippet_numbers = {
                normalize_number(item) for item in collect_numbers(snippet)
            }
            if snippet_numbers and snippet_numbers <= evidence_numbers:
                return evidence_id, snippet[:200], ""
        for raw in numbers:
            if normalize_number(raw) in evidence_numbers:
                return evidence_id, raw, ""
        for token in tokens:
            if token in evidence_text:
                return evidence_id, token[:200], ""
    return None, "", "no quoted value, number, or key term from the claim appears in cited evidence"


def evidence_search_text(evidence):
    return _evidence_search_text(evidence)


def evidence_quote_supported(quote, evidence_ids, evidence_store):
    check = _check_quote(quote, evidence_ids, evidence_store)
    return bool(check is not None and check.status == "verified")


def _check_quote(quote, evidence_ids, evidence_store):
    quote = str(quote or "").strip()
    if not quote:
        return None
    normalized_quote = _normalize_text(quote)
    quote_numbers = {normalize_number(item) for item in collect_numbers(quote)}
    for evidence_id in evidence_ids:
        evidence = evidence_store.get(evidence_id)
        if not isinstance(evidence, dict):
            continue
        evidence_text = _normalize_text(_evidence_search_text(evidence))
        if normalized_quote and normalized_quote in evidence_text:
            return ClaimCheck(
                kind="",
                index=None,
                path="",
                text="",
                evidence_ids=list(evidence_ids),
                quote=quote,
                status="verified",
                matched_evidence_id=evidence_id,
                matched_quote=quote[:200],
            )
        evidence_numbers = _evidence_numbers(evidence)
        if quote_numbers and quote_numbers <= evidence_numbers:
            return ClaimCheck(
                kind="",
                index=None,
                path="",
                text="",
                evidence_ids=list(evidence_ids),
                quote=quote,
                status="verified",
                matched_evidence_id=evidence_id,
                matched_quote=quote[:200],
            )
    return ClaimCheck(
        kind="",
        index=None,
        path="",
        text="",
        evidence_ids=list(evidence_ids),
        quote=quote,
        status="unsupported",
        reason=f"quote {quote[:120]!r} does not appear in cited evidence",
    )


def _claim_check(kind, index, path, fields, evidence_ids, quote, evidence_store):
    text = " | ".join(str(value or "") for _, value in fields)
    check = ClaimCheck(
        kind=kind,
        index=index,
        path=path,
        text=text[:1000],
        evidence_ids=list(evidence_ids or []),
        quote=str(quote or ""),
    )
    if not evidence_ids:
        check.status = "unsupported"
        check.reason = "claim cites no evidence ids"
        return check
    unknown = [eid for eid in evidence_ids if eid not in evidence_store]
    if unknown:
        check.status = "unsupported"
        check.reason = f"unknown cited evidence id(s): {', '.join(unknown)}"
        return check
    if str(quote or "").strip():
        quote_check = _check_quote(quote, evidence_ids, evidence_store)
        if quote_check is not None and quote_check.status == "verified":
            check.status = "verified"
            check.matched_evidence_id = quote_check.matched_evidence_id
            check.matched_quote = quote_check.matched_quote
            return check
        check.status = "unsupported"
        check.matched_evidence_id = quote_check.matched_evidence_id if quote_check else None
        check.reason = (
            quote_check.reason if quote_check else "quote could not be verified"
        )
        return check
    mismatches = []
    matched_evidence = None
    matched_quotes = []
    for field_name, value in fields:
        cleaned = str(value or "").strip()
        if cleaned.lower() in PLACEHOLDER_TEXTS:
            continue
        matched_id, matched_quote, reason = _support_hit(
            cleaned, evidence_ids, evidence_store
        )
        if matched_id:
            matched_evidence = matched_evidence or matched_id
            if matched_quote and matched_quote not in matched_quotes:
                matched_quotes.append(matched_quote)
        else:
            mismatches.append(f"{field_name}: {reason}")
    if mismatches:
        check.status = "unsupported"
        check.reason = "; ".join(mismatches)
        return check
    check.status = "verified"
    check.matched_evidence_id = matched_evidence
    check.matched_quote = (matched_quotes[0] if matched_quotes else "")[:200]
    return check


def _incident_symptom_time(incident, output):
    metadata = {}
    if incident is not None:
        metadata = getattr(incident, "metadata", {}) or {}
    if isinstance(metadata, dict):
        signal_meta = metadata.get("signal")
        for key in (
            "signal_timestamp",
            "symptom_timestamp",
            "symptom_at",
            "observed_at",
            "timestamp",
        ):
            if metadata.get(key):
                parsed = parse_datetime_value(metadata.get(key))
                if parsed:
                    return parsed
        if isinstance(signal_meta, dict):
            for key in ("timestamp", "ts", "time"):
                if signal_meta.get(key):
                    parsed = parse_datetime_value(signal_meta.get(key))
                    if parsed:
                        return parsed
    if incident is not None and getattr(incident, "window_end", None):
        if output.timeline:
            detection_times = [
                entry.timestamp
                for entry in output.timeline
                if entry.phase == TimelinePhase.detection
            ]
            if detection_times:
                return min(detection_times)
        return parse_datetime_value(incident.window_end)
    if output.timeline:
        detection_times = [
            entry.timestamp
            for entry in output.timeline
            if entry.phase == TimelinePhase.detection
        ]
        if detection_times:
            return min(detection_times)
        times = [entry.timestamp for entry in output.timeline]
        return max(times)
    return None


def evaluate_timing(output, incident):
    if output.verdict in (Verdict.no_incident, Verdict.false_alarm):
        return True, "No incident: no causal timing assertion is required.", None, _incident_symptom_time(incident, output)
    symptom_time = _incident_symptom_time(incident, output)
    root_onset = parse_datetime_value(output.root_cause.onset_at) if output.root_cause.onset_at else None
    causal_times = [
        parse_datetime_value(step.at) for step in output.causal_chain if step.at is not None
    ]
    causal_times = [item for item in causal_times if item is not None]
    onset_times = [
        entry.timestamp
        for entry in output.timeline
        if entry.phase == TimelinePhase.onset
    ]
    cause_time = root_onset
    if cause_time is None and causal_times:
        cause_time = min(causal_times)
    if cause_time is None and onset_times:
        cause_time = min(onset_times)
    if cause_time is None:
        return (
            False,
            "No cause onset time is provided in root_cause, causal_chain, or timeline.",
            None,
            symptom_time,
        )
    if symptom_time is not None and cause_time > symptom_time:
        return (
            False,
            f"Cause time {cause_time.isoformat()} is after symptom time {symptom_time.isoformat()}.",
            cause_time,
            symptom_time,
        )
    if symptom_time is not None and onset_times:
        late_onsets = [item for item in onset_times if item > symptom_time]
        if late_onsets:
            return (
                False,
                f"Timeline onset entry at {late_onsets[0].isoformat()} is after symptom time {symptom_time.isoformat()}.",
                cause_time,
                symptom_time,
            )
    note = (
        f"Timing fit: cause onset {cause_time.isoformat()} precedes symptom time "
        f"{symptom_time.isoformat()}."
        if symptom_time is not None
        else f"Timing fit: cause onset {cause_time.isoformat()} is recorded."
    )
    return True, note, cause_time, symptom_time


def _all_cited_ids(output):
    groups = []
    groups.extend(output.root_cause.evidence_ids)
    for step in output.causal_chain:
        groups.extend(step.evidence_ids)
    for entry in output.timeline:
        groups.extend(entry.evidence_ids)
    for asset in output.affected_assets:
        groups.extend(asset.evidence_ids)
    for rejected in output.rejected_hypotheses:
        groups.extend(rejected.contradicting_evidence_ids)
    return groups


def verify_diagnosis_output(output, evidence_store, incident=None):
    report = VerificationReport()
    known = set(evidence_store.keys())
    cited = _all_cited_ids(output)
    seen = set()
    for evidence_id in cited:
        if evidence_id in seen:
            continue
        seen.add(evidence_id)
        if evidence_id not in known:
            report.unknown_evidence_ids.append(evidence_id)
    checks = []
    root = output.root_cause
    root_fields = [
        ("summary", root.summary),
        ("component", root.component),
        ("mechanism", root.mechanism),
        ("trigger", root.trigger),
    ]
    checks.append(
        _claim_check(
            "root_cause",
            None,
            "root_cause",
            root_fields,
            root.evidence_ids,
            getattr(root, "evidence_quote", ""),
            evidence_store,
        )
    )
    for index, step in enumerate(output.causal_chain):
        checks.append(
            _claim_check(
                "causal_step",
                index,
                f"causal_chain[{index}]",
                [("claim", step.claim)],
                step.evidence_ids,
                getattr(step, "evidence_quote", ""),
                evidence_store,
            )
        )
    for index, entry in enumerate(output.timeline):
        checks.append(
            _claim_check(
                "timeline_entry",
                index,
                f"timeline[{index}]",
                [("description", entry.description)],
                entry.evidence_ids,
                getattr(entry, "evidence_quote", ""),
                evidence_store,
            )
        )
    for index, asset in enumerate(output.affected_assets):
        checks.append(
            _claim_check(
                "affected_asset",
                index,
                f"affected_assets[{index}]",
                [("impact", asset.impact)],
                asset.evidence_ids,
                getattr(asset, "evidence_quote", ""),
                evidence_store,
            )
        )
    for index, rejected in enumerate(output.rejected_hypotheses):
        checks.append(
            _claim_check(
                "rejected_hypothesis",
                index,
                f"rejected_hypotheses[{index}]",
                [("reason_rejected", rejected.reason_rejected)],
                rejected.contradicting_evidence_ids,
                getattr(rejected, "evidence_quote", ""),
                evidence_store,
            )
        )
    report.claims = checks
    report.refresh_counts()
    timing_ok, timing_message, cause_time, symptom_time = evaluate_timing(
        output, incident
    )
    report.timing_ok = timing_ok
    report.timing_message = timing_message
    report.cause_time = cause_time.isoformat() if isinstance(cause_time, datetime) else None
    report.symptom_time = (
        symptom_time.isoformat() if isinstance(symptom_time, datetime) else None
    )
    if not timing_ok:
        report.open_contradictions += 1
        report.contradiction_notes.append(timing_message)
    if report.unknown_evidence_ids:
        report.open_contradictions += 1
        report.contradiction_notes.append(
            "Unknown cited evidence ids: " + ", ".join(report.unknown_evidence_ids)
        )
    root_check = checks[0] if checks else None
    report.root_unsupported = bool(root_check and root_check.status == "unsupported")
    report.needs_retry = bool(
        (report.root_unsupported and output.verdict != Verdict.inconclusive)
        or (
            not timing_ok
            and output.verdict not in (Verdict.no_incident, Verdict.inconclusive)
        )
        or bool(report.unknown_evidence_ids)
    )
    return report


def _prune_claim_objects(items, indexes, renumber=False):
    kept = []
    for index, item in enumerate(items):
        if index in indexes:
            continue
        kept.append(item)
    if renumber:
        kept = [
            item.model_copy(update={"step": position + 1})
            for position, item in enumerate(kept)
        ]
    return kept


def prune_unsupported_claims(output, report):
    removals = {
        "causal_step": set(),
        "timeline_entry": set(),
        "affected_asset": set(),
        "rejected_hypothesis": set(),
    }
    for claim in report.claims:
        if claim.status != "unsupported":
            continue
        if claim.kind in removals and claim.index is not None:
            removals[claim.kind].add(claim.index)
            claim.status = "pruned"
            label = f"{claim.kind}[{claim.index}]"
            if label not in report.pruned:
                report.pruned.append(label)
    update = {}
    if removals["causal_step"]:
        update["causal_chain"] = _prune_claim_objects(
            output.causal_chain, removals["causal_step"], renumber=True
        )
    if removals["timeline_entry"]:
        update["timeline"] = _prune_claim_objects(
            output.timeline, removals["timeline_entry"], renumber=False
        )
    if removals["affected_asset"]:
        update["affected_assets"] = _prune_claim_objects(
            output.affected_assets, removals["affected_asset"], renumber=False
        )
    if removals["rejected_hypothesis"]:
        update["rejected_hypotheses"] = _prune_claim_objects(
            output.rejected_hypotheses, removals["rejected_hypothesis"], renumber=False
        )
    updated = output.model_copy(update=update) if update else output
    report.refresh_counts()
    return updated


def apply_verified_quotes(output, report):
    matched = {}
    for claim in report.claims:
        if claim.status == "verified" and claim.matched_quote:
            matched[(claim.kind, claim.index)] = claim.matched_quote
    update = {}
    root_quote = matched.get(("root_cause", None))
    if root_quote and not getattr(output.root_cause, "evidence_quote", ""):
        update["root_cause"] = output.root_cause.model_copy(
            update={"evidence_quote": root_quote}
        )
    causal_chain = list(output.causal_chain)
    changed_chain = False
    for index, step in enumerate(causal_chain):
        quote = matched.get(("causal_step", index))
        if quote and not getattr(step, "evidence_quote", ""):
            causal_chain[index] = step.model_copy(update={"evidence_quote": quote})
            changed_chain = True
    if changed_chain:
        update["causal_chain"] = causal_chain
    timeline = list(output.timeline)
    changed_timeline = False
    for index, entry in enumerate(timeline):
        quote = matched.get(("timeline_entry", index))
        if quote and not getattr(entry, "evidence_quote", ""):
            timeline[index] = entry.model_copy(update={"evidence_quote": quote})
            changed_timeline = True
    if changed_timeline:
        update["timeline"] = timeline
    assets = list(output.affected_assets)
    changed_assets = False
    for index, asset in enumerate(assets):
        quote = matched.get(("affected_asset", index))
        if quote and not getattr(asset, "evidence_quote", ""):
            assets[index] = asset.model_copy(update={"evidence_quote": quote})
            changed_assets = True
    if changed_assets:
        update["affected_assets"] = assets
    rejected = list(output.rejected_hypotheses)
    changed_rejected = False
    for index, item in enumerate(rejected):
        quote = matched.get(("rejected_hypothesis", index))
        if quote and not getattr(item, "evidence_quote", ""):
            rejected[index] = item.model_copy(update={"evidence_quote": quote})
            changed_rejected = True
    if changed_rejected:
        update["rejected_hypotheses"] = rejected
    return output.model_copy(update=update) if update else output


def _parse_target(target):
    text = str(target or "").strip()
    match = TARGET_RE.match(text)
    if match:
        kind = match.group(1).lower()
        index = int(match.group(2)) if match.group(2) is not None else None
        aliases = {
            "causal_chain": "causal_step",
            "causal_step": "causal_step",
            "timeline": "timeline_entry",
            "timeline_entry": "timeline_entry",
            "affected_assets": "affected_asset",
            "affected_asset": "affected_asset",
            "rejected_hypotheses": "rejected_hypothesis",
            "rejected_hypothesis": "rejected_hypothesis",
            "root_cause": "root_cause",
        }
        return aliases.get(kind), index
    return None, None


def _find_claim_target(target, output):
    kind, index = _parse_target(target)
    if kind == "root_cause":
        return "root_cause", None
    if kind and index is not None:
        return kind, index
    text = str(target or "").lower()
    if not text:
        return None, None
    if "root cause" in text or "summary" in text:
        return "root_cause", None
    for idx, step in enumerate(output.causal_chain):
        if text in step.claim.lower() or step.claim.lower() in text:
            return "causal_step", idx
    for idx, entry in enumerate(output.timeline):
        if text in entry.description.lower() or entry.description.lower() in text:
            return "timeline_entry", idx
    for idx, asset in enumerate(output.affected_assets):
        if text in asset.impact.lower() or asset.impact.lower() in text:
            return "affected_asset", idx
    for idx, rejected in enumerate(output.rejected_hypotheses):
        if text in rejected.reason_rejected.lower():
            return "rejected_hypothesis", idx
    return None, None


def apply_skeptic_findings(output, report, skeptic_output):
    removals = {
        "causal_step": set(),
        "timeline_entry": set(),
        "affected_asset": set(),
        "rejected_hypothesis": set(),
    }
    for challenge in getattr(skeptic_output, "unsupported_claims", []) or []:
        target_text = (
            getattr(challenge, "target", "")
            or getattr(challenge, "claim", "")
            or getattr(challenge, "objection", "")
        )
        kind, index = _find_claim_target(target_text, output)
        objection = (
            getattr(challenge, "objection", "")
            or getattr(challenge, "reason", "")
            or str(target_text)
        )
        if kind in removals and index is not None and index < len(
            getattr(output, _list_attr(kind), [])
        ):
            removals[kind].add(index)
            label = f"skeptic:{kind}[{index}]"
            if label not in report.pruned:
                report.pruned.append(label)
        else:
            report.open_contradictions += 1
            report.contradiction_notes.append(
                f"Skeptic flagged unsupported claim: {objection[:200]}"
            )
    update = {}
    if removals["causal_step"]:
        update["causal_chain"] = _prune_claim_objects(
            output.causal_chain, removals["causal_step"], renumber=True
        )
    if removals["timeline_entry"]:
        update["timeline"] = _prune_claim_objects(
            output.timeline, removals["timeline_entry"], renumber=False
        )
    if removals["affected_asset"]:
        update["affected_assets"] = _prune_claim_objects(
            output.affected_assets, removals["affected_asset"], renumber=False
        )
    if removals["rejected_hypothesis"]:
        update["rejected_hypotheses"] = _prune_claim_objects(
            output.rejected_hypotheses, removals["rejected_hypothesis"], renumber=False
        )
    updated = output.model_copy(update=update) if update else output
    if removals["causal_step"] or removals["timeline_entry"] or removals["affected_asset"] or removals["rejected_hypothesis"]:
        for kind, indexes in removals.items():
            for claim in report.claims:
                if claim.kind == kind and claim.index in indexes:
                    claim.status = "pruned"
    contradictions = list(getattr(skeptic_output, "contradictions", []) or [])
    for challenge in contradictions:
        objection = (
            getattr(challenge, "objection", "")
            or getattr(challenge, "reason", "")
            or getattr(challenge, "claim", "")
        )
        report.open_contradictions += 1
        report.contradiction_notes.append(
            f"Skeptic contradiction: {str(objection)[:200]}"
        )
    verdict = str(getattr(skeptic_output, "verdict", "") or "").strip().lower()
    if not contradictions:
        if verdict in {"refuted", "disproved", "rejected"}:
            report.open_contradictions += 2
            report.contradiction_notes.append("Skeptic verdict refuted the diagnosis.")
        elif verdict in {"challenged", "unsupported", "uncertain", "unresolved"} and verdict != "unresolved":
            report.open_contradictions += 1
            report.contradiction_notes.append(
                f"Skeptic verdict was {verdict}."
            )
    report.refresh_counts()
    return updated


def _list_attr(kind):
    return {
        "causal_step": "causal_chain",
        "timeline_entry": "timeline",
        "affected_asset": "affected_assets",
        "rejected_hypothesis": "rejected_hypotheses",
    }.get(kind, "")


def find_claim_target(target, output):
    return _find_claim_target(target, output)


def prune_side_claims(output, removals):
    update = {}
    if removals.get("causal_step"):
        update["causal_chain"] = _prune_claim_objects(
            output.causal_chain, removals["causal_step"], renumber=True
        )
    if removals.get("timeline_entry"):
        update["timeline"] = _prune_claim_objects(
            output.timeline, removals["timeline_entry"], renumber=False
        )
    if removals.get("affected_asset"):
        update["affected_assets"] = _prune_claim_objects(
            output.affected_assets, removals["affected_asset"], renumber=False
        )
    if removals.get("rejected_hypothesis"):
        update["rejected_hypotheses"] = _prune_claim_objects(
            output.rejected_hypotheses, removals["rejected_hypothesis"], renumber=False
        )
    return output.model_copy(update=update) if update else output


def collect_cited_evidence(output):
    ids = []
    for evidence_id in _all_cited_ids(output):
        if evidence_id and evidence_id not in ids:
            ids.append(evidence_id)
    return ids


def collect_direct_evidence_ids(output, report, evidence_store, direct_sources):
    verified_ids = {
        claim.matched_evidence_id
        for claim in report.claims
        if claim.status == "verified" and claim.matched_evidence_id
    }
    direct = []
    for evidence_id in collect_cited_evidence(output):
        evidence = evidence_store.get(evidence_id) or {}
        if evidence_is_unavailable(evidence):
            continue
        source = str(evidence.get("source") or "").lower()
        if source in direct_sources and (
            evidence_id in verified_ids or evidence_id in output.root_cause.evidence_ids
        ):
            direct.append(evidence_id)
    return direct


def hypothesis_rival_counts(hypotheses, rejected_hypotheses):
    hypotheses = list(hypotheses or [])
    rejected = list(rejected_hypotheses or [])
    if hypotheses:
        total = max(0, len(hypotheses) - 1)
        refuted = sum(
            1
            for item in hypotheses
            if getattr(item, "status", None)
            in (HypothesisStatus.refuted, HypothesisStatus.rejected)
        )
        if total and refuted > total:
            refuted = total
        return refuted, total
    total = len(rejected)
    return total, total


def collect_hypothesis_contradictions(hypotheses):
    notes = []
    for item in hypotheses or []:
        status = getattr(item, "status", None)
        if status not in (HypothesisStatus.supported, HypothesisStatus.selected):
            continue
        for evidence_id in getattr(item, "contradicting_evidence_ids", []) or []:
            note = f"{getattr(item, 'id', 'hypothesis')} has contradicting evidence {evidence_id}"
            if note not in notes:
                notes.append(note)
    return notes
