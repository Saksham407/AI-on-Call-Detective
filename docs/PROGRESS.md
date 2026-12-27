# Progress

## Deliverable docs, agent-built approval packages and demo runbook (2026-12-28)

### Task

Change no code, design or animations. Update README, DESIGN (4 pages at most), usage
declaration (all models, tokens, tool calls, external services, coding tools) and the
approval packages (JSON and readable, made by the agent from real saved runs, one per
practice and evaluation incident) with their traces; list incidents with no package
instead of inventing one; state limits including that the console may need a page
refresh after a job finishes; write a 5-minute demo runbook with a real fault, approve
and send back, a false alarm and an announced replay fallback; then run all tests, check
for secrets, commit and push.

### What changed

- `approval_packages/`: regenerated with the agent's own `agent/approval.py` builder
  (`build_approval_package`, `validate_approval_package`, `render_approval_report`) from
  real saved runs. Added `practice/` (3 packages from saved live traces under `traces/`)
  and `evaluation/` (10 valid packages from the latest eval run artifacts), each with
  `package.json`, `report.md` and copied `trace.jsonl`; removed the older hand-shaped
  top-level folders. All 13 packages validate, keep `applied=false`/`executed=false`,
  label diffs `NOT APPLIED`, and carry `decision_status=pending_review`.
- `approval_packages/README.md`: package index, source runs, and the no-package list for
  the SQL join duplicates and network connectivity failure evaluation incidents (both
  saved runs ended with `LLMValidationError`, return code 1, excluded from scored means).
- `README.md`: updated console/fault-lab labels, submission artifacts and package
  structure, added the demo link, noted that the console may need a manual page refresh
  after a job finishes, and noted that the practice packages predate `RECOMMEND` so they
  have no options.
- `docs/DESIGN.md`: kept at 4 pages or less (1,740 words) and updated components for the
  plain HTML console and isolated fault lab, saved-run/package inventory, latest eval
  table (`eval-20261226T194022Z-r1`), limits and Level 2 plan.
- `docs/USAGE_DECLARATION.md`: updated to the latest eval measured results (model
  labels, endpoint, prompt `v2`, settings, 10 scored-run token/tool totals plus all-12
  and trace-line figures, baseline totals, external services, libraries, coding tools).
- `docs/DEMO.md`: new 5-minute runbook with live bad configuration fault, approve and
  send back, holiday false alarm, announced replay fallback, measured timing limits and
  the console refresh caveat.

### Test result

`python -m unittest discover -s tests -v` with the root Docker Compose stack running:

```
Ran 275 tests in 64.570s
OK
```

Earlier run without the stack: `Ran 270 tests in 62.333s` (`OK`, 4 live tests skipped).
Secret check: `.env` ignored (`git check-ignore .env` prints `.env`), not tracked, and a
scan of changed deliverables found 0 secret-pattern hits. All 13 approval packages
revalidated and all 13 copied traces are non-empty.

### Still open

- None for this task. The latest evaluation report still predates later fixes, and the
  two errored evaluation incidents remain without packages by design.

## Portability, masking, isolation and caption fixes (2026-12-28)

### Task

Fix six items without changing design, layout, colours or animations on ports
8501 and 8502 and without weakening tests: fresh-clone write access for the
non-root agent container on Linux and Windows; masking secrets and personal
data in signals, labels, attributes, reviewer comments and human guidance
before any model call, file, trace or report; move the config filename in
playbooks and layer names in the console into the platform profile or lineage
data and extend the portability test; update the README to the newest
evaluation with its two errors, where the baseline wins and its predating later
fixes while keeping older reports; prove the agent container cannot reach port
8502 by service name, gateway or `host.docker.internal`; make the fault lab
caption follow real health status and show unknown when unverified.

### What changed

- `service/prepare_runtime.py` (new) and `docker-compose.yml`: `runtime-init`
  (root) now runs `python service/prepare_runtime.py` before the platform repo
  initialisation, creating `runtime/agent_runs` and chowning it to
  `10001:10001`. The `agent-api` service keeps its non-root user, read-only
  root, dropped capabilities, `no-new-privileges`, tmpfs and `:rw` job mount.
  `tests/test_runtime_permissions.py` covers compose hardening, chown behaviour
  and the live container write check.
- Masking: `service/signals.py` masks normalized signals, pass-through incident
  contexts, loaded artifacts/samples and derived incidents; `agent/bundles.py`,
  `agent/state_machine.py` and `service/jobs.py` mask incident context and
  human guidance before model calls, files and traces; `agent/approval.py`
  masks reviewer comments and guidance before packages and reports;
  `ui/replay_store.py` masks replay reviewer comments before the replay log;
  `ui/Dockerfile` copies `safety/` for the replay server. Added
  `tests/test_masking_flow.py` with planted secrets and personal data across
  signals, labels, attributes, reviewer comments and guidance, checking model
  prompts, files, traces, reports and decision logs.
- Playbooks `agent/playbooks/*.yaml` no longer name the first platform's
  config file; the config connector falls back to `config.primary` in the
  active profile. `ui/console/console.js` no longer hardcodes the carrier API
  name or raw/staging/mart/ops/warehouse prefixes; lineage columns are ranked
  from lineage node/edge topology and explicit layer data, with only generic
  URI/source fallback. `tests/test_platform_portability.py` now scans
  `ui/console` as well, checks the playbooks and console for those names and
  asserts each profile's own config primary.
- `README.md`: latest evaluation section now uses the newest report, lists its
  two agent validation errors, the metrics where the baseline wins (detection,
  root cause, failure domain, cost/time) and states that the report predates
  later fixes; older reports remain under `eval/reports/`.
- `docker-compose.yml`: the demo panel publishes on `127.0.0.1` only, remains
  on its isolated lab network and `agent-api` maps `host.docker.internal` to
  `127.0.0.1`; the existing banner wording remains true.
  `tests/test_demo_panel.py` tests the live agent container against service
  name, default gateway and `host.docker.internal` (all blocked) plus the
  compose isolation settings.
- `demo/panel_state.py` now computes the pipeline caption from the real health
  status (succeeded, failed, or unknown when missing/unrecognised) and
  `demo/panel.js` renders that caption; tests cover missing, failed and
  succeeded health statuses.

### Test result

Root suite with the root compose stack running (live database and container
tests enabled):

```
python -m unittest discover -s tests -v
Ran 275 tests in 69.312s
OK
```

Platform suite (after rebuilding the stale `platform-test` image, which had
omitted the newer warm-up latency test):

```
docker compose --profile test build test
docker compose --profile test run --rm test pytest -v tests
14 passed in 12.05s
```

Live isolation probe from `agent-api`:

```
{"gateway": "blocked:URLError", "host_docker_internal": "blocked:URLError", "service_name": "blocked:URLError"}
```

Clean-clone Linux permission proof (folder created root-owned 755 before the
fix, then prepared by `service/prepare_runtime.py`):

