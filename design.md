# Design: Incident Agent

The locked system for the Incident Agent screens: the incident console on port 8501 and the fault lab on port 8502. `tokens.css` at the project root is the source of truth for values. The incident console is implemented as plain HTML, CSS and JS in `ui/console/`, served by `ui/console_server.py`; the fault lab remains specified here and is not built yet.

This revision applies an explicit user override: a bold, dark, spatial interface replaces the earlier Cobalt light surfaces, and depth, glass and glow are allowed. Where these rules conflict with the earlier Cobalt palette or Hallmark's no-depth, no-glass or no-glow guidance, this file and the user's override win. Text rendering, keyboard access, honest states and the read-only, human-gated behaviour stay in force.

Hallmark v2.0.0 (MIT), the skill and gate system by Hallmark contributors, supplied the floor, gates, theme structure and design file format. Hallmark is credited in `tokens.css`, here and in `THIRD_PARTY_LICENSES.md`.

## User and job

The user is a tired on-call engineer who must see what broke, why and what to decide in seconds. The first view at 1280x720 shows what broke, why, what to change, verdict, severity, a confidence ring and the start of the causal chain without scrolling. One page scroll carries the rest. Nothing waits for hover to become readable.

The incident console turns each incident into a case file. The fault lab is where test cases are staged. Both screens use the same case language, numbering, status words, status icons and 38.2 / 61.8 split.

- Case file header: case number, severity and verdict.
- Hypotheses: Supported, Ruled out or Still open, each with the evidence that decided it.
- Evidence items: numbered exhibits E1, E2 that open from any claim.
- Causal chain: the trail from root cause to symptom, with root cause in coral and the symptom at the end.
- Remediation: the recommendation, and the engineer decides Approve, Reject or Send back. Nothing is applied.
- Fault lab on 8502: where test cases are staged.

No magnifying glasses, fingerprints, police tape or cartoon art. Wording is plain: the event, the component, the value, the decision. No invented numbers.

## System

- Genre: atmospheric (dark spatial override)
- Shape: app screen
- Theme: custom dark spatial, overriding Cobalt light surfaces
- Base hue: 265
- Golden angle: 137.5
- Hues: main 265 indigo; first rotation `265 + 137.5 = 42.5` coral amber; second rotation `42.5 + 137.5 = 180` teal
- Axes: dark 18/265 / grotesk-sans / indigo 265, coral amber 42.5, teal 180
- Posture: full-palette, area ratio 61.8 background, 23.6 panels, 14.6 accents
- Signature: glowing numbered causal path whose links open exhibits
- Overrides: depth, glass and glow are allowed; contrast still overrides the area ratio and every text pair meets WCAG AA
- Layout: 38.2 / 61.8 columns, spacing 5, 8, 13, 21, 34, 55 px, type scale 1.272

The Hallmark stamp and critique line are the first two comments in `tokens.css`, followed by the override waiver.

## Palette

The user-supplied dark base is kept. `--color-primary` is raised from 68% to 70% lightness because 68% measured 4.49:1 on `--color-raised`, just below AA for normal text; at 70% it measures 4.82:1. All other base colours are kept as given.

Colour roles:

- Background, panel, raised and edge: the three planes plus their edge.
- Primary indigo: focus rings, links, selection, confidence ring and numbered step nodes.
- Accent coral amber: actions and root cause. Primary action buttons, approved decision action, root cause node and the "what to change" emphasis use accent.
- Second teal: evidence and supported. Exhibit links, evidence drawer accents, supported status and lineage seeds use teal.
- Refuted, warning and unknown: their own colours, always paired with an icon and a plain label.

Every text pair is checked below. Bright fills use `--color-bg` as their ink: 6.85:1 on primary, 8.18:1 on accent and 10.72:1 on second. Edge is a border token, not text.

### Status vocabulary

Colour is never the only signal. Every status carries its plain label and one inline geometric SVG icon from a single set (16px, 1.5px stroke, `aria-hidden="true"` when the label is present). No emoji, no decorative dots.

| State | Token | Plain label | Icon | Contrast on background / panel / raised |
| --- | --- | --- | --- | --- |
| Supported | `--color-status-supported` | Supported | check mark | 10.72:1 / 9.16:1 / 7.53:1 |
| Refuted | `--color-status-refuted` | Ruled out | cross | 7.25:1 / 6.19:1 / 5.10:1 |
| Warning | `--color-status-warning` | Warning | warning triangle | 11.49:1 / 9.82:1 / 8.08:1 |
| Unknown | `--color-status-unknown` | Still open | question mark | 7.90:1 / 6.75:1 / 5.56:1 |

