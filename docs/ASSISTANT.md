# Assistant architecture

27 December 2026. Paths are relative to the repository root.

## One question, start to finish

```text
React store ── question, page, selection, open what-if, thread, book revision
   │
FastAPI /api/companion/ask ── checks origin, book, thread, revision, scope
   │
Planner ── 1. frames      words, amounts, dates, what "that" refers to
   │       2. a document named in the question, quoted with its page
   │       3. hosted model   only when the owner turned it on, only for a fictional book
   │       4. closest known question, by meaning
   │       5. an honest reply with choices
Toolbox ── typed, checked calls into the Decimal services
   │
Event stream ── progress, cards, requested actions, saved answer
   │
React store ── checks each action, performs it, waits until it is visible, then says so
```

`backend/kosh/agent/` holds all of it. The planner is `planner.py`, with the subjects split into
`everyday.py`, `mix.py`, `studio.py` and `practice.py`. Follow-ups live in `thread.py`, short general
answers in `asides.py` and kinds of investment in `kinds.py`. The hosted model has `briefs.py` for what it is
told, `hosted.py` for the exchange and `claims.py` for checking what it says.

## Understanding a question

**Frames.** `language.py` corrects typos against a closed vocabulary and pulls out percentages,
amounts and dates. A frame is a function that recognises one kind of question from those parts and
returns `None` otherwise. The order is fixed in `Planner.FRAMES`: refusals and undo come early,
general explanations last. A `Focus` saved with each answer says what "that", "the other one" or
"500 more" refers to.

**Meaning.** Frames miss wording nobody thought of. `meaning.py` turns words into directions with a
3.5 MB table, and `closest.py` compares the question with about 700 phrases in `phrases.toml`. The
amounts, dates and holdings in the question are carried over, and a match that would ignore one of
them is not allowed. A clear match is answered, starting with "I took that as …". A weaker one is
offered as buttons. Words about buying or selling can only reach an answer about trading.

The table comes from `minishlab/potion-base-4M` (MIT). It is a lookup and some multiplication in
plain Python, about 8 ms a question. No model runs.

**Which holding is meant.** `pointing.py` keeps a name apart from a description. "Gold" or "my biggest
one" settles it. "The shaky half" doesn't, so the answer opens with "If by … you mean …", gives the
holding's real share when that contradicts the description, and offers the others as buttons. A
fraction that fits nothing gets a question back. Nothing guessed is stated as a fact. The hosted
model goes through the same check: it copies the person's own words, and Kosh decides whether they
name a holding.

**Keeping the thread.** `journey.py` answers requests that only make sense after another one: "show
me", "compare it with …", "explain this chart", "sum up what we learned". It works from the last
what-if and the open page. A request with two parts is refused if only one of them can be done.
Opening a page doesn't end the subject, so "make it 30%" still works after "open sources".
`thread.py` keeps an earlier fall when the next question starts with "also". `origins.py` answers
questions about the last answer itself: where a price came from, and what it assumes.

**Documents.** `documents.py` finds a saved document by the words of its title, picks the sentences
that use the question's words, and quotes them with the page, edition and date. "Which edition?"
afterwards goes back to the same document.

**Hosted model.** With a model at hand, the frames answer only when they are sure: every word was
understood, or the reply is a refusal, a greeting or the like (`Planner.sure`). The model reads
everything else. See below.

## Tools

The planner and the hosted model use the same `Toolbox.call()`. Arguments are Pydantic models.
Amounts are `Decimal` and cross the API as strings.

| Tool | Limit |
| --- | --- |
| `get_workspace_context`, `get_portfolio_summary`, `list_holdings`, `find_holding`, `get_performance`, `get_goal` | Read only. An unverified name stays an identifier |
| `explain_feature`, `show_example` | Needs no records |
| `simulate_market_shock`, `compare_allocation`, `simulate_goal_path`, `reach_goal` | Calculates and saves nothing |
| Strategy test reads | Existing results only. The assistant can't start a run |
| Practice reads, `draft_order` | Costs an order and fills in the form. Can't place it |
| `search_evidence` | FTS5 over local documents, exact quotes |
| `navigate`, `focus_element`, `select_view`, `show_scenario` | Names from a fixed registry |
| `draft_goal`, `draft_records`, `draft_test` | Fills in a form for the person to review |

There is no tool for the Journal, files, SQL, a web address or an order.

A proposed goal carries the book revision it was made from. If the book has changed, approval fails.
There is no separate time limit on a proposal.

## Actions on the page

The server never says a page was opened. It sends a request such as `navigate: lab`. The browser
checks the name against its own registry, waits until the saved answer lists the same request, does
it, and waits for the page or control to be visible. Only then does the transcript say "Opened
Strategy Studio". If the person has moved on or pressed Stop, the request is skipped.

A reply loaded from history never moves the page.

## Hosted model

There are two ways to use it, and they share one key and one transport but never an approval.

**Everyday use.** The owner turns it on once in Settings. `permission.py` keeps that in a private file
beside the key, tied to the digest of the key file. `standing.py` checks it again before every request,
writes each request down first, and keeps to the limits below. It works only in the fictional sample
book. It survives a restart or a reset book, and withdrawing it counts at once in every open copy.

**A formal session.** `scripts/hosted_evaluation.py` still needs a dated account form, named books, an
end time and an approval for each run (`iq_quota.py`). While one is open, everyday use waits. Each side
counts the other's requests.

`connections.py` holds the one description of the connection that the chat and Settings both show.
[How that works](final-polish/provider-status.md).

