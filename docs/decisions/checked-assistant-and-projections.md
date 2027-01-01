# Keep financial calculations and assistant views in the local application

**Date** 20 December 2026

SQLite stores one local book's dated observations, source editions, reviewed goals and saved results. Book writes use transactions and revision checks so a preview has to be accepted against the current state. FTS5 with BM25 searches indexed source editions under book and date filters. This keeps retrieval local, makes exact citations reproducible, and fits the single-operator deployment without a separate database or index service. Lexical retrieval can miss paraphrases. A separate database is worth reconsidering if concurrent operators become a supported use case, and dense retrieval would require measured evidence that it improves coverage.

Python `Decimal` keeps INR amounts, assigned holdings, and projections consistent across the service and its clients. [Companion finance](../../backend/kosh/companion_finance.py) calculates the same goal and allocation values for the workspace and Ask. `r = (1 + R/100)^(1/12) − 1` converts the assumed annual rate `R` to a monthly rate. The balance grows by `1 + r` before each contribution. The model applies whole months and carries the latest value to a deadline inside a month. Taxes, inflation and fees are outside this goal projection. Allocation distributes rounding residuals by largest remainder so proposed values total the observed amount. [Period return](../../backend/kosh/period_return.py) links return factors using reconciled paise closes and external flows. [Strategy simulation](../../backend/kosh/portfolio_lab.py) uses frozen daily opens and closes, declared fees and slippage, and a benchmark under the same cost rules. Paper accounts follow their own simulated ledger.

## Checked answers and views

[The companion route](../../backend/kosh/companion_assistant.py) resolves the current book and selected context once for Quick Ask and Kosh AI. Public workflow questions can use the local guide before opening financial context. Financial questions use approved reads or explicit hypothetical actions, such as running the bounded sample comparison in a fictional book. [AssistantRuntime](../../backend/kosh/assistant_runtime.py) owns that catalogue. A `ToolRead` carries dated figures and source spans with references. The runtime validates model drafts against those results. Exact citation identity and numerical validation are mechanical checks. Semantic support still requires independent review.

[The view catalogue](../../backend/kosh/assistant_views.py) derives the discriminated `portfolio`, `goal` and `strategy` variants from checked server results. Views carry a book, turn, revision, date and result identity. Tool receipts record checked, limited or cached status. The interface renders those types. This keeps interpretation separate from state changes and provides one path for scope, cancellation, and reuse of the same calculations.

The ask endpoint can stream newline-delimited JSON. `AskEvent` describes acceptance, activity and terminal results. After interruption the client checks the saved terminal result by request ID and matches its digest to the original payload before displaying it. Cancelling a request can stop unsent work. A sent provider request can still be received and charged. [HTTP contract](../../frontend/openapi.json)

## Optional Groq session

Everyday use needs only the private `free.env` described here and one confirmation in Settings, kept by [permission.py](../../backend/kosh/permission.py) and enforced by [standing.py](../../backend/kosh/standing.py). The rest of this section is for a formal or bounded session, which never uses that confirmation.

For an explicitly approved interactive development session, the operator supplies a private `free.env` adjacent to the primary `account.json`, verified organization and project evidence, and an expiring `run.json` scoped to the seeded fictional book. The private environment file holds `GROQ_API_KEY`, `KOSH_FREE_MODEL_ENABLED=1`, `KOSH_FREE_MODEL_PLAN=free-no-billing`, `KOSH_FREE_MODEL_CONSENT=synthetic-only`, and `KOSH_OLLAMA_ENABLED=0`. Keep those files owner-only and outside source, the browser and book backups. An operator must verify Free/no-billing, model access, inference zero data retention, both scopes' limits, and competing usage with the provider. The credential itself supplies no proof.

`scripts/live_demo.py` does all of this for a demonstration. `prepare DIR --profile PROFILE` makes the fictional book and an account form, and sends nothing. After the form is filled in and the session is approved, `open DIR --approve` sends one account check and serves the book for up to an hour.

To do it by hand, with the **approved** run ID, file, profile and pre-seeded book paths provided by the operator, the development launcher is:

```bash
KOSH_OFFLINE=0 KOSH_SYNTHETIC_WALKTHROUGH_RUN="$APPROVED_RUN_ID" \
  ./scripts/serve.sh --port 8870 --data "$APPROVED_SAMPLE_BOOK" \
  --groq-profile "$APPROVED_GROQ_PROFILE" --iq-development-run "$APPROVED_RUN_FILE" \
  --iq-stage development
```

This selects Groq Free `openai/gpt-oss-120b`. Each dispatch requires current authorization and a matching fixture. The shared account ledger reserves calls and tokens before dispatch. Observed limits can reduce the configured ceilings of two requests and 4,000 reserved tokens per rolling minute, with 30 calls and 48,000 reserved tokens per session. The application also checks its book and stage allowances. Uncertain sends remain charged. An approved walkthrough uses its session consent. When Ask requests per-turn consent, it binds approval to the exact question and context. The status panel reports the effective mode and local fallback when admission fails. The challenger is evaluation-only. A separately authorized backup can be selected before dispatch if the verified primary model window cannot fit the turn. [Provider configuration](../../backend/kosh/provider_config.py) · [Admission and accounting](../../backend/kosh/iq_quota.py)

## Optional Marketaux refresh

