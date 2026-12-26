Generate competing hypotheses for this incident.

Context:
$context_json

Requirements:
- Produce at least three and at most four distinct, competing hypotheses.
- Include at least one hypothesis with "is_no_incident": true representing the claim that no real incident occurred.
- Each hypothesis must state concrete predictions and what would disprove it.
- Use generic failure domains from: application, configuration, dependency, infrastructure, network, data, security, capacity, unknown.
- Use the supplied selected playbooks as generic guidance for competing hypotheses and tests; they never limit which connectors may be used. Past incidents are hints, not proof.
- Give every hypothesis a unique short id.
- Keep statements, predictions, and disproof concise; output is token-capped.
- Keep internal reasoning brief and return only the compact JSON object.
- Do not reference evidence that has not been collected.
- Temporal closeness to a commit, deployment, or release never proves causation by itself; state what direct evidence would confirm or refute the mechanism.
- If a permission failure is involved, include hypotheses that distinguish the configured database role used by the failed job from wrong-role configuration and from unrelated inspection roles.

Return JSON with this shape:
{
  "hypotheses": [
    {
      "id": "hyp-1",
      "statement": "one-sentence causal claim",
      "failure_domain": "unknown",
      "component": "suspected component",
      "mechanism": "how the failure would produce the symptom",
      "trigger": "suspected initiating event or unknown",
      "predictions": ["observable prediction"],
      "disproof": ["observation that would disprove this hypothesis"],
      "is_no_incident": false,
      "prior": 0.5
    }
  ]
}
