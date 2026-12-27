# Changelog

Baseline before this accuracy work: tag `baseline-before-accuracy`
(commit `8687671`), `python -m unittest discover -s tests -v` passed 151
tests with 1 skipped.

Each entry lists the change, why it helps on an unrelated platform, its test,
and how to undo it. Undo one entry with `git revert <commit>`.

## 1. LLM errors mark the run ERROR and no-model runs never confirm

- Commit: `d87eca4`
- Change: added `LLMQuotaError`, recorded LLM errors and successful model
  output counts in diagnosis metadata, blocked deterministic confirmation when
  `llm_successes == 0`, made the agent CLI exit non-zero for LLM errors, and
  made eval exclude error runs, stop on quota errors, and resume with
  `--resume-from` / `--resume`.
- Why it helps any platform: separates model/infrastructure failures from
  scored diagnoses instead of rewarding or penalizing a platform for provider
  errors, and makes long multi-scenario evals resumable after quota stops.
- Test: `tests/test_error_handling.py`, plus updated
  `tests/test_platform_portability.py` to use valid model output for the
  second-platform confirmed diagnosis.
- Undo: `git revert d87eca4`

## 2. Preserve valid model diagnoses and label fallbacks

- Commit: `aaba59d`
- Change: stopped replacing valid `false_alarm` / `no_incident` model output
  with the evidence-based template when a failed run exists elsewhere, and
  labeled every deterministic/evidence-based fallback in diagnosis metadata
  (`metadata.fallback`, `metadata.fallback_reason`).
- Why it helps any platform: avoids overwriting a correct model conclusion
  from another domain's failure evidence and makes any template answer
  auditable.
- Test: `tests/test_resilience.py` (`ValidModelOutputPreservationTests`).
- Undo: `git revert aaba59d`

## 3. Failed-run error chain, retries, and good-run comparisons

- Commit: `22fe963`
- Change: added `agent/run_analysis.py` to gather the full masked log chain
  for the failed run, retry signals, and duration/volume comparisons against
  earlier good runs using profile-defined `run_history_metrics`; collected
  full failed-run logs and broader run history; added
  `metadata.run_analysis` and prompt summary lines.
- Why it helps any platform: run-history metric columns and layer facts are
  profile-driven, so the same comparison works for any pipeline schema.
- Test: `tests/test_run_analysis.py`.
- Undo: `git revert 22fe963`

## 4. Reconcile volume and value anomalies across layers and calendar

- Commit: `e3d3d09`
- Change: declared all configured volume and value-anomaly signal names in
  the platform profile, allowed flagged dates to be parsed from signal
  labels or messages, and verified that value anomalies trigger cross-layer
  count reconciliation and generic calendar/planned-event matching.
- Why it helps any platform: any platform can declare its metric signals in
  its profile and get the same layer reconciliation without code changes.
- Test: `tests/test_value_anomaly.py`.
- Undo: `git revert e3d3d09`

## 5. Inspect input one step upstream for missing/null/duplicate values

- Commit: `281fcc9`
- Change: added optional playbook `upstream_inspection_triggers` and
  `agent/upstream_inspection.py`; when a failure mentions those playbook
  terms, the agent automatically queries the immediate upstream dataset from
  lineage/schema for row count, null counts, and duplicate key rows.
- Why it helps any platform: uses lineage, schema evidence, and playbook
  terms rather than hardcoded tables or column names.
- Test: `tests/test_upstream_inspection.py`.
- Undo: `git revert 281fcc9`

## 6. Direct tests for commit causation and hypothesis rejection

- Commit: `99d8c15`
- Change: required non-empty contradicting evidence for refuted/rejected
  hypotheses, blocked commit-timing-only support or rejection (including in
  diagnosis validation), and added prompt v2 with explicit rules (default
  prompt version bumped to `v2`, v1 retained).
- Why it helps any platform: prevents commit/deploy proximity from being
  treated as proof in any repository or domain.
- Test: `tests/test_commit_causation.py`.
- Undo: `git revert 99d8c15`

## 7. Versioned failure-domain mechanisms

- Commit: `6c15d8f`
- Change: added `agent/playbooks/failure_domains.yaml` (versioned) and
  `agent/failure_domains.py`; `incident_status` now delegates text inference
  to that catalog instead of hardcoded error strings, and the playbook loader
  skips the catalog file.
- Why it helps any platform: failure-domain definitions are mechanism-based
  data shared by all platforms and can evolve with a version number.
- Test: `tests/test_failure_domains.py`.
- Undo: `git revert 6c15d8f`

## 8. Confirmed verdict requires direct mechanism evidence and refuted rivals

