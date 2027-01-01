# Architecture

How Kosh stores, protects and recovers a book. The assistant has its own page,
[ASSISTANT.md](ASSISTANT.md). The interface is in [DESIGN.md](DESIGN.md), the import formats in
[DATA_CONTRACT.md](DATA_CONTRACT.md) and the formulas in [CALCULATIONS.md](CALCULATIONS.md).

## The parts

```text
React and TypeScript, built with Vite
   │  HTTP on this computer only; types generated from the API
FastAPI routes ── checks host, origin, book and revision
   │
DeskService, CompanionService, PaperService, Library ── one short SQLite transaction per change
   │
Decimal calculations                 Optional connections, off by default
ledger, goals, portfolio_lab         Groq, SEC, GDELT, Marketaux
paper_risk, period_return
```

`frontend/src/main.tsx` loads `app/App.tsx`. `scripts/contracts.py` generates
`frontend/openapi.json` and `frontend/src/schema.d.ts` from the Pydantic models, and CI fails if
they differ. Money crosses the API as decimal strings. The browser formats them and draws charts.
It never works out a balance.

The calculation modules import no HTTP, database or model code, so each can be tested with plain
inputs. `common.py` holds the shared rules for parsing decimals, rounding and adding months.

## What each record may do

| Record | Rule |
| --- | --- |
| Observation | Keeps its source, dates, original ID and hash. A snapshot of balances never creates trades |
| Portfolio | Worked out from accepted observations. A missing price, cost or cash balance stays missing |
| Goal | A person approves a version. Approval also sets aside the money assigned to it |
| Memory | Used only after the person confirms it. A proposal has no effect |
| What-if or strategy test | Saved as hypothetical. It can't change a goal or a balance |
| Practice account | Separate pretend money, separate ledger |
| Document or article | Quoted as text with its edition and page. It can't add a tool or approve anything |
| Assistant answer | An explanation with the versions it was made from |

## Storage

Each book is one SQLite file in WAL mode with foreign keys on and `synchronous=FULL`. Migrations are
numbered and only add. Writers use short `BEGIN IMMEDIATE` transactions, and nothing slow, such as
reading a PDF or waiting for a model, happens inside one.

A write names the revision it was prepared from. If the book has moved on, it is refused. Triggers
stop observations, approvals and practice fills from being edited afterwards.

A practice order is saved before it is sent to the pretend broker. If the reply is lost, Kosh asks
again with the same ID, so a repeat can't fill twice. The learned
downside model failed its [calibration check](CALCULATIONS.md#downside-estimate-switched-off), so it
stays switched off.

## Backup and restore

`scripts/backup.py` uses SQLite's backup API and copies the original files too. The destination must
be new and outside the book. `scripts/restore.py` writes to a new directory and needs the latest
erasure records, which are kept outside every backup. Without them it refuses, because an old backup
could bring back something the person deleted. A backup made before a deletion still holds that data.

## Documents and search

Text, Markdown, HTML, DOCX and PDFs with real text can be added. Scans can't. Extraction runs with
time and memory limits. A document never changes a balance.

Search is SQLite FTS5 with BM25. Book, date, edition and deletion filters apply before anything is
ranked. Each result carries the exact place it came from, and its hash is checked again when it is
quoted. That proves where a sentence came from. It doesn't prove that the sentence supports a claim.
There is no vector search, because no measurement showed a need for it.

A document counts as available from the day it was added to this book, even if it claims an earlier
date, so a question about the past can't quote something that wasn't here yet.

## News

SEC covers filing data for Infosys only. GDELT gives leads, which are not treated as confirmed.
Marketaux gives publisher links. All three are off until configured. The person turns news on once and
starts each check. A request holds public names, never balances. An old result, an empty one and a failed one are
shown differently.

## Local security

- The launcher listens on loopback only. The API checks Host, Origin and a header on every write.
- CSP, `no-store`, `no-referrer` and `nosniff` are set. Validation errors don't repeat what was sent.
- Every tool, conversation, source and practice order checks that it belongs to the open book.
- [MCP](MCP.md) runs over stdio, for one book, with seven read-only tools.
- Keys, books, uploads and backups are git-ignored. Logs leave out question text.

This protects one person's account on one computer. There is no login, so it must not be put on a
network.

## Checking a revision

`scripts/verify.sh` runs every check with all connections off. `scripts/fresh_checkout.py` clones the
current commit, installs from the lock files without any `KOSH_*` setting, and runs it.