An approved operator uses a canonical absolute `KOSH_MARKETAUX_PROFILE` directory with mode `0700` and private `token` and `account.json` files with mode `0600`. The same profile and ledger serve the browser and CLI. Supply the actual signed-in Free account evidence to the [account contract](../../backend/kosh/news_budget.py). It requires:

- `issuer` set to `ISIN:INE009A01021`, `plan` to `free-no-billing`, and `endpoints` to `["entity/search","news/all"]`.
- `rights` set to `private-attributed-display-and-cache` and `exclusive_use` true, with signed-in access and those rights actually confirmed.
- Timezone-aware `verified_at`, `expires_at`, and `reset_at` in a verified window of at most 24 hours, with expiry no later than reset. Set actual `daily_limit` (at most 25), `remaining`, `authorized_refreshes`, and `retention_seconds` within the approved rights. Scheduling defaults to off and requires separate approval.

The folder can be named once in `.local/connections.json` as `news_profile`. “Turn on news” in the browser then records the owner's lasting permission in `permission.json`, which allows 12 requests in Kosh's own day and needs no `account.json`. The dated file remains for an operator's single check. Setting `KOSH_NEWS_ENABLED=1` and `KOSH_MARKETAUX_PROFILE` in the backend shell still works and comes first. The browser asks again before each check. The CLI consumes the same allowance.

```bash
KOSH_OFFLINE=0 KOSH_NEWS_ENABLED=1 KOSH_MARKETAUX_PROFILE="$APPROVED_NEWS_PROFILE" \
  PYTHONPATH=backend .venv/bin/python scripts/probe_marketaux.py --confirm-infosys
```

The adapter reserves up to two requests for a fresh check and validates the public `INFY.NS` and `INFY.BO` listings before requesting articles. Fresh permitted metadata can be reused for up to 15 minutes. Book starts are capped at two per UTC day. Snapshots stay outside books with their own expiry. Private display rights do not extend to redistribution. The separately configured SEC and GDELT paths have their own source disclosures.

## Read-only MCP over stdio

The optional locked `mcp` extra includes the Python SDK. The host starts `python -m kosh.mcp_server --config PATH` with `PYTHONPATH` pointing to this checkout's `backend` and the private `KOSH_MCP_TOKEN` in the child environment. The mode-`0600` JSON config contains exactly `data` (absolute initialized book directory), `book_id`, and `token_sha256`. The adapter checks the book again on each call. JSON-RPC travels via stdin/stdout. Use `tools/list` for the live input schemas and `tools/call` to read data. [Host provisioning and launch](../MCP.md)

| Tool | Arguments | Result |
| --- | --- | --- |
| `portfolio_summary` | None | As-of date, sample flag, equity, known subtotal, cash, unknowns, allocation and holding count |
| `holding` | `instrument` | As-of date and the observed holding for that stable instrument identity |
| `goal` | None | As-of date, active approved goal and deterministic calculation, with nulls when there is no active goal |
| `saved_scenario` | `identity` | One saved hypothetical scenario |
| `experiment` | `identity` | One saved strategy comparison |
| `search_evidence` | `query` (2–600 characters), `as_of` (ISO date), optional integer `limit` (1–6, default 4) | Dated citations and support gaps |
| `paper_history` | `account_id` | Paper mode, simulated account and up to 20 recent orders |

Identity arguments are strings of 1–100 characters. Each result is capped at 48,000 bytes and an oversized result returns an error. This surface exposes one book without writes or public HTTP transport. Exercise the real SDK against a disposable fictional book with `uv run --frozen --extra mcp pytest -q backend/tests/test_mcp.py`.

## Subject changes and follow-ups

Recorded 26 December 2026.

- A question that names exactly one of portfolio, goal or strategy replaces a selection left by an earlier topic (`changes_subject`). Words such as "this" and "that" keep the earlier subject. The old selection must still belong to the open book, or the request is refused.
- Without a model, a request to explain the previous answer more simply repeats that answer's checked read with plainer wording (`plain_replay`). It adds no figures. If the user has since selected something else, Kosh asks what they mean.
- Questions about who can reach the Journal get one fixed answer. The assistant's book state always has an empty journal, and `test_topic_changes.py` checks this.

Matching is by pattern and stays local. Unlisted wording can still fall through to a clarification.

## Local recovery

```bash
.venv/bin/python scripts/backup.py --data BOOK --destination NEW_PRIVATE_BACKUP
.venv/bin/python scripts/restore.py --backup PRIVATE_BACKUP --destination NEW_BOOK \
  --policy LATEST_MEMORY_POLICY --document-policy LATEST_DOCUMENT_POLICY
```

The backup uses SQLite's consistent backup API and retains source evidence. Keep the current external memory and document erasure journals outside older backups. Restore applies current policy before querying restored data and fails when required policy is missing. `LATEST_MEMORY_POLICY` is `.kosh-erasure/<book-id>` beside the book. A book that never deleted anything has no such directory; use `--nothing-was-deleted` for it. Verify recovery in a disposable directory before relying on a backup.

## Toolchain

Frontend build tooling is locked to Vite 7.3.8 and typescript-eslint 8.76.0. This update leaves the frontend production dependencies unchanged. The [local release decision](local-release-boundaries.md) records the existing storage, transport and research boundaries.