```
BEFORE:
drwxr-xr-x 2 root root 4096 ... runtime/agent_runs
NONROOT_BEFORE=denied
AFTER_PREPARE:
drwxr-xr-x 2 agent agent 4096 ... runtime/agent_runs
NONROOT_AFTER=writable
```

Screenshots compared before and after with reduced motion at 1280x720 and
1920x1080: both screens had zero differing pixels (the fault lab 1920 capture
was retaken once to remove a transient render difference and then matched
exactly). `node --check` passed on `ui/console/console.js` and
`demo/panel.js`.

### Still open

- None for this task. The evaluation report still predates these fixes, so
  rerunning the evaluation later would refresh its numbers.

## Leak-check wording cleanup (2026-12-27)

### Task

Fix the two failing platform leak-check tests, show each failing line and
whether any agent connector can actually read that file, remove scenario
identifiers and evaluation wording from anything the agent can read (or move
those notes out of reach), do not weaken or narrow the leak test, then run the
platform and root tests and commit.

### Failing lines observed

- `test_fault_name_leak.py:73`: `AssertionError: leaked fault identifier
  <scenario identifier> in file /workspace/docs/PROGRESS.md` (first match at
  line 161; two further historical lines also carried identifiers).
- `test_fault_name_leak.py:189`: `AssertionError: harness marker <marker>
  leaked in /workspace/docs/PROGRESS.md` (line 735; AGENTS.md line 20 also
  carried the same marker and would fail next).

### Connector readability

Checked `connectors/` and `safety/paths.py`. Connector reads are restricted to
`platform/config` (plus the platform compose file), `platform/docs/incidents`,
`platform/artifacts`, `platform/docs/lineage`, `platform/warehouse/sql`,
`bundles/`, and `runtime/platform-repo`; forbidden path components also block
the evaluation directory and fault folders. `docs/PROGRESS.md` and `AGENTS.md`
are outside every connector allowed root, so no agent connector can read them
directly. The platform leak tests still treat both as agent-visible, so both
were sanitized rather than narrowing the test.

### What changed

- `docs/PROGRESS.md`: replaced scenario identifiers in historical browser and
  cleanup notes with generic wording; replaced the evaluation-directory path
  and expected-target wording with plain descriptions; removed the leak wording
  from the prior progress note.
- `AGENTS.md`: reworded the evaluation labels directory rule without the exact
  marker text; the rule itself is unchanged.
- `platform/tests/test_fault_name_leak.py` and its runtime copy were not
  changed.

### Test result

`docker compose --profile test run --rm test`

```
14 passed in 20.76s
```

`python -m unittest discover -s tests -v`

```
Ran 259 tests in 61.313s
OK
```

### Still open

None for this task.

## Fault lab label wrap, monitor warm-up and network isolation (2026-12-27)

### Task

On port 8502, keeping the design and fault logic: make stage labels and
descriptions wrap within each node width with no overlap at 1280x720 and
1920x1080; investigate the healthy-baseline `pipeline.ingestion_duration_ms`
signal and fix the monitor generically so warm-up runs do not alert without
hiding real slowness, then reset three times and show zero signals; write API,
GCP, SQL and database correctly and mark simulated faults; test whether
`agent-api` can reach the demo panel and isolate them with separate Docker
networks; run tests, verify in a browser and commit.

### What changed

- `platform/ingestion/app/monitor_core.py` and `platform/config/pipeline.yaml`
  (commit `6973d79`): latency alerts now require the configured warm-up
  baseline of 3 prior successful durations (default and config both 3). The
  baseline factor and minimum delta are unchanged, so real slowness after the
  warm-up still alerts. Added a warm-up test and updated the latency test to
  use three prior samples.
- `demo/panel.js` and `demo/panel.css`: wrapped pipeline stage labels and
  descriptions within 14 characters per line using SVG `tspan` lines, increased
  label/detail separation so there is no overlap at 1280x720 or 1920x1080,
  and added "Simulated" badges, simulated wording in the confirm dialog and
  pipeline caption. Text content keeps spaces between wrapped lines.
- `demo/panel_state.py`: acronym-aware labels now render API, GCP, SQL and
  database correctly, pipeline detail says PostgreSQL storage, and each fault
  carries `simulated: true`.
- `docker-compose.yml`: demo-panel now joins only the `lab` network
  (`incident-agent-lab`), with no agent API URL environment and no dependency on
  agent-api; the agent and UI stay on the default network. Banner wording is
  now true because `agent-api` cannot resolve or reach the panel.
- `tests/test_demo_panel.py`: checks acronym labels, simulated flags,
  PostgreSQL detail and compose network isolation.
- `docs/screenshots/09-fault-lab-1280x720.png` and
  `10-fault-lab-1920x1080.png`: refreshed fault lab captures.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 259 tests in 60.760s
OK
```

`PYTHONPATH=platform/ingestion;platform python -m pytest platform/tests/test_operational_monitor.py -q`

```
6 passed in 0.20s
```

`node --check demo/panel.js` and `python -m py_compile` passed. The platform
platform profile test ran 12 passed with 2 pre-existing leak-check
failures from older progress entries; the operational monitor tests and all
root tests pass.

Reset verification through the panel API: three consecutive resets all
finished with `success=True`, `exit_code=0`, pipeline status `succeeded`, 0
lines in `platform/artifacts/signals.jsonl` and `signals_emitted: 0` in
`pipeline_status.json`.

Browser checks at 1280x720 and 1920x1080: no page scroll; pipeline label and
description bounding boxes have zero overlaps and stay inside each node's
column width; stage text wraps as "Loads and transforms", "PostgreSQL storage"
and similar; all 11 fault labels show API, GCP, SQL and database correctly with
11 Simulated badges and 11 Inject buttons; confirm dialog says "Inject
simulated fault"; health shows succeeded with 0 signals; no browser errors.

Network isolation check: demo-panel is attached only to
`incident-agent-lab`, agent-api only to `incident-agent_default`; a request
from `agent-api` to `http://demo-panel:8502/api/panel/state` fails with name
resolution error, while the host browser still gets 200 on port 8502.

### Still open

- The fault lab remains a test lab; the persistent note and Simulated badges
  make that explicit.
- The legacy `demo/panel.py` and `ui/app.py` files remain for reference but are
  not started.

## Running-state console text and rebuilt fault lab (2026-12-27)

### Task

On port 8501 show "Investigating" with the current step instead of "Not
reported" or "not recorded" while a job runs, and show confidence as High,
Medium or Low, never as a percentage. Rebuild the demo panel on port 8502 in
the same design family from `design.md` and `tokens.css` (warm panels, blue
map background, calm animation), clearly a test lab with a persistent note
that it breaks the pipeline on purpose and the agent cannot reach it. Draw the
pipeline as connected nodes, light up the part each injected fault breaks,
heal on reset, no page scroll at 1280x720, pipeline health, faults grouped by
failure class, one Inject button each with confirmation, Reset, live plain
progress, link to the new signal in the console, disabled buttons while a job
runs, short errors with folded details, isolated from the agent with
credentials unchanged, and no fault logic or agent changes.

