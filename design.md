# Design: Incident Agent

The locked system for the Incident Agent screens: the incident console on port 8501 and the fault lab on port 8502. `tokens.css` at the project root is the source of truth for values. The incident console is implemented as plain HTML, CSS and JS in `ui/console/`, served by `ui/console_server.py`; the fault lab remains specified here and is not built yet.

This revision applies the Hallmark Map / Diagram macrostructure to the working incident console and keeps the R8b dark palette, golden-angle hues, 61.8 / 23.6 / 14.6 colour ratio and spatial depth. It replaces every earlier layout, including the two-column scroll and Bento Grid. Where these rules conflict with earlier layout, motion limits or Hallmark's no-depth, no-glass or no-glow guidance, this file and the user's override win. Text rendering, keyboard access, honest states and the read-only, human-gated behaviour stay in force.

Hallmark v2.0.0 (MIT), the skill and gate system by Hallmark contributors, supplied the floor, gates, theme structure and design file format. Hallmark is credited in `tokens.css`, here and in `THIRD_PARTY_LICENSES.md`.

## User and job

The user is a tired on-call engineer who must see what broke, why and what to decide in seconds. The stage fills the screen with no page scrolling at 1280x720 or larger. The first view shows the living incident map, the floating verdict card with what broke, why, what to change and the confidence ring, the slim incident rail, the three-step guide and the bottom timeline. Nothing waits for hover or motion to become readable.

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
- Macrostructure: Map / Diagram, adapted to a working incident console
- Shape: app screen
- Theme: custom dark spatial, overriding Cobalt light surfaces
- Base hue: 265
- Golden angle: 137.5
- Hues: main 265 indigo; first rotation `265 + 137.5 = 42.5` coral amber; second rotation `42.5 + 137.5 = 180` teal
- Axes: dark 18/265 / grotesk-sans / indigo 265, coral amber 42.5, teal 180
- Posture: full-palette, area ratio 61.8 background, 23.6 panels, 14.6 accents
- Signature: living incident map with glowing symptom, cause, evidence and root cause nodes joined by paths
- Overrides: depth, glass, glow and motion limits are allowed by explicit user request; contrast still overrides the area ratio and every text pair meets WCAG AA
- Golden layout: open side sheet 38.2% and map 61.8%; node sizes 55px evidence, 70px cause, 89px anchor, stepping by 1.272; spacing 5, 8, 13, 21, 34, 55 px; type scale 1.272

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

## Surrounding panel recolour

The incident map itself, including its node colours, path colours and map background, keeps the R8b tokens above unchanged. Only the surroundings are recoloured: top bar, incident rail, verdict card, side sheets, drawers, buttons, legend and timeline. Hues are golden-angle steps: gold 85, sky 222.5, rose 0.

- Area ratio around the map: 61.8 surface and card, 23.6 soft tints, 14.6 accents.
- Box identities: incident rail uses `--panel-sky-tint`; verdict card gets a gold top edge; side sheet gets a rose top edge; inner boxes get a thin left bar: diff gold, risks rose, validation sky, rollback teal.
- Text roles: heading gold, label sky, body ivory, secondary muted. Side sheet titles use rose; rejected actions and ruled-out text use rose; links use sky. Text is never coloured at random.
- Buttons: Approve is gold with a check icon; Reject is rose with a cross icon; Send back is sky with a return icon. Main buttons are gold with surface ink; secondary buttons use card and edge. No bright blue panels and no pure white.
- Every text pair below meets WCAG AA. Bright fills use `--panel-surface` as their ink: 10.28:1 on gold, 9.55:1 on sky, 8.35:1 on rose and 9.06:1 on teal.

