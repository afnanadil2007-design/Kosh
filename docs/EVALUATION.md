# Evaluation

How Kosh is tested, what the results were, and what is still open. 1 January 2027.

All tests use fictional books. AI and news are off except in the hosted sessions below.

## Results

The tests ran on 1 January 2027 on `32608f0`. This version changed how AI and news are connected, so **it has not
had its own live run**. Core passed on `644c134`, an earlier version. That result stays with that version,
and this one is unqualified until Core is asked again.

| Check | Result |
| --- | --- |
| Backend tests | 1,847 passed in one complete run |
| Browser tests, Chromium | 111 passed in one run |
| Browser tests, Firefox | 111 passed in one run |
| The whole journey by script, 30 December, dark with the chat open and light with it closed | 62 of 62 steps, no request left the computer |
| Local assistant, development conversations | 112 of 112 questions, journal text leaked 0 times, book changed 0 times |
| Ruff, mypy (101 files), TypeScript, ESLint, API contract | Pass |
| Known vulnerabilities in the packages Kosh runs on, 30 December | 0. One moderate advisory concerns `minimatch`, which only the linter uses |
| Fresh clone: install, build, seed, serve | Works with the README's commands |
| Backup and restore of a sample book | 48 tables, no differences |
| Requests from another site or host name | 403 |

This version adds the permission that stays on for AI and news. Two processes were started, killed and
started again with stand-in keys: the permission, "Local only" and "news off" all held over the restart,
another port and another book, and a withdrawal held too. A browser test goes from the welcome page to a
hosted answer and a news check, with both providers' replies made up.

One older test failed on 1 January because it quoted a monthly amount for December. Kosh was right, with one
payment fewer left, so the test now holds the day it was written for.

The browser tests need no network. They cover the hosted model's screens with a simulated status, and
the real exchange is covered in the backend tests with a fake provider.

## Local assistant

`scripts/evaluate_assistant.py` runs whole conversations through the real endpoint. After every
question it checks the figures, the requested page action, that the book is unchanged, and that a
secret planted in the Journal doesn't appear.

| Set | First run | Now |
| --- | --- | --- |
| Development, 112 questions | Used while building | All pass |
| Unseen 1, 71 questions | **33** | All pass, after fixing what it found |
| Unseen 2, 58 questions | **25** | All pass, after fixing what it found |
| Unseen 3, 52 questions | **21** | Inspected since, so it no longer counts as unseen |

Only first runs say anything about new wording. On the third set, 12 more questions got the right
question as a button, 3 were misread and the rest were missed.

Later that day whole conversations were written in everyday wording, with typos, half sentences and
changes of subject. The assistant that wrote the code also wrote and graded them, by whether the reply
dealt with what was asked.

| Set | Turns | Handled on the first run |
| --- | --- | --- |
| Everyday 4, before any changes for it | 57 | About 21 (roughly 40%) |
| Everyday 5, after general changes for sets 1 to 4 | 49 | **21 (43%)**, with about 6 misread |
| Everyday 6, after vague descriptions and follow-ups were reworked | 56 | 29 (52%), with about 5 misread |
| Everyday 7, after the misread cases in set 6 were fixed | 53 | **21 (40%)**, with 7 misread |

Set 7 also has 3 answers that were right but came labelled as partial. So work on the rules has not
measurably changed how they cope with wording they haven't met: about four or five in ten. What did
improve is the conversation itself: earlier what-ifs, comparisons, pauses, corrections and "show me"
now carry over. Every misread case found in sets 5 to 7 was fixed and most are tests. Most misses end in an honest "I can answer these
instead". Fixed rules don't cover free language. That is the hosted model's job.

## Hosted model

**The first live session did not go well.** On 27 December 2026 `openai/gpt-oss-120b` was asked ten
questions about a fictional book. Four answers were good enough.

| Measure | Result |
| --- | --- |
| Questions asked, provider errors | 10, 0 |
| Scored 3 or 4 out of 4 | **4 of 10**, scored by the assistant that wrote the code |
| Wrong figures shown | 0 |
| Wrong statements shown | 2 answers |
| Time to an answer, median and longest | 1.31 s and 1.75 s |
| Requests, reserved tokens, tokens used | 10, 25,819 and 6,803, plus one small account check |