## Depth and motion

Three planes:

1. Ambient background: `--color-bg` with two soft glows, indigo from the upper left and teal from the upper right (`--glow-indigo`, `--glow-teal`), fixed behind the page.
2. Floating translucent panels: `color-mix` of `--color-panel` over the background at 78% to 82% opacity, `backdrop-filter: blur(var(--blur-glass))` (21px) with `-webkit-backdrop-filter`, radius 21px, one hairline edge, thin light top edge and layered shadows at 8, 21 and 55 px blur.
3. Raised focus cards: `--color-raised` at 86% to 92% opacity, radius 21px, stronger `--shadow-raised`, top-edge light line and hover lift.

Controls use radius 13px; panels and raised focus cards use radius 21px. Actions and exhibit links keep the 44px hit target.

- Cards lift slightly on hover: `translateY(-2px)` with a stronger shadow, 150 to 200ms, transform and shadow only.
- The evidence drawer slides in from the right above a dimmed scene: `<dialog>` with `::backdrop` in `color-mix` of `--color-bg` 62%, slide 21px and fade over 250ms. It uses `--shadow-dialog` and glass blur.
- Causal chain: glowing numbered nodes on a connected vertical path. Root cause is coral with `--shadow-node-accent`. Numbered steps glow indigo with `--shadow-node`. The end symptom marker uses teal with `--shadow-node-second`. Each step claim and exhibit reference opens the evidence drawer.
- Motion is 150 to 250ms (`--dur-micro` 150ms, `--dur-short` 200ms, `--dur-long` 250ms), transform, opacity, box-shadow and background-color only, never `transition: all`, never width, height, top or left. Under `prefers-reduced-motion: reduce` all durations collapse, animations stop and scroll is instant.

## Layout

- 38.2 / 61.8 columns, gap 34px, capped at 1440px, centred, gutter 34px.
- One page scroll: no nested scrollbars in the inbox, cases, live steps or case column. Both columns flow with the page.
- First view at 1280x720: what broke, why, what to change, verdict, severity, a confidence ring and the start of the causal chain are all visible without scrolling.
- Run details folded away: job id, trace id, window, tool calls and tokens live in one closed `<details>` called Run details.
- Real and saved cases sit above samples. Live signals are shown as a small list; samples are folded away in a closed Samples disclosure.
- Repeated domain text is removed: the failure domain appears once in Run details, not in multiple summary stats.
- Spacing scale: 5, 8, 13, 21, 34 and 55px only (`--space-1` to `--space-6`).
- Type scale: 1.272, base 16px: 12.58, 16, 20.35, 25.89, 32.93, 41.89, 53.28, 67.77px.
- Evidence references are underlined body-face buttons with a 44px hit area; activating one opens the right-side `<dialog>` evidence drawer, sets focus to its heading and returns focus on close. Exhibit id stays in the URL.
- Loading, empty, error and inconclusive states exist for inbox, cases, live steps, case file, lineage, remediation and approval. Loading uses shaped skeletons, errors name what broke and what to do, empty states offer one action, and inconclusive diagnoses show missing evidence and next checks instead of a fix.
- Approval gate: Approve, Reject and Send back are always visible; Select decisions record only and never apply or execute. Replay decisions are labelled as local replay records.

### Incident console, port 8501

One top bar holds Incident Agent, case number, severity, verdict, Replay badge and API status. Below it the 38.2 / 61.8 split runs the full page.

- Left 38.2 column: floating glass incident inbox with Cases first (real and saved cases above samples), live Signals, Samples folded away, Paste signal JSON folded away; below it the floating glass Live investigation steps fed by the event stream.
- Right 61.8 column: raised hero case card with verdict, severity, confidence ring, what broke (symptom), why (root cause) and what to change (top remediation option, labelled NOT APPLIED), with Run details folded away; then the causal hero panel with root cause and the connected glowing trail; then hypothesis board, lineage graph, remediation with diff, risks, validation and rollback, and the approval gate.

### Fault lab, port 8502

The fault lab is where test cases are staged. It uses the same dark planes, glows, glass panels, raised cards, 38.2 / 61.8 split and spacing. Main 61.8 lists staged test cases; side 38.2 holds the selected case and the single primary Stage case action. It never shows agent decision controls.

## Typography and local fonts

Three locally stored open-licence faces keep the demo working offline. No external font request is made.

