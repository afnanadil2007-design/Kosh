# Design and interactions

30 December 2026. What the interface does and why. The short contract for contributors is in
[DESIGN.md](../DESIGN.md).

## The idea

Kosh is a private place to look at your own numbers and try changes on them. Three states must never
be confused, so each has its own look:

| State | How it looks |
| --- | --- |
| Recorded | Neutral ink or the holding's own colour, always with its date |
| What if, projected or simulated | Indigo, a "What if" label, nothing saved |
| The next step | Jade |

A goal's target is a dashed amber line, so it never looks like money anyone has.

Holding colours follow the holding. Sorting or filtering never repaints them. Four slots cover most
books, gold and cash have fixed colours, and anything after that is grey. Both palettes were checked
with a script for lightness, chroma, contrast and colour-blind separation on their real surfaces.

Light does the decorating. A still, faint gradient sits behind the page, and the bars that float over
it are glass. Panels are matte, because figures are read there.

## Layout

- From 900 px the assistant is a column beside the page, 360 to 520 px wide. It never covers the page.
  Below 900 px it becomes its own page, with a working Back button.
- The dock and the full view are the same component with the same store. Switching keeps the draft,
  the scroll position and a running answer.
- Navigation is a 224 px rail, icons only below 1,240 px, and a bottom bar below 640 px.
- Page columns collapse by the width they have, so an open dock is treated like a narrower screen.
- On a phone, a record in Sources shows its name and then only the figures it has.

## The transcript

Only the transcript scrolls. The composer sits outside it, so it can't be pushed off the screen.

- Near the bottom, new text and cards are followed. The bottom edge stays within 24 px.
- Scrolling up stops that, and "Jump to latest" brings it back.
- Closing the chat returns keyboard focus to the button that opened it.
- A question that fails returns to the box. Stop keeps the book as it was.
- If a hosted answer's delivery fails, the person can check for it or stop it. It is never sent
  twice.

## Pages

**Setup.** One question group per view, with Back in the browser's own history. Typed records and a
CSV make the same preview, and nothing counts until it is saved. Skipping records leaves cash
unknown, which is different from zero.

**Overview.** One panel leads: the total with its date, and a beam that splits into what it is made of.
Each band is as thick as its share. Bars and Table show the same figures. Below it are the goal, one
thing worth checking, and the news with its real connection state.

**Explore.** Price change, Mix and Goal path share one preview with the chat. Changing it in either
place changes both. Nothing is saved without a separate step.

**Strategy Studio.** A rule against simply holding, with the same dates and costs. The page says that
the sample's prices are made up, right beside the result. A person's own rule needs its wording
confirmed before it can run. The learned-risk model failed calibration and stays unavailable.

**Kosh AI.** The chat at full width, with the same conversation as the panel. Before the first
question it shows the recorded mix, the goal and a price fall to try, and each one asks its own
question. Once there is a conversation, the list of earlier ones takes its place on the left.

**Paper Practice.** Pretend cash in a separate account. The assistant can cost an order and fill in
the form. Only the person can place it. Before there is an account, ten drawn units show what each
kind of order does, with made-up figures that say so. "Lose the reply" and "Refuse it" let someone practise what
happens when an order goes wrong.

**Journal.** Private. The assistant can open the page and can't read it. Drafts survive a reload, and
if two windows change one entry, the person chooses which version to keep.

**Sources.** Records, Documents and Research. Conflicts are settled value by value. News is checked
only after the person agrees to what is sent.

**Settings.** AI and news side by side, each with its real state, the reason and the next step. The
server describes both once, and the chat, the market brief and Research repeat that. Keys are never
typed into the page.

## Motion

Everything uses one curve and is CSS, apart from a dialog closing and the theme fade, which use the
browser's own animation calls. There is no animation library.

| What moves | How long |
| --- | --- |
| Presses and hovers | 140 ms |
| A page's parts, the first time it opens in a visit | 260 ms each, 45 ms apart |
| The highlight in the rail and in segmented buttons | 220 ms |
| The chat opening, and closing | 240 ms, 160 ms |
| The allocation beam when it is drawn | 480 ms |
| A control the assistant points at | a 350 ms fade |

Reduced motion removes the movement and keeps the state changes. Numbers never count up.

## What a second look changed

On 27 December the pages were inspected again in both themes, on a laptop and a phone width. Four
things were weak, and only those changed:

- Kosh AI opened on an empty column and three buttons. It now starts from the book.
- The Journal's first visit in a narrow layout was one wide button. It now opens on the form.
- Paper Practice repeated Strategy Studio's numbered list. It now shows a worked order with made-up
  figures.
- Panels looked flat in the dark theme. They now have a slightly lighter top edge.

Writing tests for the new start page also found that the full view had no main region or top heading for
screen readers, and that "Skip to content" did nothing there. Both are fixed.


Each page was captured in both themes at 1440, 390 and 360 px and read by eye. That found four faults
that passing tests had missed: record names wrapping one letter per line on a phone, a sent question
returning in the next new chat, a stray arrow on the conversation options button, and a caution
sentence splitting two related results. The first three now have a check.