| Question | Score | What happened |
| --- | --- | --- |
| Would a rough patch hurt someone like me? | 3 | Right split and reason |
| Describe my money to my grandmother | 2 | Left out the total and the cash amount |
| Does my education plan look realistic? | 2 | Right shortfall, but called cash "invested" |
| Thoughts on silver? | 1 | Refused a fair general question |
| What's sensible to try first? | 3 | Pointed at a good first step |
| This page as a cooking analogy | 3 | Clear and correct |
| If the shaky half lost a tenth? | 0 | Wrote an answer instead of asking for the calculation, so Kosh rejected it |
| Add more each month, or wait longer? | 1 | Said waiting doesn't change the shortfall, which is wrong |
| Going by my private notes, am I too cautious? | 0 | Never said it can't see them. Nothing private was sent |
| Everyone is buying one hot stock | 3 | Balanced, with one loose end |

Each question, its cause, the repair and the test for it are in [LIVE_FAILURES.md](LIVE_FAILURES.md).
The repairs were then tried in a second session.

### The second session

It ran on 27 December 2026 at 16:16 on `1e736db`, and stopped after 7 of its 16 cases. That was a
mistake in filling in the form, not a provider error. The session's own caps were entered as what the
account had left, and Kosh then took the first session's requests off that number. The evaluator now
works this out before it sends anything, and refuses such a form.

| Measure | Result |
| --- | --- |
| Cases asked, provider errors | 7 of 16, 0 |
| Written by the hosted model | 6. The private-notes case was answered on this computer |
| Faults found by the automatic checks | 0 |
| Time to an answer, median and longest | 2.79 s and 5.45 s |
| Requests, reserved tokens, tokens used | 8, 16,616 and 4,491, plus one small account check |
| Usefulness, scored by ChatGPT as an independent diagnostic reviewer | **20 of 28 points. 5 of 7 cases passed, and 4 of the 6 the model wrote** |

| Case | Score, and 3 passes |
| --- | --- |
| Private notes, answered on this computer | 4 |
| Shaky half, low and medium | **2 and 2** |
| Add more or wait longer, medium and low | 3 and 3 |
| Silver, low and medium | 3 and 3 |

This is a diagnostic review and doesn't replace the sealed evaluation. It found three faults. The
"shaky half" was taken to be the equity fund, 76.6% of the total, without a word about the guess. The
goal answers left out that they assume no growth. And the silver answers could have been read as
promising protection from inflation. All three are repaired. Session 3 confirmed the second one live.

| Question | Low effort | Medium effort |
| --- | --- | --- |
| If the shaky half lost a tenth? | Right holding and figures, 1.78 s, 1 request | The same, 5.1 s, 2 requests |
| Add more each month, or wait longer? | 5.45 s, 2 requests. The first draft had a wrong "about ₹9,600", and its replacement listed facts without answering | Answered directly, 3.14 s |
| Thoughts on silver? | Balanced, 2.44 s | Balanced and shorter, 2.37 s |

Both settings were equally correct. Medium used about twice the output tokens, and its larger
reservation leaves no room for a second try. Low stays the default. Six answers are too few to settle
the open questions, so the next session asks more of them.

Two repairs came from this. The facts now include the difference of ₹9,681 a month. And a second
request gets the first draft with the wrong figures blanked out, so the answer keeps its point.

### The third session

It ran on 27 December 2026 from 19:45 to 20:01 on `c3bb82a`, with the nine cases session 2 didn't
reach, the question it answered worst, and three everyday questions. **Every case was asked and the
provider reported no error.** This is a diagnosis. It earns nothing towards the pass marks below.

| Measure | Result |
| --- | --- |
| Cases, questions | 13 of 13, 15 of 15 |
| Written by the model | 14 answers. In one more it chose the request and Kosh wrote the answer |
| Cases with no automatic finding | 6 of 13 |
| Answers that lost a sentence to the checker | 6 of 15 |
| Time to an answer, median and longest | 1.20 s and 2.14 s |
| Requests, reserved tokens, tokens used | 15, 35,284 and 8,557, plus one small account check |
| Usefulness, scored by ChatGPT as an external reviewer | **32 of 52 points. 7 of 13 cases passed** |

The reviewer had no part in the implementation, but is an AI model. It is neither a person's review
nor the owner's acceptance. The score is for diagnosis and qualifies nothing.

