import re

from agent.schemas import ImpactAssessment, Severity

BUSINESS_LEVELS = {
    "critical": 4,
    "high": 3,
    "medium": 2,
    "low": 1,
    "info": 0,
    "none": 0,
    "unknown": 0,
}

CRITICAL_TERMS = (
    "outage",
    "unavailable",
    "data loss",
    "corrupt",
    "revenue",
    "all customers",
    "business critical",
    "complete failure",
    "total failure",
)
HIGH_TERMS = (
    "major",
    "significant",
    "partial outage",
    "degraded",
    "delayed",
    "missed",
    "many customers",
    "sla",
)
MEDIUM_TERMS = ("some", "subset", "workaround", "non-critical", "internal")
LOW_TERMS = ("minor", "limited", "single record", "cosmetic", "informational")
SLA_TERMS = ("sla", "breach", "missed deadline", "deadline exceeded", "late delivery")


def parse_business_impact(value, fallback=None):
    text = str(value or "").strip()
    lowered = text.lower()
    level = None
    for candidate in ("critical", "high", "medium", "low", "info", "none"):
        if re.search(rf"\b{candidate}\b", lowered):
            level = candidate
            break
    if level is None and lowered:
        if any(term in lowered for term in CRITICAL_TERMS):
            level = "critical"
        elif any(term in lowered for term in HIGH_TERMS):
            level = "high"
        elif any(term in lowered for term in MEDIUM_TERMS):
            level = "medium"
        elif any(term in lowered for term in LOW_TERMS):
            level = "low"
    if level is None and fallback is not None:
        fallback_text = str(getattr(fallback, "value", fallback)).strip().lower()
        if fallback_text in BUSINESS_LEVELS:
            level = fallback_text
    if level is None:
        level = "unknown"
    return level, BUSINESS_LEVELS.get(level, 0)


def _severity_from_score(score):
    if score >= 7:
        return Severity.critical
    if score >= 4:
        return Severity.high
    if score >= 2:
        return Severity.medium
    if score >= 1:
        return Severity.low
    return Severity.info


def compute_severity(
    business_impact="",
    sla_breach=False,
    downstream_spread=0,
    fallback=None,
):
    had_text = bool(str(business_impact or "").strip())
    level, business_score = parse_business_impact(business_impact, fallback=fallback)
    spread = max(0, int(downstream_spread or 0))
    spread_score = 2 if spread >= 3 else (1 if spread >= 1 else 0)
    score = business_score + (2 if sla_breach else 0) + spread_score
    reasons = []
    if level == "unknown":
        reasons.append("Business impact level was not stated.")
    else:
        reasons.append(f"Business impact level: {level}.")
    reasons.append("SLA breach reported." if sla_breach else "No SLA breach reported.")
    reasons.append(f"Downstream spread: {spread} component(s).")
    if not had_text and not sla_breach and spread == 0 and fallback is not None:
        fallback_severity = fallback if isinstance(fallback, Severity) else Severity(str(fallback))
        reasons.append("No impact inputs; retained reported severity.")
        return {
            "severity": fallback_severity,
            "score": float(score),
            "business_impact_level": level,
            "reasons": reasons,
        }
    severity = _severity_from_score(score)
    reasons.append(f"Computed severity {severity.value} from score {score}.")
    return {
        "severity": severity,
        "score": float(score),
        "business_impact_level": level,
        "reasons": reasons,
    }


def _lineage_relations(lineage_walk, first_component):
    nodes = []
    edges = []
    if isinstance(lineage_walk, dict):
        for node in lineage_walk.get("nodes") or []:
            if isinstance(node, dict) and node.get("name"):
                nodes.append(str(node["name"]))
                for upstream in node.get("upstream") or []:
                    if upstream:
                        edges.append((str(node["name"]), str(upstream)))
        for edge in lineage_walk.get("edges") or []:
            if isinstance(edge, dict) and edge.get("from") and edge.get("to"):
                edges.append((str(edge["from"]), str(edge["to"])))
    if not first_component or first_component == "unknown":
        return [], []
    upstream = []
    downstream = []
    frontier = [first_component]
    seen = {first_component}
    while frontier:
        current = frontier.pop(0)
        for source, target in edges:
            if source == current and target not in seen:
                seen.add(target)
                upstream.append(target)
                frontier.append(target)
    frontier = [first_component]
    seen = {first_component}
    while frontier:
        current = frontier.pop(0)
        for source, target in edges:
            if target == current and source not in seen:
                seen.add(source)
                downstream.append(source)
                frontier.append(source)
    return upstream, downstream