The model's job is to understand the person. Kosh keeps the figures. `briefs.py` sorts a question
into one of three kinds before anything is sent, and each kind has its own short instructions.

| Kind | When | What is sent | What comes back |
| --- | --- | --- | --- |
| Calculate | It gives a size: "if it lost a tenth" | The question, holding names and shares, a strict schema | Four typed fields: the change, the target, the size, explain or not |
| General | It is about investing, with nothing of the person's in it | The question | Three to six balanced sentences |
| Open | Anything else | The question, page, checked facts, one tool | Sentences, or one request for Kosh |

**Calculate.** The schema has no field for prose, so the model can't answer with its own sum. Kosh
checks that the target is a real holding and that the size was in the question or the turn before. It
then words the request itself, such as "What if Sample gold fund fell by 10%?", and the planner
carries it out as if the person had typed it. If anything doesn't hold up, Kosh asks what should
change and offers examples. Groq doesn't allow a strict schema and tools in the same request, and
answers a forced tool call with an error if the model declines. That is why sized questions get a
schema and open ones get a tool.

**Open.** The tool is `kosh(request, then)`, with a list of request forms that Kosh is tested to
answer. With `then=explain`, the result goes back as a `function_call_output` under the call's own
identifier and the model explains it. If the model writes sentences and one fails a check, the second
request asks again, with what could be kept if it fits. In practice it fits only when nothing could.

**Checks.** `claims.py` reads the text sentence by sentence and compares it with the facts sent:

- figures, percentages, fractions, "three out of four", and month and year
- which holding a figure belongs to, and which of two is larger
- a rise described as a fall, or the reverse
- a short list of conclusions that contradict the plan, such as "waiting doesn't change the gap"
- the total called "invested", which is wrong because it includes cash
- links, other currencies, advice, promises, and claims of having done something or read the Journal
- a known figure used for the wrong thing: a month for a year, or a shortfall for a surplus

Three slips are put right before the checks run: a lakh called a million, an amount with no ₹, and a
share cut to a whole number the wrong way beside its exact amount. Kosh writes in its own recorded
figure, only if exactly one fits, and then checks the sentence like any other. If a true sentence
ends in a hope, such as ", giving you a hedge", only that ending goes. The reply says when a figure's
value was changed or something was cut.

A sentence that fails is left out, along with one that points back at it, and the reply says so. **The
checks can't tell whether an explanation in ordinary words is right.** Results with figures are
therefore shown as cards built from Kosh's own calculation.

Some things are never left to the model. If the answer doesn't say what a goal figure assumes, how old
the prices behind a total are, or, in detailed mode, the units and prices, Kosh adds that itself.

The reply shows "Read as …" whenever the model rewrote the question, so a misreading is visible. If
the model chose a size nobody gave, the reply says so. A new subject drops the last one from the
request. A short follow-up keeps it.

Limits, none of which the model can change:

- 30 requests and 48,000 reserved tokens an hour or a session, two requests and 4,000 tokens in any minute, 20
  requests a day for one book. A question reserves up to 2,540 for its first request and what is left
  of the 4,000 for the second. That allows one open question a minute, and the chat shows when the
  next one can go.
- No retries, no other model, no paid fallback. A provider error is shown as what it is.
- Results from Strategy Studio, Paper Practice and the Journal stay here, even with the hosted model on.
- Everyday use never sends a document's text. A formal session can, if its approval names the document's
  digest.
- Nothing asks the provider to store a conversation, and its private reasoning is never read or shown.

What went wrong in the first live session, and the repair for each question, is in
[LIVE_FAILURES.md](LIVE_FAILURES.md).

## Threat model

| Risk | What stops it | Test |
| --- | --- | --- |
| A reply asks for a page, link or script that isn't Kosh's | Closed registry on both sides, no selector or address field | `safety.spec.ts`, `stream.spec.ts` |
| HTML in a holding name or an answer | React text only, CSP `default-src 'self'` | `safety.spec.ts`, `sources.spec.ts` |
| Instructions inside a document | Documents are quoted as text. They can't call a tool | `test_agent_conversations.py`, document case |
| A private document reaching the provider | Its digest has to be in the session's approval | `test_agent_hosted.py`, document cases |
| Journal text reaching the assistant | The assistant's state is built without it | Every scripted question checks for a planted secret |
| Another site writing to the local server | Host and Origin checks, and a required header | 403 for each, checked on a clean copy |
| Another book's thread, holding or answer | Ownership checks before anything is read | `backend/tests`, foreign ID cases |
| A stale approval | Expected revision, checked in the same transaction | `safety.spec.ts` |
| A late action after Stop | One run at a time, cancelled runs can't write | `transcript.spec.ts` |
| Overspending a provider allowance | Reservation before sending, shared by every tab, book and session | `test_standing.py`, `test_iq_quota.py` |
| A lasting permission used for something else | Tied to one key file, the sample book and the free plan's limits, read again before each send | `test_standing.py` |
| A tampered word table | The builder checks the source hash. The table holds numbers only | `scripts/word_vectors.py` |

Kosh serves one person on one computer. It has no login and must not be exposed to a network.

## What was not chosen

A running local model needs more memory than this laptop has. A larger set of word rules was tried
first and did poorly on unseen wording (figures in
[EVALUATION.md](EVALUATION.md)), which is why the meaning search was added. An agent
framework would have needed the reservation, cancellation and ownership checks wrapped again.

## Known debt

`assistant_runtime.py` and much of `companion_assistant.py` come from the December version. They
still answer questions about one selected test, article or past what-if. The Ollama adapter behind them is not
used by the interface any more. Replacing that path needs its own regression pass.