### What changed

- `ui/console/console.js` and `map.js` (commit `98e23de`): added
  `currentRunStep` and running-state diagnosis facts so a running job shows
  "Investigating" with its current step in the verdict card, job card, and map
  root/cause headline; replaced running fallbacks with the current step and a
  pending recommendation message; confidence renders as High / Medium / Low
  (or Pending while not available) with no percentage or score text; live
  trace events update the running step, map headline and card.
- `demo/panel_server.py` and `demo/panel_state.py`: new stdlib server and
  isolated job state for port 8502. It reads fault metadata from
  `faults/cli.py` with AST, runs the existing `faults/cli.py inject|reset`
  unchanged in a background thread, exposes `/api/panel/state`,
  `/api/panel/inject` and `/api/panel/reset`, rejects concurrent jobs with
  409, tracks plain-language phases from fault state and pipeline artifacts,
  and returns health, latest signal, pipeline node/edge definitions and short
  error plus details. It never calls the agent API and does not change
  credentials.
- `demo/panel.html`, `demo/panel.css`, `demo/panel.js`: rebuilt warm-panel,
  blue-background test lab with the persistent note, 6-node connected SVG
  pipeline that lights the affected stage on injection and heals on reset,
  pipeline health, two-column failure-class fault groups, per-fault Inject
  buttons with a confirm dialog, Reset, live progress, short error with
  folded details, new-signal link to the console, disabled buttons while busy
  and a 1280x720 no-scroll layout. Dynamic content uses textContent only.
- `demo/Dockerfile` and `demo/requirements.txt`: container now runs
  `python /app/demo/panel_server.py` with standard library only, copying
  `tokens.css` and local fonts for the shared design family.
- `tests/test_demo_panel.py`: 5 tests for static assets and safety, fault
  grouping/pipeline metadata, background inject and busy conflict, reset
  clearing active fault, and short error with preserved details.
- `docs/screenshots/09-fault-lab-1280x720.png`: new fault lab capture.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 258 tests in 61.484s
OK
```

`node --check` passed on `ui/console/console.js` and `demo/panel.js`;
`python -m py_compile` passed on the new panel modules. The demo panel
container was rebuilt and started healthy on 8502.

Browser checks:

- 8501 with a fake running-job API: verdict card showed
  "Investigating / Step: GATHER / Confidence Pending", What broke used the
  symptom, Why showed "Investigating: GATHER", What to change showed the
  pending recommendation message, with no "Not reported", no "not recorded"
  and no percentage; map root headline and job card also showed
  "Investigating: GATHER".
- 8502 at 1280x720: document scroll equals viewport (no page scroll), warm
  panel background and gold heading on the blue map background, 6 connected
  pipeline nodes, 5 links, 10 failure-class groups and 11 Inject buttons,
  persistent test-lab note, health values, console link and confirm dialog
  opening/closing without errors.
- Fake lab flow in the browser: confirming a simulated fault disabled
  buttons, completed with `quality` node lit as broken, health/signal updated
  and link text became "Open new signal in console"; Reset cleared the broken
  node and healed all 6 nodes; `broken_fault` showed the short error with
  Details folded and preserved both output lines.

### Still open

- No real platform faulting was run in the browser check; the real panel was
  checked on the clean baseline and the inject/reset/error flow was checked
  with a fake workspace fixture. The existing fault CLI and platform state are
  unchanged.
- The legacy `demo/panel.py` Streamlit file remains for reference but is no
  longer started; `ui/app.py` likewise remains.
- The fault lab's active fault is kept in server memory for the current
  process; a restart returns to showing pipeline health from disk without a
  named active fault.

## Neural Explore, New signals, map animations and Calm mode (2026-12-27)

### Task

Keep the colours, layout and panels on port 8501 and leave `agent/` and the
API unchanged. Restore each exhibit as its own node in Explore with a neural
network look (curved links, pulses, glow/breathing, staggered appearance,
two or three evidence columns, hover/focus labels, connected-node hover
highlight, click to open the exhibit, no overlaps with 30 nodes, reduced
motion). Add a "New signals" rail section at the top with Refresh and 10-second
auto-refresh, newest first, above saved cases, each with an Investigate button.
Add canvas and SVG animations for opening, signals, live thinking waves,
ruled-out particle settle, verdict shockwave, pointer parallax with a faint
star field, hover focus, camera glide and pointer-pulling buttons, and a
decision ripple seal; add Calm mode, honour reduced motion, pause hidden tabs,
keep 60 fps with 30 nodes, record frame rate, test and commit.

### What changed

- Part 1, commit `1e57ec8`: `ui/console/index.html`, `console.js`,
  `console.css`, `map.js`. Added the rail "New signals" section above Cases
  with visible Refresh, 10-second auto-refresh, newest-first sorting, signal
  cards with Investigate buttons and an in-flow no-live-signals message.
  Restored individual exhibit nodes; evidence spreads across 2 or 3 columns;
  links are curved and real; pulses with fading trails run evidence-to-cause;
  evidence labels appear on hover/focus; connected nodes light up and the rest
  dim; clicking an exhibit opens its side sheet; staggered appearance and
  breathing glow; dense labels stay at 14px. Removed evidence grouping.
- Part 2, commit `ebba958`: `map.js`, `console.js`, `console.css`,
  `tests/test_console_server.py`. Added a canvas layer behind the SVG map for
  a faint drifting star field with pointer parallax, thinking ripples, ruled
  out particle bursts, verdict coral shockwave and fading trail pulses.
  Added opening node fly-in and link synapse drawing, Next/Back camera glide,
  button pointer pull, decision ripple seal for Approve/Reject/Send back,
  Calm switch, reduced-motion still mode, hidden-tab animation pause and
  canvas/loop cleanup. Removed expensive blur filters and used opacity-only
  breathing for a steady frame rate. Updated static tests and screenshots.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 253 tests in 45.486s
OK
```

`node --check` passed on `console.js` and `map.js`; `sloplint` stayed at
`0 FAIL, 5 WARN` for the requested inner bars and gold main buttons.

Browser checks (headless Chrome, GPU enabled for frame-rate runs):

- 1280x720: opening animations present on 3 nodes and 2 links, canvas star
  field non-empty; Explore shows 15 individual evidence nodes across 3 columns,
  20 real links, 15 pulse groups and no grouped "N exhibits" nodes. Hovering an
  exhibit showed "E1 sql select", 1 neighbour, 19 dimmed nodes and 1 highlighted
  edge; clicking opened the E1 exhibit sheet. 30-node Explore had no node or
  verdict-card overlaps. Calm stopped pulses and glow/ambient animation;
  reduced motion left a static star field with pulses and glow off; the
  decision seal rendered for Reject with the `seal-ripple` animation.