- Display and case heads: Familjen Grotesk 500 and 600, `--font-display`, sentence case, tracking `-0.028em`, line height 1.06 on large heads and 1.15 on section heads.
- Body, labels, table heads, status labels and controls: IBM Plex Sans 400 and 500, `--font-body`. Labels are body face at 12.58px, sentence case, untracked. No uppercase or tracked caps labels.
- Code, machine values, timestamps, thresholds and measurements: JetBrains Mono 400 and 500, `--font-outlier`. It is never a label, head or chip.

Files and licences:

- `fonts/familjen-grotesk-latin.woff2`, OFL 1.1, `fonts/OFL-FamiljenGrotesk.txt`
- `fonts/ibm-plex-sans-latin.woff2`, OFL 1.1, `fonts/OFL-IBMPlexSans.txt`
- `fonts/jetbrains-mono-latin.woff2`, OFL 1.1, `fonts/OFL-JetBrainsMono.txt`

All three `@font-face` rules set `font-display: swap` and load from `./fonts` relative to `tokens.css`.

## Tokens

`tokens.css` is the source of truth. Every colour token is listed with its hex value and contrast ratio.

### Colour tokens

| Token | OKLCH | Hex | Contrast ratio |
| --- | --- | --- | --- |
| `--color-bg` | `oklch(18% 0.06 265)` | `#050F2C` | 16.83:1 with `--color-text`; 9.47:1 with `--color-muted` |
| `--color-panel` | `oklch(25% 0.07 265)` | `#111F43` | 14.38:1 with `--color-text`; 8.09:1 with `--color-muted` |
| `--color-raised` | `oklch(31% 0.08 265)` | `#1C2E58` | 11.83:1 with `--color-text`; 6.65:1 with `--color-muted` |
| `--color-edge` | `oklch(45% 0.09 265)` | `#3C5387` | 2.50:1 on `--color-bg` (border, not text) |
| `--color-primary` | `oklch(70% 0.17 265)` | `#6A99FF` | 6.85:1 on bg; 5.85:1 on panel; 4.82:1 on raised; 6.85:1 with `--color-bg` ink |
| `--color-primary-hover` | `oklch(74% 0.17 265)` | `#75A6FF` | 7.79:1 with `--color-bg` ink |
| `--color-accent` | `oklch(76% 0.16 42.5)` | `#FF8B59` | 8.18:1 on bg; 6.99:1 on panel; 5.75:1 on raised; 8.18:1 with `--color-bg` ink |
| `--color-accent-hover` | `oklch(80% 0.16 42.5)` | `#FF9865` | 8.94:1 with `--color-bg` ink |
| `--color-second` | `oklch(80% 0.13 180)` | `#40D9C1` | 10.72:1 on bg; 9.16:1 on panel; 7.53:1 on raised; 10.72:1 with `--color-bg` ink |
| `--color-text` | `oklch(96% 0.01 265)` | `#EEF2F9` | 16.83:1 on bg; 14.38:1 on panel; 11.83:1 on raised |
| `--color-muted` | `oklch(78% 0.03 265)` | `#AEB8CB` | 9.47:1 on bg; 8.09:1 on panel; 6.65:1 on raised |
| `--color-refuted` | `oklch(74% 0.18 18)` | `#FF747F` | 7.25:1 on bg; 6.19:1 on panel; 5.10:1 on raised |
| `--color-warning` | `oklch(84% 0.15 90)` | `#F0C543` | 11.49:1 on bg; 9.82:1 on panel; 8.08:1 on raised |
| `--color-unknown` | `oklch(74% 0.10 300)` | `#B49CE1` | 7.90:1 on bg; 6.75:1 on panel; 5.56:1 on raised |
| `--color-status-supported` | alias of `--color-second` | `#40D9C1` | 10.72:1 on bg; 9.16:1 on panel; 7.53:1 on raised |
| `--color-status-refuted` | alias of `--color-refuted` | `#FF747F` | 7.25:1 on bg; 6.19:1 on panel; 5.10:1 on raised |
| `--color-status-warning` | alias of `--color-warning` | `#F0C543` | 11.49:1 on bg; 9.82:1 on panel; 8.08:1 on raised |
| `--color-status-unknown` | alias of `--color-unknown` | `#B49CE1` | 7.90:1 on bg; 6.75:1 on panel; 5.56:1 on raised |
| `--color-success` | alias of `--color-second` | `#40D9C1` | 10.72:1 on bg |
| `--color-error` | alias of `--color-refuted` | `#FF747F` | 7.25:1 on bg |

