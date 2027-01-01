# What the final pass changed

30 December 2026, from `3d702a5`. There is no new backend feature, database change or package. The sums
and the MCP tools are the same.

| Area | Before | Now |
| --- | --- | --- |
| Connections | Four pages described AI and news in different words, and the launcher forced both off | One description for every page, with the reason and the next step. [Details](provider-status.md) |
| Starting an AI session | Several files prepared by hand, on another book | One command that asks the account questions and needs the word "approve" |
| News | An empty list with no reason | Settings and Research say why. A real company can be looked up apart from the sample |
| Colour | One green accent on near-black, or on white | Four accents, each with one meaning, in both themes. [Rules](../../DESIGN.md) |
| Overview | The total above separate boxes, the goal as a thin bar | The total runs into a beam that splits into the holdings. The goal is a path towards its target |
| Paper Practice | Two boxes and an empty page | One panel with an example order that can be filled, half filled, lost or refused, and the three steps to a first order |
| First run | Plain steps | The same steps with a progress line and a clear selected answer |
| Movement | Mostly fades | The navigation highlight and tabs glide, the beam splits, the dock and dialogs slide, in 140 to 480 ms. Money never counts up |

Explore, Strategy Studio, the Journal, the Sources tables and the chat kept their layout. They got the new
colours, surfaces and movement, and Research got its new section. Their structure already did its job.

## Faults found by using it

These came from the walkthrough, the captures and the tests, and all are fixed.

- A connection that couldn't be used for the person's own book still had a filled dot beside "Local".
- The navigation highlight kept its desktop shape at 200% zoom.
- The example order's four buttons were wider than a 320 px screen.
- The Journal was 4 px too wide on a phone, caused by this pass's own scrollbar padding.
- An empty chat on a small phone opened scrolled down, with its heading out of sight.
- The rest of the book was drawn in the colour of cash on the chat's what-if card.
- Settings said twice in one paragraph that the key is stored, and said it again after the provider had
  refused that key. A refused key now asks for a working one.
- In Windows high contrast mode the bars and legend dots vanished, and chosen answers in Settings looked like
  the others.
- The setup footer had become see-through, so a button showed behind its text. It is solid again, and so is the
  top bar in Firefox, which doesn't always draw the blur.
- “Delete for good” appeared for a moment in the green of the button before it.
- The assistant offered "Show me an example" and "Give me an example" side by side.

## Afterwards: permission that lasts

Hosted AI asked for a new approval in a terminal every hour, and news asked every day. The owner asked for
both to stay on once they are turned on. Settings now has one form for each, and the permission holds over
restarts, ports and reset books until it is withdrawn. Request limits, the sample-book rule and the approval
for formal evaluations stayed as they were. Testing it found two more faults: turning news off in one
running copy didn't reach the others, and a rate limit was remembered until Kosh was restarted.
