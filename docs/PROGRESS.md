# Progress

## RECOMMEND state after diagnosis (2026-12-26)

### Task

After diagnosis, add a `RECOMMEND` state that outputs 1 to 3 read-only remediation
options (`code`, `config`, `infrastructure`, `permission`, `data correction`, `wait`,
`escalate`). Each option must name the exact repository file or setting, carry a
proposed diff labelled `NOT APPLIED`, explain why it addresses the cause, list risks,
lineage-impacted components, validation steps, rollback steps and what happens if
nothing is done, and cite evidence for every claim. Diffs must be checked against a
temporary copy only and never applied to the real repository. Inconclusive diagnoses
propose next checks, not fixes. Instruction-like evidence makes an influenced diff
unsafe.

### What changed

- `agent/schemas.py`: added `AgentState.RECOMMEND`, `RemediationType`,
  `ClaimCitation`, `TempCopyCheck`, `RecommendationOption`, `NextCheck`, and
  `Diagnosis.recommendations` / `Diagnosis.next_checks` (additive schema fields).
  Extended evidence-reference validation to cover recommendations and next checks.
- `agent/recommend.py` (new): deterministic recommendation builder. Derives config
  setting rollbacks from setting history / git diffs, permission grants from permission
  evidence and the profile-defined permission file, optional code reverts for
  application-code domains, plus `wait` and `escalate` alternatives. Every narrative
  field, risk, validation step and rollback step has a citation checked against the
  cited evidence. Inconclusive verdicts emit only `next_checks` from missing evidence.
  Instruction-like evidence marks influenced diffs unsafe and withholds the patch.
  Diff checks write only inside `tempfile.TemporaryDirectory`, apply/verify there, and
  confirm the real file hash is unchanged; `applied` is always false.
- `agent/state_machine.py`: added `_finalize_with_recommendation` and wired it after
  diagnosis and in fail-safe paths; emits a `RECOMMEND` trace event with read-only and
  safety counters. No LLM call is added.
- `agent/verifier.py`: exposed public quote-verification helpers reused by the
  recommendation validator.
- `config/platform_profile.yaml`: added profile facts for the remediation permission
  SQL file and least-privilege ordering (platform facts stay in the profile).
- `tests/test_recommend.py` (new): config diff on a temp copy with real file unchanged,
  permission grant option, inconclusive next checks, instruction-like evidence marking
  a diff unsafe/withheld, and an end-to-end bundle run asserting the `RECOMMEND` trace
  event and unchanged bundle file.
- `README.md`, `docs/DESIGN.md`: documented the `RECOMMEND` state and read-only
  recommendation guarantees.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 188 tests in 35.185s
OK (skipped=2)
```

### Still open

- No recommendation UI rendering yet; recommendations are in `diagnosis.json` and the
  API/UI snapshot payload but not rendered in `ui/app.py`.
- Only config rollback, permission grant, optional application-code revert, wait and
  escalate option builders exist; `infrastructure` and `data_correction` enum values
  are allowed by the schema but have no dedicated diff builder yet.
- Proposals remain read-only and still require a separate, explicitly authorized human
  approval workflow before anything can be applied.
