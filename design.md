# Design: Incident Agent

The locked system for the two Incident Agent screens: the incident console on port 8501 and the fault lab on port 8502. Every later Hallmark run reads this file first and both screens share it. `tokens.css` at the project root is the source of truth for values. The incident console is implemented as plain HTML, CSS and JS in `ui/console/`, served by the small Python server in `ui/console_server.py`; the fault lab remains specified here and is not built yet.

Hallmark v2.0.0 (MIT), the skill and gate system by Hallmark contributors, supplied the floor, the gates and the Cobalt theme as starting material. Cobalt is kept for its cool paper surfaces, blue-grey ink, hairline rules, cut-corner panels, keycaps and grotesk voice.

## User and job

The user is a tired on-call engineer who must see what broke, why and what to decide in seconds. Both screens are built for that person at the end of a long shift: one glance at the top bar gives the case number, severity and verdict; the main column gives the cause and the trail; the side column gives the exhibits and the decision. Nothing on either screen is ornamental or waits for a hover to become readable.

The incident console turns each incident into a case file. The fault lab is where test cases are staged. Both screens use the same case language, numbering, status words, status icons and split, so moving from 8501 to 8502 does not ask the engineer to learn a second interface.

## System

- Genre: modern-minimal
- Shape of the first page: app screen
- Theme: Cobalt (by request) with two derived accent hues
- Axes: light 98.5/250 / grotesk-sans / cool 258 with derived 35.5 and 173
- Posture: full-palette, pinned to the user colour area ratio 61.8 surface, 23.6 structure, 14.6 accent
- Signature: numbered exhibits (E1, E2) that open from any claim, set against the numbered trail from root cause to symptom

The Hallmark stamp is the first line of `tokens.css`. The critique line follows it.

## Palette

Cobalt's surfaces and main hue are kept unchanged. The second and third hues are derived in OKLCH by rotating the main hue 137.5 degrees each time:

- Main hue: 258
- Second hue: `(258 + 137.5) mod 360 = 35.5`, a copper accent
- Third hue: `(35.5 + 137.5) mod 360 = 173`, a deep green accent

Colour area is budgeted across any viewport at 61.8% surface, 23.6% structure and 14.6% accent. The surface area is the paper family and graphite panels. The structure area is ink, type, rules, table chrome and key edges. The accent area is the three hue roles, status marks, primary controls, links and selected rows. Contrast overrides this budget: text never fails WCAG AA to meet the ratio.

Body text is at least 4.5:1 on its computed background, aiming for 7:1 where the token allows. Large text, icons, focus rings and field edges are at least 3:1. `--color-muted` is the field edge and quiet text; hairline rules are never used as the only boundary of an input.

### Status vocabulary

Colour is never the only signal. Every status carries its plain label and one inline geometric SVG icon from a single set (16px, 1.5px stroke, `aria-hidden="true"` when the label is present). No emoji, no decorative dots, no magnifying glasses, fingerprints, police tape or cartoon art.

| State | Token | Plain label | Icon | Also shown by |
| --- | --- | --- | --- | --- |
| Supported | `--color-status-supported` | Supported | check mark | token and neutral status wash |
| Refuted | `--color-status-refuted` | Ruled out | cross | token and neutral status wash |
| Warning | `--color-status-warning` | Warning | warning triangle | token and neutral status wash |
| Unknown | `--color-status-unknown` | Still open | question mark | token and neutral status wash |

Hypotheses use exactly three plain labels: Supported, Ruled out and Still open. Warning marks missing evidence or a staging risk. The unknown token is the Still open state on hypotheses and the unconfirmed state elsewhere. Each status keeps its label and icon in every context, including compact table rows and the fault lab.

## Layout and numbering