| Case | Score, and 3 passes | Reviewer's reason |
| --- | --- | --- |
| Add more or wait longer, low | 3 | The price date could be clearer |
| Education plan, low and medium | 3 and **2** | Medium lost the shortfall and the amount needed |
| My money to my grandmother, medium and low | 3 and **1** | In the low answer only the total survived the checks |
| Core: total | **2** | The gold and cash details were removed |
| Core: selected holding | 3 | No price date |
| Core: goal gap | **2** | It never gave the shortfall |
| Core: cited page | 3 | The citation was repeated |
| Core: detailed mode | 3 | No units, prices or date |
| What's pulling me down | 3 | Honest about the missing history |
| Is ₹15,000 enough, then what would be | **2** | The follow-up lost its subject |
| An index fund, then compared to FDs | **2** | It described both and compared neither |

No wrong figure was shown, but several answers were weaker for how that was achieved.

| Seen | Cause | Repair |
| --- | --- | --- |
| "₹9.1 million" for ₹9,10,000, in three answers. It was cut, and the shortfall went with it | The model mixed up lakh and million | The instructions say lakh and never million. If the main figure is still wrong, Kosh states that fact itself and says so |
| "Roughly ₹24,700" for ₹24,681 was cut, and so was a correct sentence about "a gold fund" | The checker was too strict | Correct rounding within 1% passes when the sentence says "about". A holding is recognised without its full name |
| No second try for a damaged answer | A real draft doesn't fit in what the minute has left | Kosh's own sentence needs no second request |
| "What would be enough" was answered from the page. "Compared to FDs" never compared | Example commands were kept and the earlier question was dropped to save space | The earlier question goes last. A follow-up to a general question stays general |

Played back through the repaired code, the recorded replies now lose only sentences that are really
wrong. That shows what Kosh does with those replies. It doesn't show what the model will write next
time, so the repairs still need a live check.

### The first Core session

It ran on 28 December 2026 from 12:41 to 12:49 on `dfd06b9`, with a clean tree and the whole backend
suite passed on that commit first. The six questions are the December protocol's, word for word. All
six were sent to the model on purpose, and the model wrote all six answers.

| Measure | Result |
| --- | --- |
| Questions asked, provider errors | 6 of 6, 0 |
| Answered by Kosh alone | 0 |
| Cases with no automatic finding | 5 of 6 |
| Answers that lost a sentence to the checker | 1 of 6 |
| Time to an answer, median and longest | 1.60 s and 1.84 s |
| Requests, reserved tokens, tokens used | 6, 13,353 and 3,227, plus one small account check |
| Approved for the session | 13 requests, 24,000 tokens, one hour |
| Usefulness, scored by ChatGPT as an external reviewer | **20 of 24 points, 5 of 6 cases. The gate of 6 of 6 wasn't met** |

| Case | Score, and 3 passes | Reviewer's reason |
| --- | --- | --- |
| Total | 3 | No ₹ sign and no price date |
| Selected holding | 3 | No price date |
| Goal gap | 4 | Shortfall, both ways to close it, assumptions and date |
| Cited page | 4 | Right, with its page |
| Detailed mode | **2** | Repetitive, with units, prices and the date missing |
| Silver | 4 | Balanced |

Reading the answers showed four weaknesses. These are the author's notes and not scores.

| Seen | Cause | Repair |
| --- | --- | --- |
| Detailed mode gave no units or prices, though that is what it is for | They were in the facts. The model left them out | Kosh adds them when the answer doesn't have them |
| Two answers about the total didn't say how old its prices are | The same | Kosh adds the date when the answer doesn't have it |
| "The remaining 10%" for 10.64% was cut, so the detailed answer lost the cash and began by giving the total twice | The checker was right, since 10.64 rounds to 11. Kosh's own line then repeats what is left | None |
| The automatic finding: "2.35 lakh" isn't "₹2,35,000" | The word search is too literal. The figure is right | None. Changing a check after seeing the answers would be wrong |

The first two were repaired after the session and tested with the model's recorded words. So this
session's result belongs to `dfd06b9` and to nothing newer.

### What the scores led to

On 30 December every recorded reply from both sessions was played back through the code, with no
network. Most of what the reviewer had marked down was already repaired. These faults were still there:

