Evaluate every hypothesis against the collected evidence.

Context:
$context_json

Requirements:
- Return one evaluation for every hypothesis id. Use selected playbook confirming and disproving tests as guidance, and treat past incidents as hints rather than proof.
- Reference only evidence ids that exist in the supplied evidence list.
- Record supporting evidence ids, contradicting evidence ids, and missing evidence gaps.
- Use status values from: active, supported, refuted, selected, rejected.
- Set stop to true only when exactly one hypothesis is supported and every rival is refuted or rejected.
- Temporal closeness to a commit, deployment, or release is not proof and cannot support a commit-caused hypothesis or refute a rival by itself; cite direct test evidence for the mechanism.
- Reject or refute a hypothesis only after a direct test that addresses its prediction or disproof; cite the contradicting evidence ids from that test.
- For any failed check, evaluate whether its rule or threshold definition was traced and whether it changed recently.
- For permission failures, verify the configured database role used by the failed job against its privileges instead of attributing the failure to an unrelated role.
- Respect source_data_range: dates outside it are not missing data.
- Keep decision_summary to at most two sentences and each rationale to one sentence; output is token-capped.
- Keep internal reasoning brief and return only the compact JSON object.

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
