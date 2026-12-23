import os
import re
from pathlib import Path

import yaml

from agent.schemas import ImpactAssessment, Severity

DEFAULT_POLICY_PATH = (
    Path(__file__).resolve().parent.parent / "config" / "severity_rubric.yaml"
)

BUSINESS_LEVELS = {
    "critical": 4,
    "high": 3,
    "medium": 2,
    "low": 1,
    "info": 0,
    "none": 0,
    "unknown": 0,
}


def _policy_candidates(path=None):
    candidates = []
    if path:
        candidates.append(Path(path))
    env_path = os.environ.get("SEVERITY_RUBRIC_PATH")
    if env_path:
        candidates.append(Path(env_path))
    candidates.extend(
        [
            Path.cwd() / "config" / "severity_rubric.yaml",
            DEFAULT_POLICY_PATH,
        ]
    )
    return candidates


def load_severity_policy(path=None):
    for candidate in _policy_candidates(path):
        if candidate.is_file():
            with candidate.open("r", encoding="utf-8") as handle:
                policy = yaml.safe_load(handle)
            if not isinstance(policy, dict):
                raise ValueError("severity rubric must be a mapping")
            if not policy.get("version"):
                raise ValueError("severity rubric requires a version")
            if not isinstance(policy.get("tiers"), dict) or not policy["tiers"]:
                raise ValueError("severity rubric requires tiers")
            if not isinstance(policy.get("scoring"), dict):
                raise ValueError("severity rubric requires scoring")
            return policy
    raise FileNotFoundError("config/severity_rubric.yaml not found")


def _tier_for_score(policy, score):
    tiers = policy["tiers"]
    ordered = sorted(
        tiers.items(), key=lambda item: int(item[1].get("min_score", 0)), reverse=True
    )
    for name, config in ordered:
        if score >= int(config.get("min_score", 0)):
            return name, config
    last_name = ordered[-1][0]
    return last_name, tiers[last_name]


def _legacy_severity_from_score(policy, score):
    thresholds = policy["scoring"].get("legacy_thresholds") or {}
    if score >= int(thresholds.get("critical", 7)):
        return Severity.critical
    if score >= int(thresholds.get("high", 4)):
        return Severity.high
    if score >= int(thresholds.get("medium", 2)):
        return Severity.medium
    if score >= int(thresholds.get("low", 1)):
        return Severity.low
    return Severity.info


def _tier_for_legacy_severity(policy, severity):
    legacy = severity.value if isinstance(severity, Severity) else str(severity).lower()
    tiers = policy["tiers"]
    for name, config in tiers.items():
        if str(config.get("legacy_severity", "")).lower() == legacy:
            return name
    if legacy == "info":
        ordered = sorted(
            tiers.items(),
            key=lambda item: int(item[1].get("min_score", 0)),
        )
        return ordered[0][0]
    return "SEV4"


def _normalize_risk(value):
    text = str(value or "").strip().lower()
    aliases = {
        "yes": "confirmed",
        "true": "confirmed",
        "no": "none",
        "false": "none",
        "unknown": "unknown",
        "none": "none",
        "low": "possible",
        "medium": "possible",
        "high": "likely",
    }
    return aliases.get(text, text)


def infer_data_loss_risk(text, policy):
    lowered = str(text or "").lower()
    terms = policy["scoring"].get("data_loss_terms") or {}
    for level in ("confirmed", "likely", "possible"):
        if any(str(term).lower() in lowered for term in terms.get(level, [])):
            return level
    return "unknown"


def infer_ongoing(text, policy):
    lowered = str(text or "").lower()
    terms = policy["scoring"].get("ongoing_terms") or {}
    resolved_terms = [str(item).lower() for item in terms.get("false", [])]
    ongoing_terms = [str(item).lower() for item in terms.get("true", [])]
    if any(term in lowered for term in resolved_terms):
        return False
    if any(term in lowered for term in ongoing_terms):
        return True
    return None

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