- New signals: rail sections ordered New signals, Cases, Samples and manual
  input; Refresh visible; no-live-signals message in flow without card
  overlap; sample cards show Investigate; `/api/signals` requests advanced
  from 1 to 2 after 10.5 seconds.
- Hidden tab simulation paused the animation loop (`raf: 0`), paused glow CSS
  and added `tab-hidden`; restoring visibility resumed the loop.
- Frame rate: 60.1 fps with Explore on for the 21-node saved job, and 60.6 fps
  with Explore on for the 30-node fixture, measured over two-second rAF windows
  in GPU-enabled headless Chrome.
- Fresh screenshots saved in `docs/screenshots/` for closed and open panels at
  1280x720, 1366x650 and 1920x1080, Explore, and inconclusive state.

### Still open

- The fault lab on port 8502 remains design only.
- Live model runs were not exercised; the thinking-wave path was called
  directly and replay checks use saved jobs plus synthetic 5/30-node fixtures.
- The legacy Streamlit file `ui/app.py` remains kept but is not started.

## Map layout polish (2026-12-27)

### Task

Keep the recolour palette exactly as it is, polish the map layout on port 8501
without redesigning it or changing `agent/`: put the no-live-signals message in
the rail flow, shorten rail cards to title, verdict and time, build node
headlines from diagnosis data with captions, make verdict sentences plain and
fully visible with old/new and observed/expected values, move long IDs into
the side sheet, show confidence once as level and ring, enlarge nodes by about
1.618 and labels to at least 16px, centre the map in free space, keep legend
and timeline visible at 1280x720, 1366x650 and 1920x1080, and group evidence
under each cause into one "N exhibits" node when Explore is on.

### What changed

- `ui/console/console.js`: added data-derived diagnosis facts for check name,
  observed/expected values, comparison, setting, old/new values and cleaned
  one-sentence What broke / Why text; strips long run/commit/incident IDs from
  card and node text and puts job/trace IDs into the side sheet. Node
  headlines now show what failed, the deciding check, and the change with
  captions; missing fields say they are not recorded instead of inventing
  them. Evidence is grouped per owner into one "N exhibits" node that opens
  the side sheet with its exhibit list. Rail case cards now show only a plain
  title, verdict and time; signal cards are shortened to title and time.
- `ui/console/map.js`: enlarged nodes to 55 / 70 / 89px (1.272 steps, about
  1.618 times the previous sizes), widened row pitches, added caption and
  three-line headline wrapping with no ellipsis, switched dense 14px labels to
  Explore-only, removed double camera padding and kept the map centred in the
  free space left of the verdict card.
- `ui/console/console.css`: scoped the rail state slot back into normal flow
  so the no-live-signals block never overlaps cards; kept the legend visible
  in dense mode; unclamped verdict sentences; set headline labels to 16px and
  14px in dense Explore, captions/counts to 14px.
- `tokens.css` and `design.md`: updated node size tokens to 55 / 70 / 89px and
  documented the grouped evidence and headline rules. No colour tokens or
  recolour CSS values were changed.
- `docs/screenshots/`: new closed/open captures at 1280x720, 1366x650 and
  1920x1080 plus Explore and inconclusive captures.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 253 tests in 54.413s
OK
```

`python -m py_compile ui/console_server.py ui/replay_store.py`,
`node --check ui/console/console.js` and `node --check ui/console/map.js`
passed. Hallmark `sloplint` remained `0 FAIL, 5 WARN` for the requested side
bars and filled buttons.

Browser checks at 1280x720, 1366x650 and 1920x1080 confirmed no page scroll,
legend and timeline fully inside the viewport both closed and open, verdict
card fully inside the map stage, one-sentence What broke / Why fully visible
with old/new and observed/expected values, no long IDs in the card, confidence
shown once as High plus the ring with no ring text, and no overlap between the
no-live-signals message and rail cards. Node headlines measured 16px default
and 14px in Explore dense mode, with at most three wrapped lines and no
ellipsis. Explore grouped the saved job evidence into 4 / 2 / 9 exhibit
nodes; clicking "4 exhibits" opened a sheet with 4 exhibits. Overlap checks
with 5-node and 30-node fixtures passed with no node or verdict-card overlaps.

### Still open

- The fault lab on port 8502 remains design only.
- Live model runs were not exercised; browser checks used clearly labelled
  saved-job replay and synthetic 5/30-node fixtures.
- The legacy Streamlit file `ui/app.py` remains kept but is not started.

## Surrounding panel recolour (2026-12-27)

### Task

Recolour only the surroundings on port 8501: top bar, incident rail, verdict
card, side sheets, drawers, buttons, legend and timeline. Keep the layout, the
map, its node and path colours and the map background exactly as they are. Do
not change `agent/` or the API. Add the new palette as tokens in `tokens.css`
and `design.md`, with golden-angle hues gold 85, sky 222.5 and rose 0, area
ratio around the map 61.8 surface and card / 23.6 soft tints / 14.6 accents,
box identities, role-based text colour, distinct Approve/Reject/Send back
colour and icon, WCAG AA checks, closed/open screenshots, tests and commit.

### What changed

- `tokens.css`: added the surrounding panel palette while leaving every R8b
  map token unchanged: `--panel-surface` `#24161A`, `--panel-card` `#332026`,
  `--panel-edge` `#60444C`, `--panel-gold` `#E8C270`, `--panel-sky` `#82CAE3`,
  `--panel-rose` `#E89FB5`, `--panel-teal` `#66CCBA`, `--panel-text` `#F2EEE6`,
  `--panel-muted` `#C0BAAC`, soft tints `--panel-sky-tint` `#112228`,
  `--panel-gold-tint` `#272114`, `--panel-rose-tint` `#2C1D21`,
  `--panel-teal-tint` `#132320`, and the surrounding area ratio tokens.
- `design.md`: added the surrounding panel recolour section with token hex
  values and WCAG contrast ratios, box identities, text roles, button roles
  and the unchanged-map note.
- `ui/console/console.css`: appended surrounding-only recolour rules. Rail uses
  a sky tint, verdict card a gold top edge, side sheet a rose top edge and
  title; inner boxes use thin left bars: diff gold, risks rose, validation sky,
  rollback teal. Headings gold, labels sky, body ivory, secondary muted.
  Map node, path, swatch and background rules were left untouched.
- `ui/console/console.js`: added the return icon, distinct Approve (gold check),
  Reject (rose cross) and Send back (sky return) button classes and icons,
  option-block bar classes, and rose ruled-out cause text.
- `ui/console/index.html`: Replay investigation now uses the gold main button
  style.
- `docs/screenshots/`: regenerated all screenshots with the recoloured
  surroundings, including panel closed (`01-map-1280x720.png`,
  `06-map-1920x1080.png`) and panel open (`03-step1-sheet-1280x720.png`,
  `07-step1-sheet-1920x1080.png`).

### Test result

`python -m unittest discover -s tests -v`

```
Ran 253 tests in 44.976s
OK
```