- Commit: `5724c63`
- Change: added a confirmation-basis check in code; `confirmed` is downgraded
  to `probable` when direct verified mechanism evidence is missing or any
  competing hypothesis is still active. `incident_status` remains independent.
- Why it helps any platform: verdict strength is tied to evidence quality
  rather than platform-specific assumptions.
- Test: `tests/test_resilience.py` (`ConfirmedVerdictBasisTests`).
- Undo: `git revert 5724c63`

## Later improvement: token use under 80,000 per run

- Commit: `728c8b3`
- Change: compacted repeated prompt context (brief playbooks in planning,
  smaller schema/bootstrap summaries, truncated repeated history fields) while
  keeping all collected evidence in the diagnosis.
- Why it helps any platform: reduces repeated prompt overhead for every
  investigation regardless of domain.
- Test: `tests/test_token_use.py`.
- Undo: `git revert 728c8b3`

## 9. Plain HTML incident console served on 8501

- Commit: `d9d507a`
- Change: added the stdlib console server in `ui/console_server.py` and
  `ui/replay_store.py` with plain HTML, CSS and JS in `ui/console/`; replaced
  the Streamlit startup in `ui/Dockerfile` and `docker-compose.yml`; added
  saved-job replay with an explicit Replay label and isolated replay decision
  log; added `tests/test_console_server.py` and browser screenshots in
  `docs/screenshots/`.
- Why it helps any platform: the console reads the generic API and event
  stream only, works offline with local tokens and fonts, keeps log, commit and
  model text as `textContent` data, and still lets the engineer inspect saved
  cases when model quota blocks live calls.
- Test: `tests/test_console_server.py`; full suite `Ran 253 tests in 54.375s`
  (`OK`); Hallmark `sloplint` clean on `ui/console/index.html` and
  `ui/console/console.css`; headless Chrome CDP checks at 1280x720 saved in
  `docs/screenshots/`.
- Undo: `git revert d9d507a`

## 10. Dark spatial console restyle

- Commit: `40a281f`
- Change: replaced the Cobalt light tokens and console styles with a dark
  spatial palette at hue 265, golden-angle accents at 42.5 and 180, ambient
  indigo and teal glows, translucent glass panels, raised hover-lifting cards,
  8/21/55px layered shadows, 13/21px radii, 150 to 250ms motion, a confidence
  ring, first-view what broke / why / what to change, folded Run details and
  folded samples, one page scroll, and glowing numbered causal nodes with the
  root in coral and symptom in teal. Updated `design.md`, `tokens.css`,
  `ui/console/` and `tests/test_console_server.py`; replaced the screenshots
  with 1280x720 and 1920x1080 captures.
- Why it helps any platform: the restyle is entirely token-driven, uses the
  generic API and saved replay unchanged, keeps all log and model text as
  `textContent`, keeps WCAG AA text pairs, and gives the same calm dark spatial
  hierarchy to any incident source.
- Test: full suite `Ran 253 tests in 54.672s` (`OK`); `sloplint` 0 FAIL with
  2 WARN under the explicit depth and hover-lift override; headless Chrome CDP
  checks at 1280x720 and 1920x1080 with new screenshots in
  `docs/screenshots/`.
- Undo: `git revert 40a281f`

## 11. Map / Diagram incident stage rebuild

- Commit: `83a0859`
- Change: rebuilt the console as a full-screen SVG Map / Diagram stage with a
  slim collapsible incident rail, floating verdict card, node-click side
  sheets, Fix and decide sheet, bottom trace timeline and Replay
  investigation playback. Added `ui/console/map.js` with deterministic
  symptom/cause/evidence/root lanes, 1.272 node size steps, glowing nodes and
  paths, spring appearance, ruled-out fade/shrink, supported brighten, coral
  root-to-symptom verdict pulse, camera glide and safe-area fit around the
  verdict card. Added map and motion tokens and updated `design.md` for the
  Map / Diagram macrostructure and R8c motion override.
- Why it helps any platform: the stage is driven by the generic snapshot,
  evidence and trace events, has no page scrolling, keeps calm defaults and
  explore-on-demand, preserves textContent and keyboard access, and scales
  cleanly from 5 to 30 nodes without overlap.
- Test: full suite `Ran 253 tests in 54.804s` (`OK`); `sloplint` 0 FAIL with
  1 WARN; headless Chrome checks at 1280x720 and 1920x1080 including 5-node
  and 30-node overlap checks, step sheets, keyboard focus, reduced motion and
  replay playback; new screenshots in `docs/screenshots/`.
- Undo: `git revert 83a0859`

## 12. Recolour console surroundings

