Synthesize the final diagnosis from the validated hypotheses, evaluations, evidence, timeline, and lineage.

Context:
$context_json

Requirements:
- Use only evidence ids present in the supplied evidence list.
- Use selected playbooks only as generic guidance for competing causes, look-alike causes, symptom-vs-cause separation, severity hints, and missing-evidence reporting; never treat a playbook or past incident as proof.
- Every root_cause, causal_chain, timeline, affected_assets, and rejected_hypotheses claim must include evidence_quote: a short exact quote or numeric value copied from one of its cited evidence records.
- The asserted cause must precede the symptom in the timeline; set onset_at from a cited evidence timestamp (for a setting change use the introducing commit timestamp/date).
- Use rule_trace, failed_records, setting_history, and bootstrap evidence together; include previous/current setting values and measured metric_value/threshold when present.
- For failed checks, explain where the rule or threshold is defined and whether it changed recently; cite evidence ids.
- For any setting or code involved, report when its current value was introduced (commit and previous value) or state what could not be checked; cite evidence ids.
- If a permission failure is involved, state the database role the failed job used as confirmed from configuration evidence and cite that config evidence id; distinguish it from other roles inspected.
- Every number in root_cause must match the cited evidence and refer to the same quantity as the failed check.
- Do not attribute causation to a commit, deployment, or release from temporal proximity alone; cite direct evidence of the mechanism such as the relevant diff, setting value, or failed run/check, and state what could not be tested.
- Do not reject a competing hypothesis in rejected_hypotheses without a direct test and contradicting evidence ids addressing it.
- Do not include timestamps or derived numbers in root_cause text unless they appear in cited evidence.
- Keep root_cause.summary to at most three sentences, causal_chain to at most four steps, timeline to at most six entries, affected_assets to at most three, confidence.reasons to at most three, and rejected_hypotheses to at most four; output is token-capped.
- Respect source_data_range: dates outside it are outside source coverage, not missing data.
- The timeline must be chronological and every entry must cite evidence ids.
- Confidence reasons must cite evidence ids or state an explicit evidence gap.
- For verdict confirmed or probable, provide root-cause evidence ids and at least one affected asset.
- For verdict inconclusive, provide at least one missing_evidence item and low or medium confidence.
- For verdict no_incident, explain why the observed signals are benign.
- For volume or metric signals, use VOLUME_STANDARD_EVIDENCE collected in code and compare only like quantities of the configured quantity across all configured layers; do not mix unrelated event counts with that quantity.
- Use verdict false_alarm only when VOLUME_STANDARD_EVIDENCE shows reconciles_across_layers=true, runs_healthy=true, checks_healthy=true, and cited evidence (config, calendar, planned event, or recent commit) explicitly explains the expected volume change for the flagged date. Otherwise use inconclusive.
- For verdict false_alarm, cite the reconciled count evidence and the expected-change explanation evidence in root_cause.evidence_ids; severity is set to the lowest tier SEV4 in code.
- Report the first affected component, upstream and downstream impact, business impact, whether an SLA was breached, how many downstream components were affected, affected assets, data loss risk, and whether the impact is ongoing. Severity is computed in code from versioned policy using business impact, affected assets, data loss risk, ongoing state, SLA breach, and downstream spread.
- Do not include credentials or secrets in any field.
- Keep internal reasoning brief and return only the compact JSON object.

Return JSON with this shape:
{
  "verdict": "confirmed | probable | no_incident | false_alarm | inconclusive",
  "failure_domain": "data_pipeline | schema_contract | sql_transformation | gcp_service_config | auth_permissions_connectivity | infrastructure_config_change | api_rate_limit_dependency | data_quality | application_code | unknown",
  "severity": "critical | high | medium | low | info",
  "root_cause": {
    "summary": "one to three sentence explanation",
    "component": "primary failing component",
    "mechanism": "failure mechanism",
    "trigger": "initiating event or unknown",
    "onset_at": "RFC3339 timestamp or null",
    "evidence_ids": [],
    "evidence_quote": "short exact quote or value that appears in cited evidence"
  },
  "causal_chain": [
    {
      "step": 1,
      "claim": "one link in the causal chain",
      "component": "component",
      "mechanism": "mechanism",
      "at": "RFC3339 timestamp or null",
      "evidence_ids": [],
      "evidence_quote": "short exact quote or value that appears in cited evidence"
    }
  ],
  "timeline": [
    {
      "timestamp": "RFC3339 timestamp",
      "phase": "onset | propagation | detection | mitigation | unknown",
      "description": "what happened",
      "service": "optional service",
      "asset": "optional asset",
      "evidence_ids": [],
      "evidence_quote": "short exact quote or value that appears in cited evidence"
    }
  ],
  "affected_assets": [
    {
      "asset": "asset identifier",
      "service": "optional service",
      "impact": "observed impact",
      "first_seen": "RFC3339 timestamp or null",
      "evidence_ids": [],
      "evidence_quote": "short exact quote or value that appears in cited evidence"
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
      "score_at_rejection": 0.0,
      "evidence_quote": "short exact quote or value that appears in cited evidence"
    }
  ],
  "missing_evidence": [
    {
      "description": "what could not be established",
      "importance": "high | medium | low",
      "would_change_verdict": true,
      "attempted_sources": ["tool names"],
      "related_hypothesis_ids": [],
      "how_to_get": "concrete source or query that would obtain this evidence"
    }
  ],
  "impact": {
    "first_affected_component": "earliest affected component",
    "upstream_impact": ["upstream components or dependencies"],
    "downstream_impact": ["downstream components or assets"],
    "business_impact": "critical | high | medium | low | description of business impact",
    "sla_breach": false,
    "downstream_spread": 0,
    "affected_asset_count": 0,
    "data_loss_risk": "confirmed | likely | possible | none | unknown",
    "ongoing": true
  },
  "decision_summary": "short summary of the diagnosis decision"
}
