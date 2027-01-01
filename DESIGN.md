# Kosh design contract

For anyone changing the interface. The reasons are in [design and interactions](docs/DESIGN.md).

## Where things live

| Path in `frontend/src` | Holds |
| --- | --- |
| `ui/tokens.css` | Every colour, corner, shadow and duration, for both themes |
| `ui/base.css`, `ui/controls.css`, `ui/pages.css` | Type, controls, page layout |
| `ui/*.tsx`, `shared/controls.tsx` | Components used by more than one page |
| `app/` | Navigation, the page registry, the shared workspace state |
| `assistant/` | The dock, the full view, the transcript, answer cards |

Use a token, never a raw colour. A page may have its own small stylesheet for layout only.

## Colour

The look is called Prismatic Ledger: matte panels on a deep or pale canvas, glass only where something
floats, and four accents that each mean one thing.

| Role | Token | Dark | Light |
| --- | --- | --- | --- |
| Canvas | `--canvas` | `#0b1020` | `#f2f5fb` |
| Panel | `--s1` | `#141c2c` | `#ffffff` |
| Ink | `--ink` | `#ecf2ff` | `#17233a` |
| Secondary ink | `--ink-2` | `#b3bfd4` | `#46556d` |
| Jade: the main action, and what is recorded | `--accent` | `#38e0b2` | `#087f68` |
| Indigo: Kosh AI, what is selected, projections and what-ifs | `--plan` | `#818cff` | `#4344d5` |
| Amber: gold, a goal's target, and what needs attention | `--amber` | `#ffc46b` | `#b97a10` |
| Sky: cash, documents, news and other sources | `--sky` | `#50c9fc` | `#1266a2` |
| Loss, errors | `--neg` | `#f98c9d` | `#b42343` |

For coloured text use the matching `-ink` token. Those reach 4.5:1 on every surface; the plain accents
don't always. `-soft` is a fill and `-line` a border.

Holdings have their own series: `--c1` to `--c4`, then `--c-other`. Gold is always `--c-gold` and cash
always `--c-cash`. A holding keeps its colour on every page. Colour is never the only sign of anything:
a status has words, and a filled dot means it works now while a ring means it doesn't.

## Rules

- A recorded figure shows its date. A calculated one says "What if" or "Simulation".
- One main button for each view. Links and quiet buttons for the rest.
- Glass (`--glass` with `--blur`) only on the top bar, popovers, dialogs and the composer. Text and
  charts sit on solid panels. It turns solid for reduced transparency, more contrast, or no support.
- No panel inside a panel. A page has one composition that leads and quieter ones after it.
- Inter, with tabular figures. Indian digit grouping. No capitals for emphasis.
- Spacing in steps of 4 px. Corners 8, 12 or 18 px. Totals 32 to 56 px, section headings 17 to 22 px,
  body 14 to 16 px. Touch targets of at least 44 px on a phone.
- Movement 140, 220 or 320 ms on one curve, `cubic-bezier(0.22, 1, 0.36, 1)`. Name the properties that
  move. Overview's beam is the one longer movement, at 480 ms. Reduced motion leaves only a short fade
  while a page loads. Never animate a money value.
- In forced colours, keep the colour of a data mark and outline what is chosen.
- Each chart has a legend where it has two or more series, a table, and keyboard access.
- Every page works at 320 px, at 200% zoom and beside the open dock without sideways scrolling.
- Say what happened in plain words. Don't name internals, and don't show a control that does nothing.