- Commit: `00abc47`
- Change: added the surrounding panel palette tokens at golden-angle hues gold
  85, sky 222.5 and rose 0, then recoloured only the top bar, incident rail,
  verdict card, side sheets, buttons, legend, timeline and inner boxes while
  leaving the map layout, nodes, paths, swatches and map background unchanged.
  Added gold/rose/sky/teal inner-box bars, role-based text colours, and
  distinct gold-check Approve, rose-cross Reject and sky-return Send back
  buttons. Updated `design.md`, `tokens.css` and all screenshots.
- Why it helps any platform: the panel palette is isolated from the map
  tokens, so surroundings can change without touching map geometry or node
  semantics, every surrounding text pair stays at WCAG AA, and the box and
  button identities remain clear for any incident source.
- Test: full suite `Ran 253 tests in 44.976s` (`OK`); `sloplint` 0 FAIL with
  5 WARN for the requested side bars and gold main buttons; headless Chrome
  checks confirmed the surrounding colours, button icons, box bars and
  unchanged map colours at 1280x720.
- Undo: `git revert 00abc47`

## 13. Map layout polish

- Commit: `f62d71d`
- Change: kept the recolour palette unchanged and polished the map stage:
  data-built node headlines with small captions, 55/70/89px nodes, 16px
  headlines (14px in dense Explore), three-line wrapping with no ellipsis,
  grouped "N exhibits" nodes under each cause that open the side sheet, plain
  one-sentence What broke / Why in the verdict card with old/new and
  observed/expected values, long IDs moved to the side sheet, confidence once
  as High and the ring, rail messages in flow, shortened rail cards, visible
  legend in dense mode, and centred safe-area camera fit.
- Why it helps any platform: the map reads directly from generic diagnosis
  check/change fields, shows missing fields honestly, keeps the stage usable
  at 1280x720, 1366x650 and 1920x1080, and reduces evidence clutter without
  changing any colour tokens.
- Test: full suite `Ran 253 tests in 54.413s` (`OK`); `sloplint` 0 FAIL with
  5 WARN for the requested bars/buttons; browser checks at all three sizes
  plus 5/30-node overlap checks passed with no browser errors; new closed/open
  screenshots in `docs/screenshots/`.
- Undo: `git revert f62d71d`

## 14. Neural Explore, New signals and map animations

- Commits: `1e57ec8`, `ebba958`
- Change: restored individual exhibit nodes in Explore spread across two or
  three columns with curved real links and fading trail pulses; added hover and
  focus labels, connected-node highlighting, exhibit click sheets, staggered
  breathing appearance, safer 30-node layout, and a top-rail New signals
  section with Refresh, 10-second auto-refresh, newest-first ordering and
  Investigate buttons. Added canvas/SVG opening fly-in and synapse links,
  thinking waves, ruled-out particle bursts, verdict coral shockwave, pointer
  parallax star field, camera glide, magnetic buttons, Calm switch, reduced
  motion still mode, hidden-tab pause and decision ripple seal.
- Why it helps any platform: animations come only from the generic snapshot,
  evidence and trace events with no fake nodes or libraries; the map stays
  readable, keyboard accessible and at 60 fps with 30 nodes while the new
  signal rail works with any live signal source.
- Test: full suite `Ran 253 tests in 45.486s` (`OK`); `sloplint` 0 FAIL with
  5 WARN; browser checks confirmed 21 nodes / 15 exhibits / 3 columns /
  20 links / 15 pulses, hover highlight, click exhibit, Calm, reduced motion,
  decision seal, hidden-tab pause and New signals auto-refresh; measured
  60.1 fps for 21 nodes and 60.6 fps for 30 nodes in GPU headless Chrome.
- Undo: `git revert ebba958 1e57ec8`

## 15. Running-state console text and rebuilt fault lab

- Commits: `98e23de`, `734d9bf`
- Change: while a 8501 job is running, the verdict card, job card and map
  headline show "Investigating" with the current step instead of "Not reported"
  or "not recorded", and confidence is shown as High / Medium / Low (Pending
  while unavailable) with no percentage or score text. Rebuilt port 8502 as a
  stdlib HTML test lab in the same warm-panel/blue-background design family,
  with a persistent "breaks the pipeline on purpose / agent cannot reach it"
  note, connected 6-node SVG pipeline that lights the broken stage and heals
  on reset, health, failure-class grouped faults, confirm-before-inject,
  Reset, live plain progress, console new-signal link, disabled buttons while
  busy, and short errors with folded details. Fault CLI logic and agent/API
  are unchanged.
- Why it helps any platform: running states are honest and plain instead of
  showing missing-field fallbacks; the test lab uses generic fault metadata
  and pipeline artifacts, stays isolated from the agent, and makes injections,
  recovery and new signals observable without touching fault logic.