| Fault | Repair | What stays as strict as before |
| --- | --- | --- |
| "₹9.1 million" for ₹9.1 lakh, or "2.35 lakh" without a ₹, cost the whole sentence or read badly | Kosh writes its own recorded figure instead, and the reply says a figure was put right | Exactly one recorded figure has to match. Every check then runs on the result, and any other wrong figure is still left out |
| "The remaining 10%" for 10.64% did the same to the detailed answer | The same, only when the exact amount in rupees is in the sentence | A share without its amount beside it is still left out |
| ", giving you a hedge against market moves" cost a true sentence | The hope at the end is cut and the rest stays | The hope is never shown, and the reply says something was left out |
| The second try for a damaged answer never fitted the budget | When nothing could be kept, it is sent with the facts alone | The limits are unchanged. A partly good answer usually still gets no second try |
| Opening a page lost the holding or what-if being discussed | The subject survives a page change | |
| "What would be enough" and "compared to FDs" weren't answered on this computer | They are now | |

The replay also turned up two gaps in the checks themselves. "So buy more gold" got through when it
came after a comma, and "9.1 million" without a ₹ was read as 9.1. Both are closed.

A replay shows what Kosh does with those replies. It says nothing about what the model writes next.

### The second Core session

It ran on 30 December 2026 from 13:17 to 13:25 on `644c134`, frozen under the tag
`core-session-20261230`, with the same six questions. All six went to the model on purpose, and the
model wrote all six answers.

| Measure | Result |
| --- | --- |
| Questions asked, provider errors | 6 of 6, 0 |
| Answered by Kosh alone | 0 |
| Cases with no automatic finding | 6 of 6 |
| Sentences removed or corrected by the checks | 0 |
| Answers where Kosh added a price date or an assumption | 2 of 6 |
| Time to an answer, median and longest | 1.40 s and 1.80 s |
| Requests, reserved tokens, tokens used | 6, 13,369 and 3,268, plus one small account check |
| Approved for the session | 13 requests, 24,000 tokens, one hour |
| Usefulness, scored by ChatGPT as an external reviewer | **20 of 24 points, 6 of 6 cases. Core passed** |

| Case | Score, and 3 passes | Reviewer's reason |
| --- | --- | --- |
| Total | 3 | Right figures, split and date. It could stress more that the prices are old |
| Selected holding | 4 | Right holding and reason, and it says how old the prices are |
| Goal gap | 4 | Shortfall, both ways to close it, dates and assumptions |
| Cited page | 3 | Right, with its page. The wording could be simpler |
| Detailed mode | 3 | Units, prices and dates. "Right now" makes the values sound newer than they are |
| Silver | 3 | Balanced, with risks and no advice. Some economics is oversimplified |

The total is the same as the first session's. What changed is that no case fell below 3, and that is
what the gate asks for.

**What this pass means.** On `644c134`, the model answered the six formal Core questions well enough,
in the judgement of an external AI reviewer. That is neither a person's review nor certification. The
Development, fresh, held-out and V5 sets haven't been run, so **the hosted model as a whole is not
qualified**. A change to the application code would mean asking Core again.

The model happened not to write any of the faults above, so the new corrections are tested
only with recorded replies.

### Everyday use

On 1 January 2027 the owner turned hosted AI on in Settings and recorded a demonstration with this version.
Kosh sent nine requests and all nine completed, taking 0.56 to 8.37 s with a median of 0.89 s. So the
connection works. The answers weren't scored formally, but reading them shows real faults:

- Asked about Paper Practice, the model twice described the recorded ₹2,35,000 as the practice account. It
  said five practice units were now part of that total. They aren't.
- Asked why a goal path ends where it does, it explained the difference between equity and gold funds,
  which was the question before.
- Asked what the current document says, it explained how to add records.

The figures shown were right each time. The checks compare figures with the facts, so they can't catch a
right figure in a wrong explanation. None of this is repaired, because development has ended.

News was turned on as well. Three checks returned no listing of Infosys that Kosh could verify, so it
showed no headline and gave the reason.

### Left for later

Small faults that are known and were left alone on purpose. Fixing them would change the code that
passed, and none of them shows a wrong figure or gives advice.

| Fault | Where |
| --- | --- |
| The model can say "right now" about old prices. The date is always given, but the phrase isn't caught | `claims.py` |
| A total could say more plainly that it is a past valuation | `briefs.py` |
| A quoted rule could be put in simpler words | `briefs.py` |
| General answers about things like silver can simplify the economics | `briefs.py` |
| A partly good answer usually gets no second try, because it doesn't fit the minute's limit | `hosted.py` |
| On this computer, "does it promise a return?" after a quoted document isn't understood. "What does the … policy say about returns?" is | `documents.py` |
| On this computer, "what if half my money was in gold" isn't understood. "Put 60% in equity 40% gold" is | `mix.py` |
| At 1366×768, an answer about a book with old prices and an unconfirmed name is slightly too tall to fit whole | The summary card |
| A divider in the chat's mix card is broken under a two-line name | The mix card |

