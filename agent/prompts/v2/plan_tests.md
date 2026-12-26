Choose the single next tool call that best separates the competing hypotheses.

Context:
$context_json

Requirements:
- Select exactly one tool from the supplied connector list. Playbook evidence order is guidance, not a restriction: use any connector the evidence requires.
- Supply arguments that satisfy that connector's argument schema.
- Explain which hypotheses the call discriminates and what outcome would support or refute each.
- Prefer the call with the highest expected separation between surviving hypotheses.
- Use the real table and column names in schema_catalog when calling database tools.
- For sql_select, use the exact argument format in sql_select_contract (sql, optional params, limit, timeout_ms); pass wildcard values through params rather than literal % characters.
- Check previous_tool_calls for tool errors and correct the failed arguments instead of repeating them.
- Do not repeat a tool call whose result is already available unless new arguments materially change the test.
- A commit or deployment near the failure is only temporal context; plan a test that directly addresses the proposed mechanism (for example inspect the diff, current setting value, run error, or data result).
- If a failed check is involved, include the test that traces where its rule or threshold is defined and whether it changed recently.
- If a permission failure is involved, confirm the database role used by the failed job from configuration (database_role_confirmation) and inspect privileges for that role, not for unrelated roles.
- Check rule_trace, failed_records, setting_history, and bootstrap evidence before repeating queries; only query values that are still missing.
- Keep decision_summary to at most two sentences, rationale to one sentence, and each expected outcome to one short sentence; output is token-capped.
- Keep internal reasoning brief and return only the compact JSON object.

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