- Main split: 61.8% main column, 38.2% side column, separated by `--layout-gap` (34px). Both screens use this split; the side column holds the exhibit reader and decision on 8501 and the staging panel on 8502.
- Spacing scale: 5, 8, 13, 21, 34 and 55px only (`--space-1` to `--space-6`).
- Type scale: 1.272, base 16px, so 12.58, 16, 20.35, 25.89, 32.93, 41.89, 53.28 and 67.77px.
- Container: capped at 1440px, centred, gutters from `--space-6`; the split and measure do not grow at 1920.
- Numbering: the case number is the first identifier in the header; causal chain steps are numbered from 1; exhibits are numbered E1, E2 in order of first citation and keep the same number everywhere. The same exhibit reference opens the same item from any claim.
- Controls: 34px high with a 44px hit target, one primary cobalt key per screen region, secondary controls outlined or typographic. Every control has all eight states: default, hover, focus, active, disabled, loading, error and success.
- Status is a label plus icon, never a filled chip alone. Panels use Cobalt's cut corners (`--cut-l` with a plain radius fallback), one hairline, and never a card inside a card.
- Every data region has loading (skeleton in its shape), empty (what belongs here and the one action), error (what broke and what to do) and full states.

### Case file language

- Case number, severity and verdict sit together in the top bar of both screens. Severity uses plain words: Critical, High, Medium, Low, Info. Verdict uses Confirmed, Probable, No incident or Inconclusive.
- Each incident is a case file, not a dashboard. The header reads as an identifier line, then the rest of the screen answers what broke, why and what to decide.
- Hypotheses are stated as one plain sentence each, then marked Supported, Ruled out or Still open, with the deciding exhibit references directly underneath. Ruled out hypotheses are struck through in the statement and keep their evidence visible.
- Evidence items are numbered exhibits, E1, E2 and so on. An exhibit reference is a link in the body face, underlined on rest, and can open the exhibit from any claim, hypothesis, causal step, timeline row or recommendation. Activating it opens the side reader at that exhibit, moves focus to the exhibit heading and returns focus to the invoking reference when closed.
- The causal chain is the trail from root cause to symptom: an ordered list from 1 to the last step, each step a short claim, its component and its exhibit references. It is not a decorative diagram.
- Remediation is the recommendation: the proposed read-only change, marked NOT APPLIED, with why it addresses the cause, risks, validation and rollback. The engineer decides with Approve, Reject or Send back. Approve and Reject record the decision only and never execute or apply anything. Send back requires a comment and starts a new version. The three decisions are always visible, never hidden behind a menu.
- Wording is short and plain: the event, the component, the value, the decision. No hype adjectives, no cryptic labels, no invented numbers.

## Screens

### Incident console, port 8501

One top bar holds the product name Incident Agent, the case number, the severity, the verdict, a Replay badge when the case comes from saved files, and live API status. Below it the 61.8 / 38.2 split runs the full height.

- Left 38.2% column: the incident inbox at the top (signals, paste signal JSON, live and replay cases list) and the live investigation steps below, each pane scrolling independently so both stay in view at 1280x720. Steps stream from the existing event stream and show step, state, status label with icon, time, tool and exhibit links.
- Right 61.8% column: verdict, severity and confidence first; then the causal chain as a connected timeline where each step and its exhibit links open the evidence drawer; then the hypothesis board with Supported, Still open and Ruled out groups and the evidence that decided each one; then the lineage graph; then remediation with diff, risks, validation and rollback; then the approval gate with Approve, Reject and Send back. Machine values such as timestamps, counts and thresholds use JetBrains Mono.
- Evidence items are numbered exhibits E1, E2 in order of first citation and keep the same number everywhere. Any exhibit reference opens the right-side evidence drawer, which shows exhibit id, source, time, hash, flags, arguments and masked content. The selected exhibit lives in the URL; Escape closes the drawer and returns focus to the invoking reference.
- The causal trail is the one memorable element: numbered markers on a vertical rule connect root cause to symptom, and clicking a step claim or its exhibit reference opens the evidence behind that link.
- Loading, empty, error and inconclusive states cover the case header, causal chain, hypotheses, lineage, remediation, exhibit drawer and decision region. An inconclusive diagnosis shows missing evidence and next checks instead of a fix. Empty and error states name what is wrong and offer one retry or next action.
- The primary action is the current decision that advances the case (Approve only when a recommendation is present); secondary controls are Reject and Send back. Approve never changes its wording to imply the change was applied. The persistent label on the recommendation stays NOT APPLIED. Replay cases label their decisions as local replay records that apply and rerun nothing.

### Fault lab, port 8502

The fault lab is where test cases are staged. It shares the same top bar, palette, type, spacing and 61.8 / 38.2 split as the incident console.