Glass panels and cards use `color-mix` of the opaque panel or raised token with transparency. Over the darker background they are darker than the opaque base, so the checked text contrasts hold or improve. Lineage seed nodes use `--color-text` for both the node name and the layer line because `--color-muted` on the teal-tinted seed fill measured 4.23:1; the text token measures 7.52:1 there.

### Non-colour tokens

| Group | Tokens | Values |
| --- | --- | --- |
| Area budget | `--area-background`, `--area-panels`, `--area-accent` | 61.8%, 23.6%, 14.6% |
| Fonts | `--font-display`, `--font-body`, `--font-outlier` | Familjen Grotesk, IBM Plex Sans, JetBrains Mono with local fallbacks |
| Type scale | `--text-label`, `--text-body`, `--text-lead`, `--text-title`, `--text-heading`, `--text-case`, `--text-display`, `--text-display-lg` | 12.58px, 16px, 20.35px, 25.89px, 32.93px, 41.89px, 53.28px, 67.77px (ratio 1.272) |
| Leading and tracking | `--leading-label`, `--leading-body`, `--leading-heading`, `--leading-tight`, `--tracking-display`, `--tracking-body`, `--tracking-label` | 1.35, 1.55, 1.15, 1.06, -0.028em, 0, 0 |
| Weights | `--weight-regular`, `--weight-medium`, `--weight-semibold` | 400, 500, 600 |
| Spacing | `--space-1`, `--space-2`, `--space-3`, `--space-4`, `--space-5`, `--space-6` | 5px, 8px, 13px, 21px, 34px, 55px |
| Layout | `--container-max`, `--gutter`, `--layout-main`, `--layout-side`, `--layout-gap`, `--layout-split`, `--control-height`, `--row-height`, `--hit-target` | 1440px, 34px, 61.8fr, 38.2fr, 34px, `minmax(0, 61.8fr) minmax(0, 38.2fr)`, 34px, 55px, 44px |
| Depth | `--radius-control`, `--radius-panel`, `--radius-pill`, `--rule-hair`, `--focus-ring`, `--blur-glass` | 13px, 21px, 999px, 1px, 2px, 21px |
| Glows | `--glow-indigo`, `--glow-teal` | Soft indigo upper-left and teal upper-right radial background glows |
| Shadows | `--shadow-panel`, `--shadow-raised`, `--shadow-node`, `--shadow-node-accent`, `--shadow-node-second`, `--shadow-dialog` | 8, 21 and 55px blurred smoke layers with light inset top edge; indigo, coral and teal node glows; dialog depth |
| Motion | `--ease-out`, `--ease-in`, `--ease-in-out`, `--dur-micro`, `--dur-short`, `--dur-long` | cubic-bezier(0.16, 1, 0.3, 1), cubic-bezier(0.7, 0, 0.84, 0), cubic-bezier(0.65, 0, 0.35, 1), 150ms, 200ms, 250ms |
| Layers | `--z-base`, `--z-raised`, `--z-dropdown`, `--z-sticky`, `--z-sticky-nav`, `--z-modal`, `--z-toast`, `--z-tooltip` | 1, 10, 100, 200, 300, 400, 500, 600 |

## Controls and access

- Primary actions use accent coral with `--color-bg` ink, radius 13px, top-edge light line and shadow. Secondary controls use the glass raised plane and text ink. Focus ring is 2px `--color-primary` with 2px offset, visible immediately.
- Links and exhibit references use `--color-second` teal, underlined, with a 44px hit area. They open the drawer from any claim.
- Status labels always include their icon and text; colour is never the only signal.
- Evidence drawer: native `<dialog>` with `aria-labelledby`, heading focus on open, Escape to close, native focus return to the invoking reference, URL exhibit state and previous/next controls.
- Reduced motion disables animations, transitions and smooth scrolling.
- Text never dips below AA at any surface in use. Contrast overrides the 61.8 / 23.6 / 14.6 area ratio and overrides any decorative preference.

## Exports

`tokens.css` in this project root, with local font files in `fonts/`. The console implementation is in `ui/console/` with server `ui/console_server.py`.

## Credits

- Hallmark v2.0.0 (MIT), skill and gate system by Hallmark contributors. Hallmark supplied the floor, gates, theme structure and this design file format, with depth, glass and glow waived by the explicit user override.
- Familjen Grotesk, IBM Plex Sans and JetBrains Mono are locally stored under the SIL Open Font License 1.1, with licence texts in `fonts/`.