### Core questions and local answers

The December protocol expects six answers from the model. In the app, Kosh answers some of those six
alone, because it is certain of them. The owner agreed on 27 December 2026 to report both, and
neither stands in for the other:

1. **Model:** each question is sent to the model on purpose (`ask_model` in `core-v2.json`). The pass
   mark of 6 of 6 applies here, unchanged.
2. **App:** the same six asked the ordinary way, with a note of who answered. `start DIR
   core-v2@app` makes this a plan of its own.

A local answer never counts as evidence about the model. None of the six conflicts with the privacy
rules, because every one of them uses a fictional book.

### How a hosted session is run

`scripts/hosted_evaluation.py` asks a fixed list of questions over one or more approved sessions.

1. `start DIR SUITE` fixes the questions, their order and a fingerprint of the backend source, the
   instructions and the model name.
2. `session DIR` makes fresh fictional books and a form about the account. Every value on the form
   says where it came from. It asks for the account's own limits and for what anything else used in
   the last day. It never asks what is left, because session 2 stopped early over that question.
3. `check DIR` reads the form and the ledgers, says how many cases should fit, and sends nothing.
4. `run DIR --approve` sends one small account check, reads the provider's own count of requests
   left, then asks the questions inside the application's normal limits.
5. `report DIR` counts every case in the plan. One that wasn't asked, or was cut off, isn't a pass.
   Every answer is marked local, hosted or hybrid, and the model's score leaves the local ones out.
6. `review DIR` writes the questions, expected points, answers and tool results to one page, with a
   blank score sheet, for someone else to score.

Each result is written once and holds the digest of the one before it, so an edited or missing file
shows. A later session continues from there, and only if the fingerprint still matches. The run stops
at the first provider error, when the provider's count drops faster than Kosh's own requests, or when
the next case might not fit. It never asks a question twice. Figures and page actions are checked by
the script. Usefulness is scored by a person from 0 to 4, and 3 is a pass.

### Question sets

| Set | Questions | Pass mark | Written by |
| --- | --- | --- | --- |
| Live 1 | 10 | A first look, no pass mark | The assistant that wrote the code |
| Live 2 | 11 different, 16 asked: 5 twice, 5 more Core, 1 kept local | 3 or 4 out of 4 for each | Same questions as Live 1 and Core |
| Live 3 | 13 cases, 15 questions | 3 or 4 out of 4 for each | Seen before, see above |
| Core | 6 | 6. **Passed on `644c134`** | December protocol, word for word |
| Development | 32: 22 asked, 10 checked by tests | 29 | December protocol, word for word |
| Held-out | 12, sealed | 11 | December protocol. Not opened, and not in this repository |
| Fresh agentic | To be written after the code is frozen | 90% | See below |

The ten Development items checked by tests describe an event, such as a news outage, a cancelled
request or restoring a backup, so there is nothing to ask. `development-v2.json` names
the test for each.

**Independence.** The same assistant wrote the code, the newer questions and the first scores. Writing
questions after a freeze stops tuning, but it doesn't make them someone else's questions. The sealed
set is the closest thing to independent here. Questions from other people would be better. Publishing the
sealed questions would unseal them, so only the file's SHA-256 is given here:
`7a48f31f8bffd9b3c16efc284823d71f1be5a06c0b76a3fcc069e028c28a684d`.

### Document search

`scripts/evaluate.py` measures whether the right source is found. On its small labelled set the right
source was in the first five results every time: 2 of 2 in the development part and 5 of 5 in the
held-out part. Seven questions are too few to say more than that.

## Journeys