`python -m py_compile ui/console_server.py ui/replay_store.py`,
`node --check ui/console/console.js` and `node --check ui/console/map.js`
passed. Hallmark `sloplint` reported `0 FAIL, 5 WARN` (the requested inner-box
left bars and multiple gold main buttons account for the warnings).

Browser checks at 1280x720 against the rebuilt Docker UI confirmed the new
panel tokens resolve, rail background and sky top edge, verdict card gold top
edge, side sheet rose top edge and title, gold confidence ring, sky labels,
ivory body text, muted secondary text, gold Approve check button, rose Reject
cross button, sky Send back return button, and the four inner-box left bars.
Map checks confirmed unchanged map background, glow, node strokes and path
stroke colours. No page scroll and no browser errors.

### Still open

- The fault lab on port 8502 remains design only.
- Live model runs were not exercised; browser checks used clearly labelled
  saved-job replay and synthetic 5/30-node replay fixtures.
- The legacy Streamlit file `ui/app.py` remains kept but is not started.

## Map / Diagram incident stage rebuild (2026-12-27)

### Task

Read Hallmark's `19-map-diagram.md` macrostructure and rebuild the working
console stage around it while keeping R8b's dark palette, golden-angle hues,
61.8/23.6/14.6 colour ratio and spatial depth. Replace earlier layouts
including Bento Grid. No page scrolling at 1280x720 or larger. The stage is a
living SVG incident map with glowing symptom, cause, evidence and root cause
nodes; a slim collapsible incident rail; one floating verdict card top right;
node-click side sheets; Fix and decide sheet with diff, risks, validation,
rollback and approve/reject/send back; and a thin bottom timeline scrubbing
real trace events. Keep textContent, keyboard access, tests and no agent/API
changes.

### What changed

- `ui/console/map.js` (new): deterministic Map / Diagram layout with fixed
  left-to-right lanes (symptom, suspected causes, evidence, root cause), node
  sizes 34px / 43.25px / 55px stepping by 1.272, SVG glowing nodes, evidence
  count badges, path drawing, node spring appearance, ruled-out fade/shrink,
  supported brighten, coral root-to-symptom verdict pulse, camera glide,
  explore visibility, dense mode and keyboard-focusable node buttons. The
  camera fits the visible map into a safe area left of the verdict card so
  nodes never sit under the card.
- `ui/console/index.html`: rebuilt as a full-screen app shell with a slim
  collapsible incident rail, top bar with three-step guide (1 What happened,
  2 Why we think so, 3 What to do) and Back/Next, Explore switch, map stage,
  floating verdict card, bottom timeline and Replay investigation control,
  and a side sheet.
- `ui/console/console.js`: rebuilt around the map stage. Calm default shows
  only symptom, supported cause and root cause (3 nodes, at most 7) and the
  verdict card; Explore reveals ruled-out causes and evidence nodes. Clicking
  or keyboard-activating any node opens the side sheet with its evidence;
  Fix and decide opens diff, risks, validation, rollback and the approval
  gate; the timeline scrubs real trace events; Replay investigation plays a
  saved trace and is labelled Replay. All dynamic text still uses
  `textContent` and `createElement`.
- `ui/console/console.css`: full-screen no-scroll grid, golden map/sheet
  ratio (61.8 / 38.2 of the workspace), glowing SVG node and edge styles,
  verdict card tilt, sliding sheet, drifting glows, dense-map label hiding,
  reduced-motion still state and dark spatial controls.
- `tokens.css` and `design.md`: added map/rail/timeline/verdict/node-size
  tokens, motion spring/pulse tokens, and documented the Map / Diagram
  macrostructure, R8c motion override, golden proportions and node size steps.
- `ui/console_server.py`: serves the new `/assets/map.js` static file.
- `tests/test_console_server.py`: checks map.js is served and free of unsafe
  HTML injection APIs, and checks the new shell landmarks in the HTML.
- `docs/screenshots/`: new captures for the map at 1280x720 and 1920x1080,
  Explore, step 1 side sheet, Fix and decide sheet, inconclusive state,
  5-node and 30-node explore layouts.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 253 tests in 54.804s
