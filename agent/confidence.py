from dataclasses import dataclass, field


HIGH_MIN_SOURCE_TYPES = 3
MEDIUM_MIN_SOURCE_TYPES = 2
HIGH_MIN_SCORE = 0.80
MEDIUM_MIN_SCORE = 0.55
LOW_MIN_SCORE = 0.20
HIGH_MAX_OPEN_CONTRADICTIONS = 0
MEDIUM_MAX_OPEN_CONTRADICTIONS = 0
MAX_OPEN_CONTRADICTIONS_BEFORE_INCONCLUSIVE = 1

DIRECT_QUERY_SOURCES = {
    "sql_select",
    "permissions",
    "logs",
    "run_history",
    "config",
    "metrics",
    "schema",
    "service_health",
}


@dataclass
class ConfidenceFeatures:
    source_types: list[str] = field(default_factory=list)
    timing_fit: bool = False
    direct_confirming_query: bool = False
    rivals_refuted: int = 0
    total_rivals: int = 0
    open_contradictions: int = 0
    verified_claims: int = 0
    unverified_claims: int = 0
    no_incident: bool = False
    requested_inconclusive: bool = False
    timing_note: str = ""
    source_evidence_ids: list[str] = field(default_factory=list)
    direct_evidence_ids: list[str] = field(default_factory=list)
    rejected_evidence_ids: list[str] = field(default_factory=list)
    contradiction_notes: list[str] = field(default_factory=list)


def _clamp(value, low, high):
    return max(low, min(high, value))


def _gap(description, how_to_get, importance="high", attempted_sources=None):
    return {
        "description": description,
        "importance": importance,
        "would_change_verdict": True,
        "attempted_sources": sorted(set(attempted_sources or [])),
        "how_to_get": how_to_get,
    }