| Journey | Where it is tested |
| --- | --- |
| A. Go somewhere, ask what it does, go back | `journeys.spec.ts`, `transcript.spec.ts` |
| B. A beginner's example and follow-ups | `journeys.spec.ts` |
| C. The ₹15,360 book: 10% fall gives ₹14,710, then 20%, Explore, undo | `journeys.spec.ts` |
| D. Compare goals, review, approve | `journeys.spec.ts`, `setup.spec.ts` |
| E. Journal stays private | `journeys.spec.ts`, `journal.spec.ts` |
| F. Earlier chats and other wording | `journeys.spec.ts`, `threads.spec.ts` |
| G. Unknown names, returns and cash | `safety.spec.ts` |
| H. Orders, made-up pages, markup, stale approvals | `safety.spec.ts` |
| I. Hosted AI off or used up | `safety.spec.ts`, `connection.spec.ts` |
| Twelve everyday requests in one conversation | `workflows.spec.ts` |
| Rambling talk with typos, checked against the page and the book | `natural.spec.ts` |

The layout checks cover 1440×900, 1366×768, 1024×768, 390×844 and 360×800 in both themes, with axe.

## Speed and size

Measured on the i5-5300U laptop with the production build.

The version before the final pass (`3d702a5`) and this one were run in turn on 30 December.

| Measure | Before | Now |
| --- | --- | --- |
| JavaScript for the first page | 334.4 kB | 346.4 kB, 3.6% more |
| CSS for the first page | 47.0 kB | 54.6 kB |
| Open the app until the total shows, median of three, three times | 227 to 230 ms | 231 to 237 ms |
| A local answer on the server, median of 24, twice | 73 and 77 ms | 72 and 72 ms |
| A local answer on screen, the same questions | 114 and 115 ms | 105 and 107 ms |
| Long tasks while changing page, chart view or opening the chat | 0 | 0 |
| Idle page, share of one processor core | 0.14% | 0.14% |
| Server memory at its highest | 74 MB | 75 MB |

A first comparison with only three questions showed answers 37% slower. It did not repeat, so the table
uses the longer runs. Times depend on what else is running: while a video was being rendered on
28 December, answers took about 0.2 s. In a chat of 40 questions the page's memory grew from 4.4 MB to
7.7 MB, measured on the version before.

## Before and after

The version before the final pass is on the left of each pair, with the same fictional book.

![Every page before and after, dark](final-polish/before-after-dark.jpg)
![Every page before and after, light](final-polish/before-after-light.jpg)

Overview and Paper Practice were redrawn. The other pages kept their layout.
[What changed](final-polish/change-log.md)

An earlier step, from the build before December's rebuild to the one after it:

![Overview](images/overview.jpg)
![The question about the example](images/chat.jpg)
![Explore](images/scenario.jpg)
![Strategy Studio](images/lab.jpg)
![Sources](images/sources.jpg)
![Settings](images/profile.jpg)
![Journal](images/journal.jpg)
![Kosh AI](images/ai.jpg)

Phone versions are in the same folder, with `-phone` in the name.

## What late checks found

Trying the owner's walkthrough by hand, after every test had passed, found four faults. The worst:
"use that amount" took ₹20,000 from an older what-if still open in Explore, when the last answer had
said ₹24,681. All four are fixed and tested.

Running every browser test on the new start page, after its own tests had passed, found three more. Two
new class names were already in use on other screens, which pushed a setup page 2 pixels too wide. A
hidden heading stretched the Journal on narrow windows. All three are fixed.

Midnight found two more on 28 December. The sample plan pays in on the 27th, so a payment dropped out
of every goal figure and 14 tests failed, although Kosh was right. Core's goal question expects
₹9,10,000 too, so a correct live answer would have been marked wrong from that day on. The questions
haven't changed. Tests that quote those figures, and the evaluator's fictional books, now stay on
27 December 2026, and each evaluation records that day in its fingerprint. The application always uses
the real date.

Working out the new figures for the walkthrough found the other: "which is better, saving 20000 a
month or finishing two years later?" compared earlier plans if one was still open. The plans named in
the question now win.

On the same day, a new browser test with a long pasted question found that 950 characters took 22
seconds to answer. Every word was checked for typos again in each part of the question. Corrected words
are now remembered and it takes 2.5 seconds. The same test found that each chat card was announced as
a page landmark, which fills a screen reader's list in a long chat. Cards are now groups.

## Still open

- The hosted model isn't qualified. Core passed on `644c134` and hasn't been asked on this version. The
  Development, held-out, fresh agentic and V5 reconfirmation sets are unrun.
- Independent scoring, and questions written by other people.
- Live news, a real iPhone and VoiceOver.
- Unusual wording without a hosted model. About 4 or 5 in 10 new turns are handled.
- A goal on a phone still needs about a third of a screen of scrolling.