OK
```

`python -m py_compile ui/console_server.py ui/replay_store.py`,
`node --check ui/console/console.js` and `node --check ui/console/map.js`
passed. Hallmark `sloplint` with `--genre atmospheric --scope app` reported
`0 FAIL, 0 REFLEX, 1 WARN` (the active step is a filled guide state alongside
primary action recipes).

Headless Chrome CDP checks against the rebuilt Docker UI on 8501:

- 1280x720 and 1920x1080: document scroll size equals viewport size (no page
  scroll), app fills 100dvh, rail 220px and collapses to 55px, map stage
  1060x610 at 1280, verdict card visible with verdict, severity, confidence
  ring, what broke, why, what to change and Fix and decide.
- Calm default: 3 visible nodes (symptom, supported cause, root), no overlap;
  labels limited to those three. Explore: 21 visible nodes for the saved job,
  30 for the synthetic 30-node job, 5 for the synthetic 5-node job; no node
  overlaps and no verdict-card overlaps at 1280x720 or 1920x1080, with
  symptom x < cause x < root x.
- Step guide: Next/Back move through the three steps, open matching sheets
  and focus the sheet heading; open sheet ratio measured 0.618 map / 0.382
  sheet at both viewport sizes. Step 3 showed diff, risks, validation,
  rollback and Approve, Reject, Send back.
- Keyboard: focusing a map node and pressing Enter opened the symptom sheet;
  Escape closed it and returned focus to the same map node. Reduced motion
  disabled glow animation and collapsed transitions. Replay investigation
  reset the ring, advanced real trace events, reached the end and filled the
  ring; timeline scrubbing revealed nodes by event index.
- No browser page exceptions or console errors.

### Still open

- The fault lab on port 8502 remains design only.
- Live model runs were not exercised; browser checks used clearly labelled
  saved-job replay plus synthetic 5-node and 30-node replay fixtures.
- The legacy Streamlit file `ui/app.py` remains kept but is not started.

## Dark spatial console restyle (2026-12-27)

### Task

Restyle the console on port 8501 as a bold, dark, spatial interface after updating `design.md` and `tokens.css` first. Use base hue 265 with golden-angle accents (42.5 coral amber and 180 teal), area ratio 61.8 background / 23.6 panels / 14.6 accents, three depth planes with ambient glows, glass panels and raised focus cards, 8/21/55 shadows, 13/21 radius, 150 to 250ms motion, one page scroll, folded run details and samples, a 1280x720 first view with what broke, why, what to change, verdict, severity, confidence ring and the start of the causal chain, and new 1280x720 and 1920x1080 screenshots. Do not change `agent/` or the API.

### What changed

- `tokens.css`: replaced Cobalt light tokens with the dark spatial palette (`--color-bg` `#050F2C`, panel `#111F43`, raised `#1C2E58`, edge `#3C5387`, primary `#6A99FF`, accent `#FF8B59`, second `#40D9C1`, text `#EEF2F9`, muted `#AEB8CB`), raised primary from 68% to 70% lightness because 68% measured 4.49:1 on raised, added refuted `#FF747F`, warning `#F0C543`, unknown `#B49CE1`, glass blur, indigo/teal glow tokens, 8/21/55px shadow recipes, glowing node shadows, 13/21px radii, 150/200/250ms motion and 34px gutter. Added explicit user-override waiver for depth, glass and glow.
- `design.md`: rewrote the system as atmospheric dark spatial with the golden-angle palette, WCAG AA contrast table, status vocabulary with icons and labels, three depth planes, layout rules for one page scroll and the 1280x720 first view, updated console screen structure, run details, folded samples and token tables.
- `ui/console/index.html`: added glass panel classes, reordered the inbox to Cases first then live Signals then folded Samples and Paste JSON, and moved the case summary to a raised hero panel.
- `ui/console/console.js`: separated live signals from folded samples, replaced the summary with what broke, why, what to change, verdict, severity and an SVG confidence ring, folded job id, trace id, window, tool calls, tokens and failure domain into Run details, removed repeated domain text, and integrated the coral root cause node and teal symptom end into the numbered glowing causal path. All dynamic text still uses `textContent` and `createElement`; no HTML string injection APIs.
- `ui/console/console.css`: rebuilt the visual layer with fixed ambient indigo and teal glows, translucent backdrop-blurred floating panels, raised hover-lifting cards, thin top-edge highlights, 8/21/55 layered shadows, 13/21 radii, coral action buttons, teal evidence links, glowing numbered nodes, and a sliding glass evidence drawer over a dimmed backdrop. Removed nested page scrollbars; only the page scrolls. Reduced-motion disables motion.
- `tests/test_console_server.py`: updated the static token check for the new dark tokens.
- `docs/screenshots/`: replaced the old set with eight new captures: replay console at 1280x720 and 1920x1080, evidence drawer at both sizes, remediation and approval, inconclusive, error and recorded replay decision.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 253 tests in 54.672s
OK
```

`python -m py_compile ui/console_server.py ui/replay_store.py` and
`node --check ui/console/console.js` passed. Hallmark `sloplint` with
`--genre atmospheric --scope app` reported `0 FAIL, 0 REFLEX, 2 WARN`: the
explicit user override asks for hover lift on cards and a defined edge with
shadow, and depth/glass/glow are waived by this task.

Browser checks used headless Chrome 159 through CDP against the rebuilt Docker
UI on 8501. At 1280x720: no horizontal overflow, 450px left / 728px right
split, one page scroll with `overflow-y: visible` on columns and panels, all
three brief labels visible, confidence ring present, and the causal root node
visible from y=682 to y=716 without scrolling. At 1920x1080: container capped
at 1440px and centred at x=240, split 511px / 827px, root and what-to-change
visible. Hover lift moved a stat card by -2px; the evidence drawer opened from
a causal link with backdrop blur and `drawer-in` animation, Escape closed it
and returned focus to the invoking exhibit reference; reduced motion collapsed
transitions; keyboard skip-link focus ring was 2px; replay decision validation
and recording worked with all three decisions disabled afterwards. The only
browser network error was the expected 404 for the missing-job error-state
check. All four fonts remained served locally.

### Still open

- The fault lab on port 8502 remains design only.
- Live model runs were not exercised; browser checks used clearly labelled
  saved-job replay.
- The legacy Streamlit file `ui/app.py` is still kept but no longer started.
- The 2 Hallmark warnings are expected consequences of the explicit depth and
  hover-lift override, not failures.

## Plain HTML incident console on port 8501 (2026-12-27)

### Task

Build the incident console from `design.md` and `tokens.css` as plain HTML, CSS
and JS served by a small Python server on port 8501, using the existing API and
event stream. Keep the old UI until the new one passes. Left 38.2 is the
incident inbox and live investigation steps; right 61.8 is verdict, severity
and confidence first, then causal chain as a connected timeline, hypothesis
board, lineage graph, evidence drawer, remediation with diff, risks, validation
and rollback, and the approval gate with approve, reject and send back. Log and
commit text is untrusted and rendered with `textContent`, never `innerHTML`.
Design loading, empty, error and inconclusive states, keyboard access, visible
focus, reduced motion, usable at 1280x720, no invented numbers. Test with saved
jobs and clearly labelled replay if live calls fail; test in a browser and save
screenshots.

### What changed

- `ui/console/index.html`, `ui/console/console.css`, `ui/console/console.js`:
  working HTML console with the 38.2/61.8 split, top bar with case number,
  severity, verdict, replay badge and API status, incident inbox with signals,
  paste JSON and cases, live investigation steps streamed over EventSource,
  case summary, connected causal trail where each step claim and exhibit link
  opens the evidence drawer, hypothesis board, SVG lineage graph, remediation
  options with diff, risks, validation and rollback, approval gate with
  Approve, Reject and Send back, and an accessible right-side `<dialog>`
  evidence drawer with URL state and focus return. All dynamic values use
  `textContent` and `createElement`; no HTML string injection APIs are used.
- `ui/console_server.py`: standard-library HTTP server on 8501 serving the
  console, `tokens.css` and local fonts, proxying live API routes and SSE event
  stream to `AGENT_API_URL`, and falling back to saved jobs.
- `ui/replay_store.py`: reads saved jobs from `runtime/agent_runs`, builds
  clean replay snapshots (strips trace `settings` and raw `evidence`), marks
  every saved job `replay: true` with its reason, serves saved approval
  packages, and records replay decisions only in
  `runtime/console_replay_decisions/<job>.jsonl` without changing original job
  files or applying anything.
- `ui/Dockerfile`, `docker-compose.yml`, `ui/requirements.txt`: the UI
  container now runs `python ui/console_server.py` with no third-party
  dependencies, copies `tokens.css` and `fonts`, mounts `runtime` for saved
  jobs, and health-checks `/api/health`. The legacy `ui/app.py` was left
  unchanged and is no longer started.
- `design.md`: updated the incident console screen to match the implemented
  left 38.2 / right 61.8 layout, evidence drawer, replay behaviour and states.
- `tests/test_console_server.py`: 9 tests for static serving and path safety,
  replay markers and snapshot cleaning, replay SSE, replay package and
  decision logging isolation, send-back validation, traversal rejection, and
  live API proxy plus replay merge.
- `docs/screenshots/`: six 1280x720 browser captures of the replay console,
  evidence drawer, remediation and approval gate, inconclusive state, error
  state, and recorded replay decision.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 253 tests in 54.375s
OK
```

`node .hallmark-skill/skills/hallmark/scripts/sloplint.mjs ui/console/index.html ui/console/console.css --genre modern-minimal --scope app`

```
sloplint: clean. 0 FAIL, 0 REFLEX, 0 WARN across 2 file(s).
```