def _count_assets(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, (list, tuple, set)):
        return len([item for item in value if str(item or "").strip()])
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def compute_severity(
    business_impact="",
    sla_breach=False,
    downstream_spread=0,
    fallback=None,
    affected_assets=None,
    data_loss_risk=None,
    ongoing=None,
    policy=None,
    policy_path=None,
):
    policy = policy or load_severity_policy(policy_path)
    weights = policy["scoring"].get("weights") or {}
    business_weights = weights.get("business_impact") or BUSINESS_LEVELS
    had_text = bool(str(business_impact or "").strip())
    level, _default_business_score = parse_business_impact(business_impact, fallback=fallback)
    business_score = int(business_weights.get(level, 0))
    spread = max(0, int(downstream_spread or 0))
    asset_count = _count_assets(affected_assets)
    if asset_count is None:
        asset_count = spread
    else:
        asset_count = max(asset_count, spread)
    asset_weights = weights.get("affected_assets") or {}
    asset_score = min(
        int(asset_weights.get("cap", 2)),
        asset_count * int(asset_weights.get("per_asset", 1)),
    )
    if data_loss_risk is not None:
        risk_level = _normalize_risk(data_loss_risk)
    else:
        risk_level = infer_data_loss_risk(business_impact, policy)
    risk_weights = weights.get("data_loss_risk") or {}
    risk_score = int(risk_weights.get(risk_level, risk_weights.get("unknown", 0)))
    if ongoing is None:
        ongoing_state = infer_ongoing(business_impact, policy)
    else:
        ongoing_state = bool(ongoing)
    ongoing_weights = weights.get("ongoing") or {}
    ongoing_score = (
        int(ongoing_weights.get(str(ongoing_state).lower(), 0))
        if ongoing_state is not None
        else 0
    )
    sla_score = int(weights.get("sla_breach", 2)) if sla_breach else 0
    score = business_score + asset_score + risk_score + ongoing_score + sla_score
    reasons = [f"Severity policy version {policy.get('version')}."]
    if level == "unknown":
        reasons.append("Business impact level was not stated.")
    else:
        reasons.append(
            f"Business impact level: {level} (+{business_score} points)."
        )
    reasons.append("SLA breach reported." if sla_breach else "No SLA breach reported.")
    if not had_text and not sla_breach and spread == 0 and asset_count == 0 and fallback is not None:
        fallback_severity = (
            fallback if isinstance(fallback, Severity) else Severity(str(fallback))
        )
        fallback_tier = _tier_for_legacy_severity(policy, fallback_severity)
        reasons.append(
            f"Affected assets: {asset_count}; data loss risk: {risk_level}; ongoing: "
            f"{ongoing_state if ongoing_state is not None else 'not stated'}."
        )
        reasons.append("No impact inputs; retained reported severity.")
        return {
            "severity": fallback_severity,
            "tier": fallback_tier,
            "severity_tier": fallback_tier,
            "score": float(score),
            "business_impact_level": level,
            "affected_assets": asset_count,
            "data_loss_risk": risk_level,
            "ongoing": ongoing_state,
            "policy_version": str(policy.get("version")),
            "reasons": reasons,
        }
    reasons.append(f"Downstream spread: {spread} component(s).")
    reasons.append(
        f"Affected assets: {asset_count} (+{asset_score} points, cap "
        f"{asset_weights.get('cap', 2)})."
    )
    reasons.append(
        f"Data loss risk: {risk_level} (+{risk_score} points)."
    )
    if ongoing_state is None:
        reasons.append("Ongoing status not stated (+0 points).")
    else:
        reasons.append(
            f"Ongoing: {ongoing_state} (+{ongoing_score} points)."
        )
    if sla_breach:
        reasons.append(f"SLA breach (+{sla_score} points).")
    severity = _legacy_severity_from_score(policy, score)
    tier_name, tier_config = _tier_for_score(policy, score)
    reasons.append(
        f"Computed severity {tier_name} ({severity.value}) from score {score}."
    )
    return {
        "severity": severity,
        "tier": tier_name,
        "severity_tier": tier_name,
        "score": float(score),
        "business_impact_level": level,
        "affected_assets": asset_count,
        "data_loss_risk": risk_level,
        "ongoing": ongoing_state,
        "policy_version": str(policy.get("version")),
        "tier_description": tier_config.get("description", ""),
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
    data_loss_risk = None
    if provided is not None and getattr(provided, "data_loss_risk", None):
        data_loss_risk = provided.data_loss_risk
    ongoing = getattr(provided, "ongoing", None) if provided is not None else None
    computed = compute_severity(
        business_impact=business_text,
        sla_breach=sla_breach,
        downstream_spread=spread_value,
        fallback=fallback,
        affected_assets=downstream,
        data_loss_risk=data_loss_risk,
        ongoing=ongoing,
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
        severity_tier=computed["severity_tier"],
        severity_policy_version=computed["policy_version"],
        severity_score=computed["score"],
        severity_reasons=computed["reasons"],
        affected_asset_count=computed["affected_assets"],
        data_loss_risk=computed["data_loss_risk"],
        ongoing=computed["ongoing"],
    )