- Test: full suite `Ran 258 tests in 61.484s` (`OK`); browser checks verified
  running-state text on 8501 and the 8502 baseline plus fake inject, reset,
  heal and error flows at 1280x720 with no page scroll and no console errors.
- Undo: `git revert 734d9bf 98e23de`

## 16. Fault lab label wrap, monitor warm-up and network isolation

- Commits: `6973d79`, `468382a`
- Change: fixed warm-up latency alerts by requiring three prior successful
  baseline durations in the operational monitor (keeping the same factor and
  minimum delta for real slowness), wrapped pipeline labels and descriptions
  inside each node column, corrected API/GCP/SQL/database labels, marked all
  faults as simulated, and isolated demo-panel on its own lab Docker network
  with no agent API URL or dependency. Reset three times with zero signals.
- Why it helps any platform: warm-up runs no longer create false latency
  signals while real slow runs after baseline still alert; the test lab labels
  read correctly, faults are clearly simulated, and the agent cannot reach the
  lab container over the network.
- Test: root suite `Ran 259 tests in 60.760s` (`OK`); platform operational
  monitor tests `6 passed`; three resets each ended with 0 signals and
  `signals_emitted: 0`; browser checks at 1280x720 and 1920x1080 showed zero
  label overlaps; agent-api cannot resolve demo-panel.
- Undo: `git revert 468382a 6973d79`

## 17. Leak-check wording cleanup

- Commit: `b017ec9`
- Change: removed scenario identifiers and evaluation wording from
  `docs/PROGRESS.md` and reworded the evaluation labels directory rule in
  `AGENTS.md`; the platform leak tests and runtime copy were left unchanged.
  Confirmed no connector allowed root covers those notes, but sanitized them
  because the platform tests treat them as agent-visible.
- Why it helps any platform: agent-visible notes no longer expose scenario
  identifiers or evaluation wording while the leak checks keep their full
  strength and scope.
- Test: platform profile `14 passed in 20.76s`; root suite `Ran 259 tests in
  61.313s` (`OK`).
- Undo: `git revert b017ec9`

## 18. Fresh-clone runtime permissions, input masking, portability and isolation fixes

- Change: added `service/prepare_runtime.py` and made root `runtime-init`
  prepare `runtime/agent_runs` for the non-root agent while keeping the
  container hardening; masked signals, labels, attributes, incident context,
  reviewer comments and human guidance before model calls, files, traces and
  reports; removed the first-platform config filename from playbooks and layer
  names from console lineage ranking (now profile/lineage driven); updated the
  README to the newest evaluation with its two errors and baseline wins; bound
  the fault lab port to host loopback and mapped `host.docker.internal` for
  the agent container; made the fault lab caption follow real health status
  with an unknown state.
- Why it helps any platform: fresh Linux clones can run the non-root agent,
  sensitive values never leave the agent through prompts, files, traces or
  reports, portability is enforced for playbooks and console lineage, and the
  fault lab cannot be reached from the agent by service name, gateway or host
  gateway.
- Test: root suite `Ran 275 tests in 69.312s` (`OK`) with the stack running;
  platform suite `14 passed in 12.05s` after rebuilding the stale test image;
  live isolation probe blocked service name,
  gateway and `host.docker.internal`; clean-clone root-owned `agent_runs`
  became `agent`-owned and writable; reduced-motion before/after screenshots
  matched pixel-for-pixel at 1280x720 and 1920x1080.
- Undo: `git revert c2b43f5`

## 19. Deliverable docs, agent-built approval packages and demo runbook

- Change: regenerated `approval_packages/` with `agent/approval.py` from real saved runs
  (3 practice packages from `traces/`, 10 valid evaluation packages from
  `eval/reports/eval-20261226T194022Z-r1/`), each with `package.json`, `report.md` and
  copied `trace.jsonl`; added `approval_packages/README.md` indexing sources and listing
  the two errored evaluation incidents with no package; updated `README.md`,
  `docs/DESIGN.md` (1,740 words), `docs/USAGE_DECLARATION.md` to latest measured eval
  results and coding tools; added `docs/DEMO.md` with a 5-minute live/replay runbook.
- Why it helps any platform: package evidence comes from the agent's own builder and
  trace copies, missing/errored incidents are listed rather than invented, and limits
  including the console page-refresh behaviour, measured eval numbers and replay
  announcements are stated for any simulated or real platform.
- Test: `python -m unittest discover -s tests -v` with the root Docker Compose stack
  running: `Ran 275 tests in 64.570s` (`OK`); secret scan of changed deliverables: 0 hits
  and `.env` ignored; all 13 packages validate.
- Undo: `git revert <this commit>`