def compute_confidence(features):
    sources = sorted(
        {str(item).strip().lower() for item in features.source_types if str(item).strip()}
    )
    source_count = len(sources)
    verified = max(0, int(features.verified_claims))
    unverified = max(0, int(features.unverified_claims))
    open_contradictions = max(0, int(features.open_contradictions))
    total_rivals = max(0, int(features.total_rivals))
    rivals_refuted = max(0, int(features.rivals_refuted))
    if total_rivals:
        rivals_refuted = min(rivals_refuted, total_rivals)
    all_rivals_refuted = rivals_refuted >= total_rivals
    timing_ok = bool(features.timing_fit or features.no_incident)
    attempted_sources = sorted(
        set(sources)
        | set(features.source_evidence_ids)
        | set(features.direct_evidence_ids)
    )

    force_reasons = []
    if verified <= 0:
        force_reasons.append("no_verified_claims")
    if not features.no_incident and not features.timing_fit:
        force_reasons.append("timing_fit_failed")
    if open_contradictions >= MAX_OPEN_CONTRADICTIONS_BEFORE_INCONCLUSIVE:
        force_reasons.append("open_contradictions")
    if not features.direct_confirming_query and source_count < MEDIUM_MIN_SOURCE_TYPES:
        force_reasons.append("no_direct_or_independent_evidence")
    if features.requested_inconclusive:
        force_reasons.append("requested_inconclusive")

    raw_score = (
        0.30 * (min(source_count, HIGH_MIN_SOURCE_TYPES) / HIGH_MIN_SOURCE_TYPES)
        + (0.20 if timing_ok else 0.0)
        + (0.20 if features.direct_confirming_query else 0.0)
        + (
            0.15
            if all_rivals_refuted
            else (0.05 if rivals_refuted > 0 else 0.0)
        )
        + max(0.0, 0.10 - 0.03 * open_contradictions)
        + (0.05 if verified > 0 and unverified == 0 else 0.0)
    )
    raw_score = round(_clamp(raw_score, 0.0, 1.0), 4)

    inconclusive = bool(force_reasons)
    if inconclusive:
        level = "low"
        score = round(min(0.30, raw_score * 0.6), 2)
    else:
        is_high = (
            verified > 0
            and features.direct_confirming_query
            and source_count >= HIGH_MIN_SOURCE_TYPES
            and timing_ok
            and all_rivals_refuted
            and open_contradictions <= HIGH_MAX_OPEN_CONTRADICTIONS
            and unverified == 0
        )
        is_medium = (
            verified > 0
            and features.direct_confirming_query
            and source_count >= MEDIUM_MIN_SOURCE_TYPES
            and timing_ok
            and open_contradictions <= MEDIUM_MAX_OPEN_CONTRADICTIONS
            and (all_rivals_refuted or rivals_refuted > 0)
            and unverified <= 1
        )
        if is_high:
            level = "high"
            score = round(max(HIGH_MIN_SCORE, min(1.0, raw_score)), 2)
        elif is_medium:
            level = "medium"
            score = round(max(MEDIUM_MIN_SCORE, min(0.79, raw_score)), 2)
        else:
            level = "low"
            score = round(max(LOW_MIN_SCORE, min(0.54, raw_score)), 2)

    reasons = []
    if sources:
        cited = features.source_evidence_ids[:5]
        suffix = f" (evidence: {', '.join(cited)})" if cited else ""
        reasons.append(
            f"{source_count} independent source type(s) cited: {', '.join(sources)}{suffix}."
        )
    else:
        reasons.append(
            "Evidence gap: no independent source types are cited in the diagnosis."
        )
    if features.timing_fit or features.no_incident:
        reasons.append(
            features.timing_note
            or (
                "Timing fit: the asserted cause precedes the symptom."
                if not features.no_incident
                else "No incident: no causal timing assertion is required."
            )
        )
    else:
        reasons.append(
            "Evidence gap: "
            + (
                features.timing_note
                or "the asserted cause does not precede the symptom."
            )
        )
    if features.direct_confirming_query:
        cited = features.direct_evidence_ids[:5]
        suffix = f" ({', '.join(cited)})" if cited else ""
        reasons.append(f"Direct confirming query evidence is present{suffix}.")
    else:
        reasons.append(
            "Evidence gap: no direct confirming query supports the leading hypothesis."
        )
    if all_rivals_refuted:
        cited = features.rejected_evidence_ids[:5]
        suffix = f" ({', '.join(cited)})" if cited else ""
        reasons.append(
            f"Rivals refuted: {rivals_refuted}/{total_rivals} competing hypotheses rejected{suffix}."
        )
    else:
        reasons.append(
            f"Rivals not fully refuted: {rivals_refuted}/{total_rivals} competing hypotheses rejected."
        )
    if open_contradictions:
        notes = "; ".join(features.contradiction_notes[:3])
        suffix = f": {notes}" if notes else ""
        reasons.append(f"Unresolved root-cause contradictions: {open_contradictions}{suffix}.")
    else:
        reasons.append(
            "Unresolved root-cause contradictions: 0 after verifier and skeptic review."
        )
    if unverified:
        reasons.append(
            f"Evidence gap: {unverified} claim(s) lacked a verified quote or value."
        )
    if inconclusive:
        reasons.append(
            "Inconclusive rule triggered: " + ", ".join(force_reasons) + "."
        )

    missing_reasons = []
    if "no_verified_claims" in force_reasons:
        missing_reasons.append(
            _gap(
                "No claim carries a quote or value that appears in its cited evidence.",
                "Re-read the cited evidence, copy an exact quote or numeric value, or run a direct query that returns the missing fact.",
                "high",
                attempted_sources,
            )
        )
    if "timing_fit_failed" in force_reasons:
        missing_reasons.append(
            _gap(
                features.timing_note
                or "The asserted cause does not happen before the symptom in the timeline.",
                "Collect time-aligned evidence around symptom onset and verify event timestamps from the source system.",
                "high",
                attempted_sources,
            )
        )
    if "open_contradictions" in force_reasons:
        notes = "; ".join(features.contradiction_notes[:3])
        missing_reasons.append(
            _gap(
                "Unresolved contradiction of the root cause remains"
                + (f": {notes}" if notes else "."),
                "Re-run the conflicting query or source, confirm which observation is current, and add evidence that resolves the contradiction.",
                "high",
                attempted_sources,
            )
        )
    if "no_direct_or_independent_evidence" in force_reasons:
        missing_reasons.append(
            _gap(
                f"Only {source_count} independent source type(s) are cited and no direct confirming query supports the cause.",
                "Run a direct confirming query against the suspected component using sql_select, permissions, logs, config, or run_history.",
                "medium",
                attempted_sources,
            )
        )
    if "requested_inconclusive" in force_reasons:
        missing_reasons.append(
            _gap(
                "The diagnosis was marked inconclusive without a complete confirming chain.",
                "Gather direct confirming evidence for the leading hypothesis and re-run the diagnosis.",
                "medium",
                attempted_sources,
            )
        )
    if unverified:
        missing_reasons.append(
            _gap(
                f"{unverified} remaining claim(s) lack an exact quote or value from cited evidence.",
                "Collect evidence that directly contains the claimed value or remove the unsupported claim before re-running.",
                "high",
                attempted_sources,
            )
        )
    return {
        "level": level,
        "score": score,
        "reasons": reasons,
        "inconclusive": inconclusive,
        "force_reasons": force_reasons,
        "missing_reasons": missing_reasons,
        "features": {
            "source_types": sources,
            "source_count": source_count,
            "timing_fit": bool(features.timing_fit),
            "direct_confirming_query": bool(features.direct_confirming_query),
            "rivals_refuted": rivals_refuted,
            "total_rivals": total_rivals,
            "open_contradictions": open_contradictions,
            "verified_claims": verified,
            "unverified_claims": unverified,
        },
    }
