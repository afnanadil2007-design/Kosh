# Versioned data contracts

## Strategy and paper contracts

OpenAPI now includes composition, reviewed checkpoints, approved activity, deterministic preview, closed strategy drafts, documents/editions, exact-span citations, lexical search, six typed tools and immutable research answers. Migration 3 adds only local research/review tables. Source offsets are Unicode code points, not UTF-8 byte or JavaScript UTF-16 indices.


All fixtures are authored synthetic examples, not brokerage statements or market data. INR is the only currency. Inputs use finite decimal strings with at most eight fractional places and magnitude at most 10^12; commas, NaN and infinity refuse. Dates are exact `YYYY-MM-DD`; recorded facts cannot be future dated. Business dates use Asia/Kolkata; creation/approval timestamps use timezone-aware UTC ISO strings. Source CSV content is hashed before normalization and retained privately; raw field text and 1-based CSV record references remain inspectable.

## Statement: `kosh-statement-v1`

Exact header/order:

```csv
version,event_id,date,type,instrument,quantity,amount,fee,currency,basis,corrects
```

Each row repeats the version. `event_id` is nonempty, at most 80 characters, unique within the file and globally among approved facts. Rows must be in nondecreasing effective-date order. Equal-date record order matters. Up to 2,000 records; statement request up to 500,000 characters. New approved facts cannot precede the latest approved effective date; no automatic insertion into old history.

| Type | Required meaning | Effect |
|---|---|---|
| `opening_cash` | `amount` is known INR balance or blank explicitly unknown; no instrument/quantity/basis | Sets cash once; unknown never becomes zero. |
| `opening_holding` | Exact instrument, positive units, total acquisition `basis` or blank; `amount` blank | Sets opening units. Missing basis requires acknowledgment and withholds related P&L. |
| `purchase` | Exact instrument, positive units, positive gross cash `amount`, separate fee | Cash − amount − fee; basis + amount + fee. |
| `sale` | Exact instrument, units no greater than recorded holding, gross proceeds, fee ≤ proceeds | Cash + amount − fee; release average-cost basis. |
| `deposit` / `withdrawal` | Positive amount, no instrument/quantity/basis | External cash + / − amount. |
| `distribution` | Positive gross cash income, optional separate fee | Cash + amount − fee. No inferred reinvestment. |
| `fee` | Positive cash fee in `amount`, `fee` column zero | Cash − amount. |
| `correction` | Signed cash delta, `corrects` earlier approved event ID, no instrument/quantity/basis | Appends cash adjustment; original event remains. |

`fee` is explicit, nonnegative, and zero for types other than purchase/sale/distribution. All non-correction/non-opening amounts are positive. `currency` must be `INR`. `corrects` is empty except on a correction. Purchase/sale `amount` is **gross total cash**, never a unit price. Opening `basis` is total acquisition cost, never price per unit.

Exact sample instrument IDs: `KOSH-EQUITY`, `KOSH-BOND`, `KOSH-GOLD`, `KOSH-UNPRICED`. No symbol inference, FX, splits, mergers, bonus issues or unsupported corporate action coercion. Cash-only corrections are supported; holding/basis corrections need a later typed reversal/replacement design and currently refuse rather than rewriting facts.

Malformed/unsupported statement rows remain visible with errors and cannot post. Eligible rows with missing opening values require acknowledgment. All selected facts are replayed and validated before one atomic commit; a later invalid sale cannot leave earlier rows posted. Retrying a batch is idempotent. A different file reusing an approved event ID refuses and identifies the source conflict.

## Independent snapshot: `kosh-snapshot-v1`

```csv
version,date,kind,instrument,value,currency
kosh-snapshot-v1,2026-10-23,cash,,123285,INR
kosh-snapshot-v1,2026-10-23,holding,KOSH-EQUITY,180,INR
```

`kind=cash` means INR with blank instrument; `kind=holding` means units of an exact sample instrument. Nonnegative `value`, unique `(date,kind,instrument)`, supported version/currency, at least one and at most 2,000 observations; snapshot request at most 100,000 characters. A structurally invalid snapshot refuses staging because it cannot provide valid independent evidence.

For each supplied observation, replay facts through that date and report **reconstructed − reported**, preserving missing/matched/conflicting status. Omitted observations are not independently reconciled. The snapshot is not manufactured from the statement. A mismatch requires a written acknowledgment before approval. Additional acknowledgments append to the retained explanation; they do not change the difference. The source hashes and original files remain available locally.

## Synthetic daily dataset

`fixtures/dataset-v1.json` contains its version, instrument, `1d` bars with date/open/close strings, ordered expected sessions, adjustment policy and EOD watchlist marks. `kosh-weekdays-v1` is an authored weekday calendar, **not NSE sessions**. The data has no real corporate actions and supports only `synthetic-no-corporate-actions`. It is an engine demonstration, not investment evidence.

Freeze records SHA-256 of the entire dataset bytes, dataset version, engine version, instrument, timeframe convention, calendar, adjustment policy, periods, inclusive start/end, held-out start, initial INR capital, allocation, two costs and quantity increment. Changing dataset bytes after freezing refuses the run. The exact fixture remains in Git; no download, refresh or live feed occurs. Current mark dates are 23 October 2026 for equity/bond and 14 October for gold. Freshness ages relative to the current Indian date, with a four-calendar-day threshold.

## Figure, goals and evidence

A `Figure` contains `value: decimal-string | null`, `unit`, `as_of`, `status`, `reason`, `method`, `sources`. Status is supported/missing/stale/conflicting/unsupported/not_applicable. “Supported” means supported by entered sample facts, not externally verified. Null is not zero. Numeric allocation is shown in INR when a defensible percentage denominator is unavailable.

Goal scope is the complete INR book. Versions freeze entered target/date/contributions/optional effective annual return and inflation, valuation/status, method version and deterministic result. Approval is a separate persisted action. Research requires claim, source title/HTTPS URL (or the built-in sample report), publication/access dates and passage/location; the app validates dates and scheme but does not certify the claim. Journal entries preserve copies of their evidence, not just pointers to current state. A current evidence snapshot cannot be backdated to imply earlier knowledge.

## API and schema

`backend/kosh/contracts.py` is authoritative; request/response models reject extra fields. `frontend/openapi.json` and `frontend/src/schema.d.ts` are generated, committed and drift checked. `/api/docs` documents the exact local surface. `api.ts` is the only app fetch boundary. No route accepts code, credentials or an executable order. Schema migration SQL is numbered in `storage.MIGRATIONS`; API and migration versions are distinct from calculation/dataset versions.