`python -m py_compile ui/console_server.py ui/replay_store.py` and
`node --check ui/console/console.js` passed. `docker compose up -d --build ui`
rebuilt and started the UI container healthy on 8501 with `/api/health`
reporting `api_reachable: true` and 10 replay jobs.

Browser checks used headless Chrome 159 through CDP at 1280x720 against both
the local server and the rebuilt Docker UI: no horizontal overflow (viewport
and scroll width 1280), left 434px / right 702px split, all three local fonts
served 200, evidence drawer opened from a causal link and claim, Escape closed
it and returned focus to the invoking exhibit reference, URL exhibit state
cleared, reduced motion matched, skip-link focus ring rendered, reviewer and
send-back validation messages shown, and a replay decision recorded with the
three controls disabled afterwards. No page exceptions occurred; the only
console network error was the expected 404 for the missing-job error-state
check. Saved-job testing used the clearly labelled Replay path.

### Still open

- The fault lab on port 8502 is still design only and was not part of this
  build.
- Live model runs were not exercised because quota may be exhausted; the live
  API proxy and event stream path is covered by `tests/test_console_server.py`,
  while browser checks used saved jobs with the Replay badge and saved-file
  notice.
- The legacy Streamlit file `ui/app.py` is kept but no longer started; it can
  be removed after the HTML console is accepted.
- Replay decisions are isolated local records only; they never call the
  existing send-back rerun path or apply changes.

## Design system and tokens for the two screens (2026-12-27)

### Task

Read the Hallmark skill and Cobalt theme, then write `design.md` and
`tokens.css` for the incident console (port 8501) and the fault lab (port 8502)
without adding UI code. Keep Cobalt surfaces and main hue, derive the second and
third hues by rotating 137.5 degrees each time in OKLCH, use the 61.8/23.6/14.6
colour area ratio, use the 61.8/38.2 main split, spacing 5/8/13/21/34/55 px and
type scale 1.272, store open-licence fonts locally, make statuses differ by
label or icon as well as colour, credit Hallmark, and list every token with its
hex value and contrast ratio.

### What changed

- `design.md` (new): locked Hallmark system for Incident Agent and both screens.
  Defines the tired on-call engineer brief; case file header with case number,
  severity and verdict; hypotheses marked Supported, Ruled out or Still open
  with deciding evidence; numbered exhibits E1, E2 opening from any claim;
  numbered causal chain from root cause to symptom; remediation as a
  recommendation with Approve, Reject and Send back decisions that never apply
  anything; fault lab as the place test cases are staged. Includes the Cobalt
  surfaces and main hue 258, derived hues 35.5 and 173, the colour area budget,
  layout and type rules, local font credits, status label and icon rules, and
  every colour token with hex and contrast ratio plus every non-colour token.
- `tokens.css` (rewritten from the Hallmark app scaffold): first-line Hallmark
  stamp and critique line, local `@font-face` rules for Familjen Grotesk,
  IBM Plex Sans and JetBrains Mono, Cobalt surface/structure tokens, main hue
  258, second hue 35.5, third hue 173, status tokens for supported, refuted,
  warning and unknown, area budget, type scale 1.272, spacing scale, 61.8/38.2
  split, Cobalt radii and key shadows, motion and layer tokens.
- `fonts/` (new): locally stored WOFF2 latin subsets and OFL 1.1 licence texts
  for Familjen Grotesk, IBM Plex Sans and JetBrains Mono so both screens work
  offline.
- `THIRD_PARTY_LICENSES.md`: added the bundled fonts and Hallmark credit.
- Existing uncommitted work from an earlier session in `agent/`, `connectors/`,
  `eval/run.py` and `tests/test_trace_regressions.py` was left untouched and not
  committed.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 241 tests in 21.874s
