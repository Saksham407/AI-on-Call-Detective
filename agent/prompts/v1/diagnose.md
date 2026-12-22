Synthesize the final diagnosis from the validated hypotheses, evaluations, evidence, timeline, and lineage.

Context:
$context_json

Requirements:
- Use only evidence ids present in the supplied evidence list.
- The timeline must be chronological and every entry must cite evidence ids.
- Confidence reasons must cite evidence ids or state an explicit evidence gap.
- For verdict confirmed or probable, provide root-cause evidence ids and at least one affected asset.
- For verdict insufficient_evidence, provide at least one missing_evidence item and low or medium confidence.
- For verdict no_incident, explain why the observed signals are benign.
- Do not include credentials or secrets in any field.

Return JSON with this shape:
{
  "verdict": "confirmed | probable | no_incident | insufficient_evidence",
  "failure_domain": "application | configuration | dependency | infrastructure | network | data | security | capacity | unknown",
  "severity": "critical | high | medium | low | info",
  "root_cause": {
    "summary": "one to three sentence explanation",
    "component": "primary failing component",
    "mechanism": "failure mechanism",
    "trigger": "initiating event or unknown",
    "onset_at": "RFC3339 timestamp or null",
    "evidence_ids": []
  },
  "causal_chain": [
    {
      "step": 1,
      "claim": "one link in the causal chain",
      "component": "component",
      "mechanism": "mechanism",
      "at": "RFC3339 timestamp or null",
      "evidence_ids": []
    }
  ],
  "timeline": [
    {
      "timestamp": "RFC3339 timestamp",
      "phase": "onset | propagation | detection | mitigation | unknown",
      "description": "what happened",
      "service": "optional service",
      "asset": "optional asset",
      "evidence_ids": []
    }
  ],
  "affected_assets": [
    {
      "asset": "asset identifier",
      "service": "optional service",
      "impact": "observed impact",
      "first_seen": "RFC3339 timestamp or null",
      "evidence_ids": []
    }
  ],
  "confidence": {
    "level": "high | medium | low",
    "score": 0.0,
    "reasons": ["evidence-backed reason"]
  },
  "rejected_hypotheses": [
    {
      "hypothesis_id": "hyp-2",
      "statement": "statement",
      "failure_domain": "unknown",
      "component": "component",
      "reason_rejected": "factual reason",
      "contradicting_evidence_ids": [],
      "score_at_rejection": 0.0
    }
  ],
  "missing_evidence": [
    {
      "description": "what could not be established",
      "importance": "high | medium | low",
      "would_change_verdict": true,
      "attempted_sources": ["tool names"],
      "related_hypothesis_ids": []
    }
  ],
  "decision_summary": "short summary of the diagnosis decision"
}