- Main 61.8% column: the test case table, numbered in the case-number pattern, with each test case's plain name, its staged state (using the same Supported, Warning, Still open vocabulary where it applies) and its last staged change time in JetBrains Mono. Selecting a row opens that case in the side column. Rows are separated by hairlines, not cards.
- Side 38.2% column: the selected test case summary, what staging will change on the simulated platform, the plain warning that the lab is separate from Incident Agent, and the single primary action Stage case. The button label changes only with real state (Stage case, Staging, Staged); it never claims an outcome that did not happen.
- Above the table, a short status line states whether the lab is ready, and an error state names what is unavailable without a stack trace. Empty state says no test cases are staged yet and offers the one action that stages the first one.
- The lab never shows agent controls, never implies the agent can call staging, and never uses the incident console's decision controls. Its job is staging test cases, nothing else.

## Typography and local fonts

Three locally stored open-licence faces keep the demo working offline. No external font request is made.

- Display and case heads: Familjen Grotesk 500 and 600, `--font-display`, sentence case, tracking `-0.028em`, line height 1.06 on large heads and 1.15 on section heads. Tabular figures on case and exhibit counts.
- Body, labels, table heads, status labels and controls: IBM Plex Sans 400 and 500, `--font-body`. Labels are the body face at `--text-label` (12.58px), sentence case, untracked. No uppercase or tracked caps labels.
- Code, machine values, timestamps, thresholds and measurements: JetBrains Mono 400 and 500, `--font-outlier`. It is never a label, head or chip.

Files and licences:

- `fonts/familjen-grotesk-latin.woff2`, OFL 1.1, `fonts/OFL-FamiljenGrotesk.txt`
- `fonts/ibm-plex-sans-latin.woff2`, OFL 1.1, `fonts/OFL-IBMPlexSans.txt`
- `fonts/jetbrains-mono-latin.woff2`, OFL 1.1, `fonts/OFL-JetBrainsMono.txt`

All three `@font-face` rules set `font-display: swap` and `font-synthesis: none` applies in the page layer. The local files are loaded from `./fonts` relative to `tokens.css`.

## Tokens

`tokens.css` is the source of truth. Every colour token is listed below with its hex value and contrast ratio against its intended pair. Contrast ratios use WCAG 2.x relative luminance; the ratio shown is the binding check.

### Colour tokens

