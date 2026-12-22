Choose the single next tool call that best separates the competing hypotheses.

Context:
$context_json

Requirements:
- Select exactly one tool from the supplied connector list.
- Supply arguments that satisfy that connector's argument schema.
- Explain which hypotheses the call discriminates and what outcome would support or refute each.
- Prefer the call with the highest expected separation between surviving hypotheses.
- Do not repeat a tool call whose result is already available unless new arguments materially change the test.

Return JSON with this shape:
{
  "decision_summary": "why this is the most discriminating next test",
  "tool_call": {
    "tool": "connector name",
    "arguments": {},
    "rationale": "how the result separates hypotheses",
    "discriminates": {
      "hypothesis-id": "expected outcome under this hypothesis"
    },
    "separation_score": 0.0,
    "targets": ["hypothesis-id"]
  }
}