| Token | OKLCH | Hex | Contrast ratio |
| --- | --- | --- | --- |
| `--panel-surface` | `oklch(22% 0.025 0)` | `#24161A` | 15.06:1 with `--panel-text`; 9.02:1 with `--panel-muted` |
| `--panel-card` | `oklch(27% 0.03 0)` | `#332026` | 13.20:1 with `--panel-text`; 7.90:1 with `--panel-muted` |
| `--panel-edge` | `oklch(42% 0.04 0)` | `#60444C` | 2.02:1 on surface (border, not text) |
| `--panel-gold` | `oklch(83% 0.11 85)` | `#E8C270` | 10.28:1 on surface; 9.00:1 on card; 9.42:1 on gold tint; 10.28:1 with surface ink |
| `--panel-sky` | `oklch(80% 0.08 222.5)` | `#82CAE3` | 9.55:1 on surface; 8.37:1 on card; 8.97:1 on sky tint; 9.55:1 with surface ink |
| `--panel-rose` | `oklch(78% 0.09 0)` | `#E89FB5` | 8.35:1 on surface; 7.31:1 on card; 7.71:1 on rose tint; 8.35:1 with surface ink |
| `--panel-teal` | `oklch(78% 0.1 180)` | `#66CCBA` | 9.06:1 on surface; 7.93:1 on card; 8.47:1 on teal tint; 9.06:1 with surface ink |
| `--panel-text` | `oklch(95% 0.012 85)` | `#F2EEE6` | 15.06:1 on surface; 13.20:1 on card; 14.14:1 on sky tint; 13.81:1 on gold tint; 13.91:1 on rose tint; 14.08:1 on teal tint |
| `--panel-muted` | `oklch(79% 0.02 85)` | `#C0BAAC` | 9.02:1 on surface; 7.90:1 on card; 8.46:1 on sky tint; 8.27:1 on gold tint; 8.32:1 on rose tint; 8.43:1 on teal tint |
| `--panel-sky-tint` | `oklch(24% 0.025 222.5)` | `#112228` | 14.14:1 with `--panel-text`; 8.97:1 with `--panel-sky` |
| `--panel-gold-tint` | `oklch(25% 0.025 85)` | `#272114` | 13.81:1 with `--panel-text`; 9.42:1 with `--panel-gold` |
| `--panel-rose-tint` | `oklch(25% 0.025 0)` | `#2C1D21` | 13.91:1 with `--panel-text`; 7.71:1 with `--panel-rose` |
| `--panel-teal-tint` | `oklch(24% 0.022 180)` | `#132320` | 14.08:1 with `--panel-text`; 8.47:1 with `--panel-teal` |

Glass surroundings use `color-mix` of `--panel-card` or `--panel-surface` with transparency over the unchanged map background, which darkens the effective fill and holds or improves every checked ratio.

## Depth and motion

Three planes:

1. Ambient background: `--color-bg` with two soft glows, indigo from the upper left and teal from the upper right (`--glow-indigo`, `--glow-teal`), fixed behind the page.
2. Floating translucent panels: `color-mix` of `--color-panel` over the background at 78% to 82% opacity, `backdrop-filter: blur(var(--blur-glass))` (21px) with `-webkit-backdrop-filter`, radius 21px, one hairline edge, thin light top edge and layered shadows at 8, 21 and 55 px blur.
3. Raised focus cards: `--color-raised` at 86% to 92% opacity, radius 21px, stronger `--shadow-raised`, top-edge light line and hover lift.

Controls use radius 13px; panels and raised focus cards use radius 21px. Actions and exhibit links keep the 44px hit target.

- Cards lift slightly on hover: `translateY(-2px)` with a stronger shadow, 150 to 200ms, transform and shadow only. The verdict card tilts slightly toward the pointer.
- The side sheet glides open in the 38.2% column with a 250ms translateX and opacity transition over the dimmed map edge, using `--shadow-dialog` and glass blur.
- The living map is drawn in SVG: glowing nodes for symptom, suspected causes, evidence and root cause, joined by paths in fixed left-to-right lanes. Root cause is coral; evidence and supported causes are teal; ruled-out causes fade and shrink; the supported cause brightens.
- Motion is driven only by real trace events: nodes appear with a soft spring as evidence is gathered, paths draw in, and when the verdict lands a coral pulse travels from root cause to symptom while the confidence ring fills. The Replay investigation button plays saved trace events and is clearly labelled Replay.
- Motion uses CSS, SVG and the Web Animations API only, animates transform and opacity for 60fps, never delays reading, and has a still version under `prefers-reduced-motion: reduce`. Background glows drift slowly. These motion rules override Hallmark's earlier motion limits.