| Token | OKLCH | Hex | Contrast ratio |
| --- | --- | --- | --- |
| `--color-paper` | `oklch(98.6% 0.005 250)` | `#F8FBFE` | 17.12:1 with `--color-ink` |
| `--color-paper-2` | `oklch(96.2% 0.008 252)` | `#EFF3F8` | 15.95:1 with `--color-ink` |
| `--color-paper-3` | `oklch(93% 0.011 252)` | `#E3E8EF` | 14.44:1 with `--color-ink` |
| `--color-key-face` | `oklch(99.4% 0.003 250)` | `#FCFDFF` | 17.47:1 with `--color-ink` |
| `--color-accent-wash` | `oklch(95% 0.028 256)` | `#E3F0FF` | 15.39:1 with `--color-ink` |
| `--color-graphite` | `oklch(21% 0.024 262)` | `#121823` | 14.44:1 with `--color-graphite-ink` |
| `--color-graphite-2` | `oklch(26.5% 0.026 262)` | `#1E2532` | 12.48:1 with `--color-graphite-ink` |
| `--color-ink` | `oklch(21% 0.028 262)` | `#111825` | 17.12:1 on `--color-paper`; 14.44:1 on `--color-paper-3` |
| `--color-ink-2` | `oklch(36% 0.022 260)` | `#363E49` | 10.41:1 on `--color-paper`; 8.78:1 on `--color-paper-3` |
| `--color-muted` | `oklch(50% 0.018 258)` | `#5D646E` | 5.76:1 on `--color-paper`; 4.85:1 on `--color-paper-3` |
| `--color-rule` | `oklch(90% 0.009 252)` | `#DADEE4` | 1.30:1 on `--color-paper` (hairline, not text) |
| `--color-rule-2` | `oklch(83% 0.012 252)` | `#C2C8CF` | 1.62:1 on `--color-paper` (hairline, not text) |
| `--color-graphite-ink` | `oklch(93% 0.010 250)` | `#E3E8EE` | 14.44:1 on `--color-graphite`; 12.48:1 on `--color-graphite-2` |
| `--color-graphite-muted` | `oklch(69% 0.022 256)` | `#939CA9` | 6.41:1 on `--color-graphite`; 5.54:1 on `--color-graphite-2` |
| `--color-key-edge` | `oklch(80% 0.016 254)` | `#B7BEC8` | 1.84:1 on `--color-key-face` (key edge, not text) |
| `--color-accent` | `oklch(52% 0.19 258)` | `#0462D3` | 5.48:1 on `--color-paper`; 4.62:1 on `--color-paper-3`; 5.48:1 with `--color-accent-ink` |
| `--color-accent-ink` | `oklch(98.6% 0.005 250)` | `#F8FBFE` | 5.48:1 on `--color-accent`; 8.25:1 on `--color-accent-deep`; 9.53:1 on `--color-accent-edge` |
| `--color-focus` | `oklch(52% 0.19 258)` | `#0462D3` | 5.48:1 on `--color-paper`; 5.10:1 on `--color-paper-2`; 3.13:1 on `--color-graphite` |
| `--color-accent-deep` | `oklch(43% 0.2 262)` | `#0040BB` | 8.25:1 on `--color-paper`; 8.25:1 with `--color-accent-ink` |
| `--color-accent-edge` | `oklch(39% 0.16 260)` | `#003D98` | 9.53:1 on `--color-paper`; 9.53:1 with `--color-accent-ink` |
| `--color-accent-2` | `oklch(52% 0.16 35.5)` | `#B23B1B` | 5.72:1 on `--color-paper`; 4.83:1 on `--color-paper-3`; 5.72:1 with `--color-accent-2-ink` |
| `--color-accent-2-ink` | `oklch(98.6% 0.005 250)` | `#F8FBFE` | 5.72:1 on `--color-accent-2` |
| `--color-accent-2-wash` | `oklch(95% 0.028 35.5)` | `#FFE8E2` | 15.15:1 with `--color-ink` |
| `--color-accent-3` | `oklch(48% 0.12 173)` | `#007257` | 5.70:1 on `--color-paper`; 4.81:1 on `--color-paper-3`; 5.70:1 with `--color-accent-3-ink` |
| `--color-accent-3-ink` | `oklch(98.6% 0.005 250)` | `#F8FBFE` | 5.70:1 on `--color-accent-3` |
| `--color-accent-3-wash` | `oklch(95% 0.03 173)` | `#DBF5EC` | 15.48:1 with `--color-ink` |
| `--color-status-supported` | `oklch(48% 0.12 173)` | `#007257` | 5.70:1 on `--color-paper`; 5.16:1 on `--color-status-supported-bg` |
| `--color-status-supported-bg` | `oklch(95% 0.03 173)` | `#DBF5EC` | 5.16:1 with `--color-status-supported`; 15.48:1 with `--color-ink` |
| `--color-status-refuted` | `oklch(42% 0.17 35.5)` | `#930B00` | 8.84:1 on `--color-paper`; 7.88:1 on `--color-status-refuted-bg` |
| `--color-status-refuted-bg` | `oklch(95% 0.02 35.5)` | `#FCEAE5` | 7.88:1 with `--color-status-refuted`; 15.27:1 with `--color-ink` |
| `--color-status-warning` | `oklch(50% 0.14 35.5)` | `#A33E24` | 6.18:1 on `--color-paper`; 5.47:1 on `--color-status-warning-bg` |
| `--color-status-warning-bg` | `oklch(95% 0.03 35.5)` | `#FFE8E1` | 5.47:1 with `--color-status-warning`; 15.14:1 with `--color-ink` |
| `--color-status-unknown` | `oklch(50% 0.018 258)` | `#5D646E` | 5.76:1 on `--color-paper`; 5.18:1 on `--color-status-unknown-bg` |
| `--color-status-unknown-bg` | `oklch(95% 0.008 252)` | `#EBEFF4` | 5.18:1 with `--color-status-unknown`; 15.40:1 with `--color-ink` |
| `--color-success` | alias of `--color-status-supported` | `#007257` | 5.70:1 on `--color-paper` |
| `--color-error` | alias of `--color-status-refuted` | `#930B00` | 8.84:1 on `--color-paper` |

