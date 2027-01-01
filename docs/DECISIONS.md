# Research and decisions

Researched 26 December 2026. "Observed" means read on the linked public page or measured on the
owner's ThinkPad X1 Carbon Gen 3. "Inferred" is my judgement. No product screen, asset or source
code was copied.

## Design references

| Source | Observed | What Kosh takes from it |
| --- | --- | --- |
| [Linear's 2024 redesign](https://linear.app/changelog/2024-03-20-new-linear-ui) | Redefined its base layers for hierarchy, balance and density; quieter sidebar, tabs and headers; more contrast in both themes | Compact navigation, few borders, one clear current view |
| [Copilot Money help](https://help.copilot.money) | Separate areas for investments, goals and an assistant | Value first, with evidence one step away. Detailed screens were not inspected, so this is inferred |
| [Midday assistant](https://midday.ai/docs/using-assistant) | One conversation answers questions and takes actions; an Auto mode picks the approach | Actions belong in the conversation. Midday's code is AGPL-3.0, so none was read or used |
| [Raycast AI Chat](https://manual.raycast.com/ai/ai-chat) | A quick question continues in a full workspace with its whole history | One thread shared by the dock and the full page |
| [Apple materials guidance](https://developer.apple.com/design/human-interface-guidelines/materials) | The page needs a browser to render, so its text was not read | Glass is limited to navigation and floating layers. Inferred from the owner's brief |

## Measured spikes

The spikes ran in a scratch folder with pinned versions and install scripts disabled. Chrome 159,
headless. Size is all JavaScript for a page after gzip; a bare React page is 60.3 kB.

### Transcript: a stream of 80 updates with a 180 px card inserted halfway

| | Added size | Frames over 32 ms | Stays put after scrolling up | Offers a jump | Gap after jump |
| --- | --- | --- | --- | --- | --- |
| Small follow hook | 0.8 kB | 0 of 209 | Yes | Yes | 0 px |
| assistant-ui 0.16.0 | 108.2 kB | 1 of 208 | Yes | Yes | 0 px |

### Opening the dock beside a chart and a table, eight times

| | Added size | Median frame | 95th percentile | Frames over 32 ms |
| --- | --- | --- | --- | --- |
| CSS width transition | 0.6 kB | 16.7 ms | 16.8 ms | 0 of 198 |
| Motion 15.0.3 layout animation | 55.4 kB | 16.7 ms | 16.8 ms | 0 of 199 |
| View Transitions API | 0.7 kB | 66.7 ms | 100.1 ms | 36 of 43 |

Headless Chrome composites in software, which may exaggerate the view transition cost. The CSS
version is smooth under the same condition, so there is no reason to take the risk.

## Decisions

**1. Kosh owns its transcript.** assistant-ui is a sound library: MIT, supports React 19, and its
external store adapter fits. It would add 78% to the current JavaScript for behaviour that a short
hook already matches here. *Revisit if* the chat needs branching, attachments or voice.

**2. CSS for motion.** No animation library. View transitions were the first choice and the
measurement ruled them out. *Revisit if* a gesture needs a real spring.

**3. A typed event stream, not AG-UI.** [AG-UI](https://docs.ag-ui.com/concepts/events) is MIT and
well designed. Kosh already has an ordered, replayable NDJSON stream with ownership and revision
checks, so it gains `part`, `delta`, `card` and `intent` events instead. The names are similar on
purpose. Kosh does **not** claim AG-UI compatibility.

**4. One Python orchestrator.** The existing gateway already handles reservations, cancellation,
late-write protection and account proof. Pydantic AI, LangGraph or CopilotKit would need all of that
wrapped again. CopilotKit's React core also lists 31 direct dependencies.

**5. Local understanding uses frames, not sentences.** A closed vocabulary with typo correction
turns a question into concepts, quantities and entities. A short table of frames maps those to typed
capabilities. A question that fits no frame goes to a hosted model if one is authorised, and to an
honest reply with useful next steps if not.

**6. Hosted turns are tool calls, then checked text.** Groq's documentation constrains the design:
`openai/gpt-oss-120b` supports [local tool calling](https://console.groq.com/docs/tool-use/local-tool-calling)
but not parallel calls, and [structured output](https://console.groq.com/docs/structured-outputs)
cannot be combined with streaming or tools. So tools run one at a time, the final text is plain, and
Kosh checks every figure in it against a tool result before showing it. The
[Responses API](https://console.groq.com/docs/responses-api.md) stays because the account proof
already covers it. Groq labels it beta.

**7. Existing charts stay SVG.** Their values are verified and they have keyboard access and tables.
ECharts was not measured because nothing in the brief needs it.

**8. A typed route registry replaces a router library.** Eight hash routes and browser history do
not need TanStack Router. The registry is generated from the API contract, so an unknown route is a
compile error on the client and a validation error on the server.

**9. Native dialog, details and form controls.** Radix is a good MIT option. The platform covers what
Kosh needs today, and the accessibility tests hold it to the same standard.

**10. A word table for unfamiliar wording.** Added on 27 December after two rounds on unseen questions
went badly with frames alone. `minishlab/potion-base-4M` is MIT, plain numbers in a safetensors file,
and small enough to reduce to 3.5 MB. An embedding model with a runtime would have needed a large
dependency and more memory. *Revisit if* a hosted model becomes the normal path.

**11. Three short briefs instead of one long one.** Added on 27 December after the first live session.
One set of instructions covered every question, and the model refused a fair question about silver and
did a sum in its head. Now sized questions go out under a
[strict schema](https://console.groq.com/docs/structured-outputs), general ones without the book or a
tool, and the rest with one tool. The rules that sort them are small and testable. The cost is that a
wrongly sorted question gets the wrong brief. *Revisit if* the next session shows that happening.

**12. Temperature 0.5 and low effort, for now.** The first session sent no temperature, so it ran at
Groq's default of 1. [Groq advises](https://console.groq.com/docs/tool-use/local-tool-calling) 0 to 0.5
for tool calls. Low effort leaves the most room for an answer inside 4,000 reserved tokens. The next
session asks five questions with low and medium effort to see whether medium earns its cost.

## Licences

The rebuild adds no runtime dependency. It bundles one data file, listed in
[THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md). React, React DOM (MIT) and lucide (ISC) are unchanged, as is
the bundled Inter font (SIL OFL 1.1). The spike packages were MIT and were not kept.
