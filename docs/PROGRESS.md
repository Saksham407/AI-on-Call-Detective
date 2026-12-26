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
  are allowed by the schema but have no dedicated diff builder yet (model fallback can
  propose them).
- Proposals remain read-only and still require a separate, explicitly authorized human
  approval workflow before anything can be applied.

## Approval packages, human gate and recommender model fallback (2026-12-26)

### Task

Build versioned JSON approval packages and readable reports (one-screen summary first,
then incident, timeline, evidence, rejected causes, options, risks and trace link). Add a
gate with approve, reject and send-back-with-comment decisions. Send back reruns the
investigation with the comment as human guidance and creates a new package version.
Approve/reject only record the decision: nothing executed, nothing marked applied. Keep an
append-only decision log with reviewer, time and package hash inside the agent's own job
folder. Add API endpoints and tests, including proof that approval changes no investigated
file or table. Add recommender model fallback for unfamiliar causes using the same code
validation checks, with a test for a cause no rule covers.

### What changed

- `agent/approval.py` (new): versioned package builder (`schema_version` `1.0`), SHA-256
  package hash, validator, readable markdown report renderer, and `ApprovalPackageStore`
  managing `approval_packages/vN/` and append-only `decision_log.jsonl` inside the job
  folder. Packages always store `applied=false` and `executed=false`; options keep
  `NOT APPLIED` diffs.
- `service/jobs.py`: builds package v1 after diagnosis; archives version artifacts under
  the job folder; exposes package/report/decision methods; `approve`/`reject` only append
  to the decision log; `send_back` requires a comment, reruns with `human_guidance`,
  snapshots new trace/diagnosis artifacts and builds package v2 (chained previous version
  and hash).
- `service/api.py`: approval package, versioned package, markdown report, decision-log
  list, and decision POST endpoints under `/jobs/{job_id}/approval-package/...` plus
  `/approval-packages/{package_id}/...` aliases (optional `package_hash` binding).
- `agent/state_machine.py`: `IncidentAgent.run(incident, human_guidance=None)` passes
  guidance into prompt context and emits a `HUMAN_GUIDANCE` trace event; RECOMMEND calls
  the model when rule-based options do not fit an unfamiliar cause (non-core/unknown
  domain), with budget handling and graceful fallback.
- `agent/recommend.py`: model proposal builder using the same validation code (citations
  verified against evidence, risks/validation/rollback required, unified diff applied only
  in a temporary copy with real-file hash unchanged, unsafe/withheld handling for
  instruction-like evidence, lineage components).
- `agent/schemas.py`: `ModelRecommendationProposal` / `ModelRecommendationOutput`.
- `agent/prompts/v1/recommend.md`, `agent/prompts/v2/recommend.md` (new).
- `tests/test_approval.py` (new): package schema/hash/report order, approve changes no
  investigated file or SQLite table and leaves package bytes unchanged, reject/hash
  mismatch, append-only log inside job folder, send-back rerun with guidance and new
  version, human guidance reaching prompts, FastAPI endpoint test (skipped locally when
  fastapi/httpx is not installed).
- `tests/test_recommend.py`: unfamiliar-cause model fallback accepted after temp-copy diff
  validation; model option with a non-applying diff rejected.
- `README.md`, `docs/DESIGN.md`: documented approval gate, storage, endpoints and fallback.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 198 tests in 16.852s
OK (skipped=3)
```

Skipped tests and reasons:
- `test_agent_api_container.AgentApiContainerGitTests` (setUpClass): `agent-api container is not running` (Docker not available).
- `test_approval.ApprovalApiTests.test_api_endpoints_read_package_report_and_record_decision`: `fastapi/httpx are not installed; endpoint logic is covered by manager tests`.
- `test_profile_queries.LiveProfileQueriesTest` (setUpClass): live database not available (connection refused on port 55432).

### Still open

- No UI controls for the approval gate yet; API and package/report files exist.
- Decision log is per job under `runtime/agent_runs/{job_id}/approval_packages/`; no
  cross-job index endpoint or UI viewer yet.
- FastAPI route integration test runs only where `fastapi` and `httpx` are installed; in
  this environment those packages are absent, so the unskipped tests exercise the same
  logic through `JobManager`.