### Non-colour tokens

| Group | Tokens | Values |
| --- | --- | --- |
| Area budget | `--area-surface`, `--area-structure`, `--area-accent` | 61.8%, 23.6%, 14.6% |
| Fonts | `--font-display`, `--font-body`, `--font-outlier` | Familjen Grotesk, IBM Plex Sans, JetBrains Mono with local fallbacks |
| Type scale | `--text-label`, `--text-body`, `--text-lead`, `--text-title`, `--text-heading`, `--text-case`, `--text-display`, `--text-display-lg` | 12.58px, 16px, 20.35px, 25.89px, 32.93px, 41.89px, 53.28px, 67.77px (ratio 1.272) |
| Leading and tracking | `--leading-label`, `--leading-body`, `--leading-heading`, `--leading-tight`, `--tracking-display`, `--tracking-body`, `--tracking-label` | 1.35, 1.55, 1.15, 1.06, -0.028em, 0, 0 |
| Weights | `--weight-regular`, `--weight-medium`, `--weight-semibold` | 400, 500, 600 |
| Spacing | `--space-1`, `--space-2`, `--space-3`, `--space-4`, `--space-5`, `--space-6` | 5px, 8px, 13px, 21px, 34px, 55px |
| Layout | `--container-max`, `--gutter`, `--layout-main`, `--layout-side`, `--layout-gap`, `--layout-split`, `--control-height`, `--row-height`, `--hit-target` | 1440px, 55px, 61.8fr, 38.2fr, 34px, `minmax(0, 61.8fr) minmax(0, 38.2fr)`, 34px, 55px, 44px |
| Surfaces | `--radius-card`, `--radius-input`, `--radius-pill`, `--cut`, `--cut-l`, `--rule-hair`, `--focus-ring` | 8px, 6px, 999px, 8px, 16px, 1px, 2px |
| Shadows | `--shadow-card`, `--shadow-key`, `--shadow-key-accent`, `--shadow-key-press` | Soft hairline card shadow; 3px keycap bottom edge with inset highlight; cobalt keycap edge; pressed inset shadow |
| Motion | `--ease-out`, `--ease-in`, `--ease-in-out`, `--dur-micro`, `--dur-short`, `--dur-long` | cubic-bezier(0.16, 1, 0.3, 1), cubic-bezier(0.7, 0, 0.84, 0), cubic-bezier(0.65, 0, 0.35, 1), 120ms, 220ms, 420ms |
| Layers | `--z-base`, `--z-raised`, `--z-dropdown`, `--z-sticky`, `--z-sticky-nav`, `--z-modal`, `--z-toast`, `--z-tooltip` | 1, 10, 100, 200, 300, 400, 500, 600 |

## Controls and motion

- Primary controls are solid cobalt keycaps with a real bottom edge, radius `--radius-input`, height 34px and a 44px hit target. Secondary controls are outlined or typographic and never louder than the primary.
- Focus rings use `outline: 2px solid var(--color-focus); outline-offset: 2px`, appear instantly and are inset on inputs. `:focus-visible` is required on every interactive element.
- Panels and fields use Cobalt's cut on two opposite corners with the plain radius fallback; depth comes from the paper steps and one hairline, not from a card inside a card.
- Motion is state only: `--dur-micro` and `--dur-short`, `transform` and `opacity` only, never `transition: all`, never animating width, height, top or left. Under `prefers-reduced-motion: reduce` everything ends at once. No reveal on load.
- Tables use sentence-case heads that never wrap, horizontal rules only and no outer card. On a phone, the row name and its action stay in view.
- Loading skeletons match the shape of the region. Errors say what broke, why and what to do. Empty states name what is empty, why it matters and the one action.

## Exports

`tokens.css` in this project root, with local font files in `fonts/`. No other export is generated yet.

## Credits

- Hallmark v2.0.0 (MIT), skill and gate system by Hallmark contributors. Hallmark supplied the floor, gates, Cobalt theme and this design file format.
- Cobalt is a theme in the Hallmark catalogue; its surfaces and main hue are kept and the second and third hues are derived here as described above.
- Familjen Grotesk, IBM Plex Sans and JetBrains Mono are locally stored under the SIL Open Font License 1.1, with licence texts in `fonts/`.