## Layout

- No page scrolling at 1280x720 or larger: the stage is exactly 100dvh with hidden overflow, a slim collapsible incident rail on the left, a top bar, a central SVG map stage, a bottom timeline and a side sheet column.
- Golden proportions: when the side sheet opens it takes 38.2% of the workspace width and the map keeps 61.8%; when closed the map takes the full workspace width. The rail is 220px expanded and collapses to 55px.
- Map lanes are fixed left to right: symptom, suspected causes, evidence, root cause. Nodes never overlap or jump. The layout is computed once per case; Explore only changes visibility and opacity.
- Calm by default: only the trail from symptom to root cause and the verdict card are visible, at most 7 nodes before exploring. The Explore switch reveals ruled-out causes and evidence nodes.
- Evidence shows as a count on each node and opens in the side sheet. Clicking any node glides open the matching side sheet with its evidence. Clicking Fix and decide opens the sheet with diff, risks, validation, rollback and Approve, Reject and Send back.
- A three-step guide sits in the top bar: 1 What happened, 2 Why we think so, 3 What to do, with Next and Back. Each step moves the camera smoothly to its part of the map and opens the matching sheet. Free node clicking still works.
- A thin timeline along the bottom scrubs through real trace events. Nodes and paths reveal as events arrive, ruled-out causes fade and shrink at evaluation, the supported cause brightens, and the verdict pulse and confidence ring fill land at the diagnosis event. A Replay investigation button plays saved trace events and is labelled Replay.
- Spacing scale: 5, 8, 13, 21, 34 and 55px only (`--space-1` to `--space-6`). Type scale 1.272, base 16px: 12.58, 16, 20.35, 25.89, 32.93, 41.89, 53.28, 67.77px.
- Node sizes step by 1.272: evidence groups 55px, causes 70px, symptom and root cause 89px. Every visible node shows a data-built headline of up to three wrapped lines with no ellipsis, plus a small caption. Explore groups evidence under each cause into one "N exhibits" node that opens the side sheet on click; dense mode keeps labels at 14px and normal mode at 16px.
- The verdict card floats top right of the map stage: verdict, severity, confidence ring, what broke, why and what to change, with one Fix and decide action. Job id, trace id, window, tool calls and tokens are folded into sheet details.
- Real and saved cases sit above samples in the rail; samples and Paste signal JSON are folded away.
- Loading, empty, error and inconclusive states exist for the rail, map stage, side sheet, remediation and approval. Loading uses shaped skeletons, errors name what broke and what to do, empty states offer one action, and inconclusive diagnoses show missing evidence and next checks instead of a fix.
- Approval gate: Approve, Reject and Send back are always visible; decisions record only and never apply or execute. Replay decisions are labelled as local replay records.

### Incident console, port 8501

The screen is one map stage, not a scroll of cards.

