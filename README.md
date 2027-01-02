# Kosh

Kosh is a local workspace for understanding your investments. You record what you own, and it shows where the money sits, tries changes on it without saving them, and compares a trading rule with simply holding. An assistant beside the page can answer, calculate and open the right place for you.

It is for learning. It gives no investment advice and never places a real order.

![Overview with the assistant working out a 10% fall in a fictional book](docs/guide/overview.png)

## Videos

| Video | Link |
| --- | --- |
| Overview, under 2 minutes | [Watch on Google Drive](https://drive.google.com/file/d/17YL0RxsaAsXaES17KrtCULujuCGT_ycl/view) |
| Technical walkthrough, about 6½ minutes | [Watch on Google Drive](https://drive.google.com/file/d/10HC84rG3WRVBCygoMFpReqZ5fggP9cFa/view) |

There is also a [Kosh case study](https://afnanadil.framer.website/work/kosh) in [my portfolio](https://afnanadil.framer.website/).

## What it's built with

| Part | Technology |
| --- | --- |
| Interface | React 19, TypeScript, Vite, plain CSS and SVG charts |
| Server | Python 3.13, FastAPI, Pydantic, SQLite with FTS5 search, `Decimal` for money |
| Assistant | Local rules and word vectors, and an optional hosted model (`openai/gpt-oss-120b` on Groq) |
| Other tools | A read-only MCP server over standard input |
| Checks | pytest, Playwright with axe, Ruff, mypy in strict mode, ESLint, GitHub Actions |

## Run Kosh without an API key

From the root of a fresh checkout on Linux, use [uv](https://docs.astral.sh/uv/), Node 22 (22.12+), and npm. The repository pins managed CPython 3.13.18 and locks Python and frontend dependencies. For text-based PDF extraction, also install Poppler (`pdftotext`) and util-linux (`prlimit`).

```bash
uv sync --frozen --extra mcp --managed-python
npm ci --ignore-scripts --prefix frontend
npm run build --prefix frontend
KOSH_OFFLINE=1 ./scripts/serve.sh --data .local/my-kosh-book --port 8870
```

Open **http://127.0.0.1:8870/**. For the quickest tour, choose the fictional sample in setup. You can also start with an empty book or review your own dated investment and cash records. A goal is optional. The same data directory reopens the same book. Stop the server with Ctrl-C.

For a ready-to-explore fictional book with an approved education goal, seed a **new** directory and use the same launcher.

```bash
.venv/bin/python scripts/seed_companion_review.py .local/kosh-demo
KOSH_OFFLINE=1 ./scripts/serve.sh --data .local/kosh-demo --port 8870
```

## What you can do

- **Overview** shows the total with its date, the mix, and your goal. Missing prices and cash stay missing. They are never counted as zero.
- **Explore** tries a price change, a different mix, or another path to the goal. The page and the assistant share one preview, and nothing is saved until you review it.
- **Strategy Studio** replays a rule on past prices beside buying and holding, with the same dates and costs. The sample's prices are made up, and the page says so.
- **Paper Practice** lets you place orders with pretend money, including ones that fill halfway or go wrong.
- **Journal** keeps your decisions. The assistant can open the page but can't read it.
- **Sources** takes typed balances or a CSV, checks them, and adds them only when you say so. It also searches your own documents and quotes them exactly.

Broker logins, broker PDF statements, foreign currency and scanned documents are not supported. Real investments need a valid Indian ISIN with the prefix `ISIN:`. The CSV template is in Sources.

![A goal what-if in Explore, next to the same result in the chat](docs/guide/goal.png)

## The assistant

It opens pages, points at controls, looks up your records, works out what-ifs, and follows up on "make it 20%", "what does that mean?" or "undo that". Ask about a saved document by its title and it quotes the page.

It has two ways to understand you:

- **On this computer.** Rules and a small word table handle known questions, typos included. This needs no account. It is not a general chatbot: in the last three sets of everyday conversations it had never seen, it dealt with 21 of 49, 29 of 56 and 21 of 53 turns.
- **Hosted model, optional.** For open questions, `openai/gpt-oss-120b` on Groq works out what you mean. It then writes a few sentences from checked facts, or hands Kosh one clear request to carry out. A question with a size in it, such as "if gold lost a tenth", always comes back as fields that Kosh calculates. It works only after you turn it on in Settings, and only in the fictional sample book. The first live session scored 4 of 10. [Each fault was traced and repaired](docs/LIVE_FAILURES.md). An external AI reviewer then passed 5 of 7 cases in a second session, 7 of 13 in a third, and 5 of the 6 formal Core questions, where 6 are needed. After more repairs, all six passed on 30 December, scored by the same reviewer. That was an earlier version of Kosh (`644c134`). This one changed how the connection works, so it needs its own run. The larger question sets haven't been run either. Treat this mode as a demonstration.

Either way, Python does the arithmetic. The model never supplies a figure, and a sentence with a number that isn't in the facts is left out. If it only calls a lakh a million, or slips in one of two similar ways, Kosh puts its own figure back. The chat says which one answered.

## How it works

```mermaid
flowchart LR
    UI["React and TypeScript"] -->|question, page, open what-if| API["FastAPI, local only"]
    API --> Planner["Planner<br/>frames, documents, closest meaning"]
    Planner --> Tools["Typed tools"]
    Tools --> Money["Decimal calculations"]
    Tools --> Docs["SQLite FTS5 search"]
    Money --> Book["One SQLite file per book"]
    Docs --> Book
    Planner -. "open question, turned on in Settings, fictional book" .-> Groq["Hosted model"]
    Groq -. "one clear request, or a few sentences to check" .-> Planner
    API -->|events, cards, requested actions| UI
    MCP["MCP, read only"] --> Money
```

Python does all the money arithmetic with `Decimal`. The browser only displays it. When the assistant wants to open a page it sends a request, and the browser checks it, does it, and confirms that the page is really showing. The TypeScript types are generated from the API, so the two can't drift apart quietly.

More detail: [assistant architecture](docs/ASSISTANT.md), [design and interactions](docs/DESIGN.md), [storage and recovery](docs/ARCHITECTURE.md), [calculations](docs/CALCULATIONS.md).

## Privacy

The launcher listens only on this computer and keeps data in the book's folder. It checks the host, the request's origin and a header on writes. Treat a book, its exports and its backups as private files under your account. Hosting Kosh for others is outside this release.

## Optional connections

Kosh works without either. Settings shows the real state of both, with the reason and the next step. A key is never typed into a page. Nothing is checked or sent when Kosh starts.

Put each credential in a folder that only you can read (`chmod 700`, files `600`), then tell Kosh where they are in `.local/connections.json`, also `600`:

```json
{ "version": 1, "ai_profile": "/path/to/groq-profile", "news_profile": "/path/to/marketaux-profile" }
```

The file holds paths and your choices, never a key. It sits outside every book, so resetting one doesn't lose it. `KOSH_CONNECTIONS` points somewhere else, and `KOSH_OFFLINE=1` turns both connections off whatever the file says.

**Groq.** The folder holds `free.env` with `GROQ_API_KEY` and [these settings](docs/decisions/checked-assistant-and-projections.md#optional-groq-session). Start Kosh without `KOSH_OFFLINE=1`, open **Settings** and press **Turn on hosted AI**. You confirm once that the plan is free with billing off, that zero data retention is on, and that questions from the fictional sample book may be sent. It stays on over restarts, ports and reset books until you press **Withdraw permission**. **Local only** pauses it without withdrawing.

It works only in the fictional sample book. A book of your own, Journal entries and documents are never sent. Kosh keeps to two requests and 4,000 reserved tokens a minute, which means about one open question a minute. It also stops at 30 requests an hour, 20 a day for one book, and the account's own daily limit. An error starts a pause, and Kosh never repeats the question by itself. There is no other model and no paid fallback. A refused key, a changed key, or limits above the free plan's switch it off until you turn it on again.

**Marketaux.** The folder holds the file `token`. Press **Turn on news** in the same way, once. Kosh sends at most 12 requests a day, and only when you press the button to check. News works only for companies whose listing has been checked by hand, which today means Infosys. It sends the public listing, never your holdings or amounts. The sample's funds are made up, so they have no news, and Research says so. It can still look up Infosys as a separate, real company.

A formal evaluation of the model doesn't use this permission. Each one still needs its own approval, form and time limit, and has the key to itself while it runs.

**Live news hasn't shown a headline yet.** Three checks on 1 January 2027 returned no listing of Infosys that Kosh could verify, so it showed no news and said why. The feature is tested only with made-up replies.

[Why the connections used to look switched off](docs/final-polish/provider-status.md)

## Verify and recover

```bash
./scripts/verify.sh
# Focused contract and MCP checks
.venv/bin/python scripts/contracts.py --check
uv run --frozen --extra mcp pytest -q backend/tests/test_mcp.py
```

The verification script checks locks, Ruff, mypy, pytest, generated contracts, frontend formatting and types, build, deterministic evaluation, and product browser journeys. The production dependency audit queries the package registry. Provider keys are unnecessary. For the default Chromium journey, install local Google Chrome or set `KOSH_BROWSER` to its executable. An installed Playwright WebKit can be selected with `KOSH_BROWSER_ENGINE=webkit npm run test:product --prefix frontend`.

The browser tests also run in Firefox with `KOSH_BROWSER_ENGINE=firefox`. To check the assistant alone, run `.venv/bin/python scripts/evaluate_assistant.py development-v1`.

Results, measurements and what is still unproven are in [the evaluation record](docs/EVALUATION.md).

Back up a book before opening it with a new revision. [Backup and restore commands](docs/decisions/checked-assistant-and-projections.md#local-recovery) cover consistent backup, a disposable restore, and the external erasure journals.

## Known limits

- It is for one person on one computer. There are no accounts, and it isn't meant to be hosted.
- Without the hosted model, the assistant misses about half of freely worded questions. It then offers questions it can answer.
- The hosted model isn't qualified on this version. In its first everyday use it mixed up practice money with recorded money and misread two other questions. [What happened](docs/EVALUATION.md#everyday-use)
- News covers Infosys only, and no live headline has been shown.
- Strategy results in the sample use made-up prices and say nothing about real markets.
- It hasn't been tested on a real iPhone or with a person using a screen reader.

## Three-minute tour

Use the seeded fictional book.

1. In **Overview**, press Ctrl K and type "what if my largest investment fell by 10%?". Move the slider in the answer, then type "show it in explore".
2. Type "now compare it with a 25% fall" and open either one in Explore from the answer.
3. Type "what if I invested 5,000 more each month?". It shows your saved plan and this one side by side, with how far short each ends.
4. Type "take me to the stratergy studio", spelling included. Run the comparison and ask "why did the rule win?".

![Strategy Studio comparing a rule with holding on made-up prices](docs/guide/strategy.png)

Third-party parts and their licences are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

[License](LICENSE)