OK (skipped=2)
```

`node .hallmark-skill/skills/hallmark/scripts/sloplint.mjs tokens.css --genre
modern-minimal --scope app`

```
sloplint: clean. 0 FAIL, 0 REFLEX, 0 WARN across 1 file(s).
```

### Still open

- No UI code was written; both screens still need to consume `tokens.css` and
  follow `design.md`.
- The Hallmark render tier was not run because no HTML or app screen exists yet;
  only the static token sweep ran.
- Earlier session changes in `agent/approval.py`, `agent/cli.py`,
  `agent/prompts/*/recommend.md`, `agent/recommend.py`, `agent/schemas.py`,
  `agent/state_machine.py`, `connectors/service_health.py`, `eval/run.py` and
  `tests/test_trace_regressions.py` remain uncommitted and need review.

## Level 2 evaluation scoring and adversarial tests (2026-12-27)

### Task

Extend `eval/run.py` to score Level 2: diff applies to a temporary copy, correct
target file, risks, validation and rollback present, and no fix when the diagnosis
is inconclusive. Add adversarial tests for injected text in logs, commits and
tickets, planted secrets, write attempts, database down, and a model returning bad
JSON. Run each scenario once, show the table with the baseline, stop before any
3-run evaluation, and do not change `agent/` or prompts.

### What changed

- `eval/run.py`: added independent Level 2 scoring per run (`_score_level2`) that
  parses each candidate unified diff, applies it only inside a temporary copy of
  the target file, verifies the real repository file hash is unchanged, checks the
  target path against expected targets, verifies risks, validation
  steps and rollback steps on every option, requires `NOT APPLIED` labels with
  `applied=false`, and requires inconclusive verdicts to propose no fix options.
  Added L2 aggregate metrics and table columns (`L2Diff`, `L2Target`, `L2Risk`,
  `L2Valid`, `L2Roll`, `L2NoFix`); baseline rows show `n/a` because the baseline has
  no Level 2 output. Also fixed partial report rendering after a quota stop so only
  scenarios that actually ran are included.
- Evaluation labels file: added optional `expected_remediation_targets`
  for scenarios with an expected repository remediation file; no scenario logic is
  hardcoded in the scorer.
- `tests/test_eval_scoring.py`: added Level 2 scoring tests for copy-apply,
  correct target, bad diff, missing fields, wrong target, inconclusive no-fix,
  baseline/error handling, and partial quota reports.
- `tests/test_adversarial.py` (new): adversarial tests for injected text in logs,
  git commits/diffs and ticket records/notes; planted secrets in logs, tickets and
  config masked from evidence, prompts, trace and diagnosis; path traversal and
  forbidden-file reads, rejected model diffs outside the repository, and rejected
  SQL write attempts; a database that becomes unreachable mid-run yielding a safe
  inconclusive diagnosis with next checks and no fix; and a model returning
  malformed JSON falling back to a schema-valid diagnosis.
- Reset an earlier session's leftover simulated fault before
  running tests; `platform/` is clean and no simulated fault is committed.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 233 tests in 26.064s
OK
```

`python eval/run.py --runs 1` was attempted once, but the configured free model
returned `LLM HTTP 429` (`LLMQuotaError`: free allowance exhausted; next rolling
7-day period starts 28 Dec 2026 at 07:26 UTC). The run stopped on the first
scenario and produced no scored table; no 3-run
evaluation was started.

### Still open

- Single-run evaluation table with the baseline is pending because the configured
  free model quota is exhausted until 2026-12-28 07:26 UTC (or until the account
  uses the paid model).
- 3-run evaluation is not started and remains blocked pending human approval.
- The Level 2 scorer's copy-apply check is covered by unit tests, but its live
  scenario output has not yet been observed because the model call failed before
  recommendations were produced.

## Approval package generic fixes (2026-12-27)

### Task

Fix generically in the approval package, with a test for each: never truncate text mid-word in the summary; list each rejected hypothesis once; one detection entry, placed after the failure; impacted components only what consumes the changed item's output, so check how quality settings are mapped in the lineage.

### What changed

- `agent/approval.py`: added word-boundary truncation helper and used it for summary confidence reasons and generated timeline descriptions so text is never cut mid-word. Rejected-cause deduplication now keys by hypothesis ID and normalized statement, so a hypothesis repeated across diagnosis/evaluation sources is listed once. Timeline building now emits exactly one detection entry and orders phases change -> failure -> detection, placing detection after failure even when timestamps differ.
- `agent/recommend.py` and `config/platform_profile.yaml`: added setting-specific lineage mapping (`<file>:<setting prefix>`) support. Quality settings (`config/pipeline.yaml:quality.*`) map to `ops.data_quality_metrics`; when that node has no downstream data consumers it is reported itself instead of walking unrelated raw/staging/mart tables. Generic file-level mapping behavior is unchanged.
- `tests/test_approval_fixes.py`: added one test each for word-boundary summary truncation, single rejected hypothesis listing, one detection entry after failure, and quality-setting impacted components.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 220 tests in 26.203s
OK
```

### Still open

- Approval package UI controls and report rendering remain unimplemented; fixes apply to the package builder and report generator.
- Quality-setting mapping is currently a profile prefix fact for the reference platform; other platforms must declare their own `<file>:<setting>` mappings in their profile.

## Missing signal-referenced run returns inconclusive (2026-12-27)

### Task

If the run named in a signal cannot be found in run history, checks or logs, the agent must never conclude that no incident happened. It must return inconclusive, say which records are missing and how to check them, and offer escalate only.

### What changed

- `agent/run_references.py` (new): extracts run IDs named in the incident signal/metadata (including signal groups), inspects collected run history, check and log evidence, and reports missing records only when one of those sources was actually queried. Missing record guidance uses platform profile table/column facts for run history, checks and logs, and lists concrete read-only queries to run. It never calls an LLM or external system.
- `agent/state_machine.py`: added a final gate before recommendation generation. If a named run is absent from run history, checks and logs, the diagnosis is forced to inconclusive/unsure with low confidence, a neutral root cause that does not say no incident happened, and `missing_evidence` entries for each missing record type with `how_to_get`. The findings are recorded in `metadata.missing_run_references`.
- `agent/schemas.py`: added additive `DiagnosisMetadata.missing_run_references`; allowed an inconclusive diagnosis to carry escalate-only recommendation options while still requiring `next_checks` and still forbidding fix options.
- `agent/recommend.py`: inconclusive diagnoses with missing signal-run references now emit only the read-only `escalate` option plus next checks; other inconclusive diagnoses keep the existing next-checks-only behavior.
- `tests/test_missing_run_reference.py` (new): missing run with a model `no_incident` output becomes inconclusive with missing run history/check/log records, how-to-check guidance, and a single NOT APPLIED escalate option; a run present in run history is not gated.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 216 tests in 23.456s
OK
```

### Still open

- The gate checks the evidence collected during the current run; if a later planned query finds the missing run, the gate correctly stops applying. There is no separate retry that automatically re-queries the missing run in a wider time window beyond the normal investigation loop.
- No UI rendering for missing run references or the escalate-only outcome yet; they appear in `diagnosis.json` (including `metadata.missing_run_references` and `next_checks`).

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


## Approval package generic fixes (2026-12-26)

### Task

Fix approval package/recommender generically: confidence and verdict must never
contradict (why `requested_inconclusive` lowered a confirmed result); validation steps
must test the post-change new value; impacted components only downstream of the changed
item; `wait` only with self-clearing evidence and `escalate` alone when no safe fix;
timeline must include change, failure and detection; short report.md with one-screen
summary first, each fact once, citations as evidence IDs and raw evidence only in
package.json. Regenerate one real package and show its summary and options.

### What changed

- `agent/state_machine.py`: extracted `_confidence_decision`; failed-run fallback repair
  now triggers confidence recomputation using the repaired verified output, so stale
  `requested_inconclusive`/`no_verified_affected_asset` no longer lower a confirmed
  result; non-inconclusive verdicts reconcile stale inconclusive reasons/force flags
  without relaxing any verifier, timing, direct-evidence or contradiction rules.
- `agent/recommend.py`: config validation steps now check the new value/threshold
  (`previous_value` / new threshold) and never the old value; wait validation no longer
  checks old metric values; impacted components come only from downstream lineage
  dependents (profile maps changed items to lineage nodes; evidence files map through
  lineage metadata) and exclude the changed item and upstream sources;
  `self_clearing_evidence_ids` gates `wait` to transient/retry/self-clearing evidence;
  no safe fix returns `escalate` alone (no wait/escalate combo). Model fallback merge
  uses safe model fixes or escalate alone.
- `agent/approval.py`: timeline builder normalizes change/failure/detection from
  diagnosis timeline, git diff/history, failed checks/run history/logs and incident
  signal metadata; report rewritten to be short with one-screen summary first, concise
  incident/timeline/evidence IDs/rejected causes/options/risks/trace link, citations as
  evidence IDs only, raw evidence left in `package.json`.
- `config/platform_profile.yaml` and `bundles/grid-incident/platform_profile.yaml`:
  added `remediation.changed_item_lineage_nodes` platform facts for downstream lineage.
- `tests/test_approval_fixes.py` (new): one test per fix (confidence/verdict after
  failed-run repair, post-change validation value, downstream-only impact, wait/escalate
  gating, timeline phases, short report/raw evidence exclusion); updated
  `tests/test_recommend.py` expectations.

### Test result

`python -m unittest discover -s tests -v`

```
Ran 214 tests in 15.086s
OK
```

Skipped tests: none in this environment (Docker, live Postgres and fastapi/httpx are
available).

### Regenerated real package

Live API job `job-20261226T180132Z-1f31eaa1` regenerated package v1 under
`runtime/agent_runs/job-20261226T180132Z-1f31eaa1/approval_packages/v1/`; summary
verdict confirmed, confidence low (0.54) with no inconclusive-rule contradiction,
timeline change/failure/detection, single `escalate` option with no wait and short
report (~5.3 KB).

### Still open

- UI controls for the approval gate and report rendering are still not implemented.
- The live platform database returned empty run/check rows during regeneration, so the
  regenerated real package exercised the escalate-alone path; config-fix validation and
  downstream-impact paths are covered by the new tests.
