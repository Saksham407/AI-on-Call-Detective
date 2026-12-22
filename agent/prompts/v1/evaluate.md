Evaluate every hypothesis against the collected evidence.

Context:
$context_json

Requirements:
- Return one evaluation for every hypothesis id.
- Reference only evidence ids that exist in the supplied evidence list.
- Record supporting evidence ids, contradicting evidence ids, and missing evidence gaps.
- Use status values from: active, supported, refuted, selected, rejected.
- Set stop to true only when exactly one hypothesis is supported and every rival is refuted or rejected.
- Give a concise factual rationale for each evaluation.

Return JSON with this shape:
{
  "decision_summary": "summary of the evaluation and next decision",
  "evaluations": [
    {
      "hypothesis_id": "hyp-1",
      "status": "active",
      "score": 0.0,
      "supporting_evidence_ids": [],
      "contradicting_evidence_ids": [],
      "missing_evidence": [],
      "rationale": "why this status and score follow from the evidence"
    }
  ],
  "stop": false,
  "selected_hypothesis_id": null
}