def _first_affected_component(output, incident):
    hint = getattr(getattr(output, "impact", None), "first_affected_component", None)
    if hint and str(hint).strip() and str(hint).strip() != "unknown":
        return str(hint).strip()
    candidates = []
    root = getattr(output, "root_cause", None)
    if root is not None:
        if root.component and root.component != "unknown":
            candidates.append((root.onset_at, 0, root.component))
    for index, step in enumerate(getattr(output, "causal_chain", []) or []):
        if step.component and step.component != "unknown":
            candidates.append((step.at, 1 + index, step.component))
    for index, entry in enumerate(getattr(output, "timeline", []) or []):
        component = entry.service or entry.asset
        if component:
            candidates.append((entry.timestamp, 100 + index, component))
    for index, asset in enumerate(getattr(output, "affected_assets", []) or []):
        component = asset.asset or asset.service
        if component:
            candidates.append((asset.first_seen, 200 + index, component))
    timed = [item for item in candidates if item[0] is not None]
    if timed:
        timed.sort(key=lambda item: (item[0], item[1]))
        return timed[0][2]
    if candidates:
        candidates.sort(key=lambda item: item[1])
        return candidates[0][2]
    if incident is not None:
        for name in list(getattr(incident, "services", []) or []) + list(
            getattr(incident, "assets", []) or []
        ):
            if name:
                return str(name)
    return "unknown"


def _dedupe(items):
    result = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in result:
            result.append(text)
    return result


def assess_impact(output, incident=None, lineage_walk=None):
    provided = getattr(output, "impact", None)
    first = _first_affected_component(output, incident)
    lineage_upstream, lineage_downstream = _lineage_relations(lineage_walk, first)
    upstream = _dedupe(
        (list(provided.upstream_impact) if provided else []) + lineage_upstream
    )
    downstream = _dedupe(
        (list(provided.downstream_impact) if provided else [])
        + lineage_downstream
        + [
            asset.asset or asset.service
            for asset in (getattr(output, "affected_assets", []) or [])
            if (asset.asset or asset.service)
        ]
    )
    business_text = ""
    if provided is not None and provided.business_impact:
        business_text = str(provided.business_impact)
    if not business_text:
        parts = []
        for asset in getattr(output, "affected_assets", []) or []:
            if asset.impact:
                parts.append(asset.impact)
        root = getattr(output, "root_cause", None)
        if root is not None and root.summary:
            parts.append(root.summary)
        if incident is not None and getattr(incident, "symptom", None):
            parts.append(str(incident.symptom))
        business_text = "; ".join(parts)[:500]
    fallback = getattr(output, "severity", None)
    if fallback is None and incident is not None:
        fallback = getattr(incident, "severity", None)
    spread_value = 0
    if provided is not None and provided.downstream_spread:
        spread_value = int(provided.downstream_spread)
    spread_value = max(spread_value, len(downstream))
    sla_breach = bool(provided.sla_breach) if provided is not None else False
    if provided is None or not provided.sla_breach:
        haystack = business_text.lower()
        if any(term in haystack for term in SLA_TERMS):
            sla_breach = True
    computed = compute_severity(
        business_impact=business_text,
        sla_breach=sla_breach,
        downstream_spread=spread_value,
        fallback=fallback,
    )
    return ImpactAssessment(
        first_affected_component=first,
        upstream_impact=upstream,
        downstream_impact=downstream,
        business_impact=business_text,
        business_impact_level=computed["business_impact_level"],
        sla_breach=sla_breach,
        downstream_spread=spread_value,
        severity=computed["severity"],
        severity_score=computed["score"],
        severity_reasons=computed["reasons"],
    )