- Incident rail: slim glass column on the left with a collapse toggle, Cases above Samples, live Signals, folded Samples and folded Paste signal JSON.
- Top bar: Incident Agent, case number, the three-step guide with Back and Next, Explore switch, Replay badge and API status.
- Map stage: full-height SVG living map in fixed lanes (symptom, suspected causes, evidence, root cause), glowing nodes joined by paths, evidence counts on nodes, map legend, and the floating verdict card top right.
- Side sheet: glides open at 38.2% width with node evidence, exhibit details, confidence reasons, lineage, or Fix and decide with diff, risks, validation, rollback and the approval gate. Escape closes it and returns focus.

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
| Surrounding area budget | `--panel-surface-ratio`, `--panel-tint-ratio`, `--panel-accent-ratio` | 61.8%, 23.6%, 14.6% |
| Fonts | `--font-display`, `--font-body`, `--font-outlier` | Familjen Grotesk, IBM Plex Sans, JetBrains Mono with local fallbacks |
| Type scale | `--text-label`, `--text-body`, `--text-lead`, `--text-title`, `--text-heading`, `--text-case`, `--text-display`, `--text-display-lg` | 12.58px, 16px, 20.35px, 25.89px, 32.93px, 41.89px, 53.28px, 67.77px (ratio 1.272) |
| Leading and tracking | `--leading-label`, `--leading-body`, `--leading-heading`, `--leading-tight`, `--tracking-display`, `--tracking-body`, `--tracking-label` | 1.35, 1.55, 1.15, 1.06, -0.028em, 0, 0 |
| Weights | `--weight-regular`, `--weight-medium`, `--weight-semibold` | 400, 500, 600 |
| Spacing | `--space-1`, `--space-2`, `--space-3`, `--space-4`, `--space-5`, `--space-6` | 5px, 8px, 13px, 21px, 34px, 55px |
| Layout | `--container-max`, `--gutter`, `--layout-main`, `--layout-side`, `--layout-gap`, `--layout-split`, `--control-height`, `--row-height`, `--hit-target`, `--rail-width`, `--rail-width-collapsed`, `--topbar-height`, `--timeline-height`, `--verdict-width`, `--map-node-evidence`, `--map-node-cause`, `--map-node-anchor`, `--sheet-open-ratio`, `--map-open-ratio` | 1440px, 34px, 61.8fr, 38.2fr, 34px, `minmax(0, 61.8fr) minmax(0, 38.2fr)`, 34px, 55px, 44px, 220px, 55px, 55px, 55px, 330px, 55px, 70px, 89px, 38.2%, 61.8% |
| Depth | `--radius-control`, `--radius-panel`, `--radius-pill`, `--rule-hair`, `--focus-ring`, `--blur-glass` | 13px, 21px, 999px, 1px, 2px, 21px |
| Glows | `--glow-indigo`, `--glow-teal` | Soft indigo upper-left and teal upper-right radial background glows |
| Shadows | `--shadow-panel`, `--shadow-raised`, `--shadow-node`, `--shadow-node-accent`, `--shadow-node-second`, `--shadow-dialog` | 8, 21 and 55px blurred smoke layers with light inset top edge; indigo, coral and teal node glows; dialog depth |
| Motion | `--ease-out`, `--ease-in`, `--ease-in-out`, `--dur-micro`, `--dur-short`, `--dur-long`, `--dur-spring`, `--dur-pulse` | cubic-bezier(0.16, 1, 0.3, 1), cubic-bezier(0.7, 0, 0.84, 0), cubic-bezier(0.65, 0, 0.35, 1), 150ms, 200ms, 250ms, 420ms, 700ms |
| Layers | `--z-base`, `--z-raised`, `--z-dropdown`, `--z-sticky`, `--z-sticky-nav`, `--z-modal`, `--z-toast`, `--z-tooltip` | 1, 10, 100, 200, 300, 400, 500, 600 |

## Controls and access

- Primary actions use accent coral with `--color-bg` ink, radius 13px, top-edge light line and shadow. Secondary controls use the glass raised plane and text ink. Focus ring is 2px `--color-primary` with 2px offset, visible immediately.
- Links and exhibit references use `--color-second` teal, underlined, with a 44px hit area. They open the side sheet from any claim.
- Status labels always include their icon and text; colour is never the only signal.
- Map nodes are keyboard focusable buttons (`tabindex="0"`, Enter or Space opens the side sheet) with visible focus rings. The side sheet has a heading focus target, Escape to close and focus return to the invoking node or button.
- Reduced motion disables animations, transitions, camera glide, pulses and smooth scrolling; the map renders the settled still version and the confidence ring is filled immediately.
- Text never dips below AA at any surface in use. Contrast overrides the 61.8 / 23.6 / 14.6 area ratio and overrides any decorative preference.

## Exports

`tokens.css` in this project root, with local font files in `fonts/`. The console implementation is in `ui/console/` with server `ui/console_server.py`.

## Credits

- Hallmark v2.0.0 (MIT), skill and gate system by Hallmark contributors. Hallmark supplied the floor, gates, theme structure and this design file format, with depth, glass and glow waived by the explicit user override.
- Familjen Grotesk, IBM Plex Sans and JetBrains Mono are locally stored under the SIL Open Font License 1.1, with licence texts in `fonts/`.
