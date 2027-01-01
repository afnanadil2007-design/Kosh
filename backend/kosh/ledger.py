"""Versioned CSV parsing, deterministic replay and independent reconciliation."""

import csv
import io
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal

from kosh.common import DomainError, day, decimal, figure, today
from kosh.instruments import SAMPLES, instrument_name, supported_identity

HEADER = [
    "version",
    "event_id",
    "date",
    "type",
    "instrument",
    "quantity",
    "amount",
    "fee",
    "currency",
    "basis",
    "corrects",
]
SNAPSHOT_HEADER = ["version", "date", "kind", "instrument", "value", "currency"]
INSTRUMENTS = SAMPLES

EVENT_TYPES = {
    "opening_cash",
    "opening_holding",
    "purchase",
    "sale",
    "deposit",
    "withdrawal",
    "distribution",
    "fee",
    "correction",
}


@dataclass(frozen=True)
class Fact:
    event_id: str
    date: str
    type: str
    instrument: str
    quantity: str
    amount: str
    fee: str
    currency: str
    basis: str
    corrects: str
    source: str


@dataclass(frozen=True)
class ParsedRow:
    row: int
    raw: dict[str, str]
    fact: Fact | None
    issues: list[str]


@dataclass
class Holding:
    quantity: Decimal
    basis: Decimal | None


@dataclass
class Book:
    cash: Decimal | None
    holdings: dict[str, Holding]
    realized: Decimal | None
    sources: list[str]


def parse_statement(text: str, source: str) -> list[ParsedRow]:
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames != HEADER:
        raise DomainError("Expected the exact Kosh statement v1 CSV header. See the sample format.")
    result: list[ParsedRow] = []
    ids: set[str] = set()
    previous: date | None = None
    for index, raw in enumerate(reader, 2):
        raw_row = {
            key: value for key, value in raw.items() if key is not None and isinstance(value, str)
        }
        row = {key: value.strip() for key, value in raw_row.items()}
        issues: list[str] = []
        try:
            if (
                len(raw) != len(HEADER)
                or None in raw
                or any(value is None for value in raw.values())
            ):
                raise DomainError("Row has a different number of fields from the header.")
            if row["version"] != "kosh-statement-v1":
                raise DomainError("Unsupported statement version.")
            if not row["event_id"] or row["event_id"] in ids or len(row["event_id"]) > 80:
                raise DomainError("Event ID must be present, unique and at most 80 characters.")
            ids.add(row["event_id"])
            current = day(row["date"])
            if current > today():
                raise DomainError("A recorded historical fact cannot be future dated.")
            if previous is not None and current < previous:
                raise DomainError("Rows must be in effective-date order; reorder before importing.")
            previous = current
            if row["currency"] != "INR":
                raise DomainError(
                    "Only explicit INR facts are supported; no implicit FX conversion."
                )
            kind = row["type"]
            if kind not in EVENT_TYPES:
                raise DomainError("Unsupported event or corporate action. Preserve it for review.")
            if kind in {"opening_holding", "purchase", "sale"}:
                if not supported_identity(row["instrument"]):
                    raise DomainError(
                        "Instrument is unknown or ambiguous. Use an exact Kosh sample ID."
                    )
                if decimal(row["quantity"], nonnegative=True) <= 0:
                    raise DomainError("Holding quantity must be positive.")
            elif row["instrument"] or row["quantity"]:
                raise DomainError("Cash events must not carry an instrument or quantity.")
            if kind == "opening_holding":
                if row["amount"]:
                    raise DomainError("Opening holding uses total basis, not a cash amount.")
                if row["basis"]:
                    decimal(row["basis"], nonnegative=True)
            else:
                if row["basis"]:
                    raise DomainError("Basis is supplied only on an opening holding.")
                if kind == "opening_cash" and not row["amount"]:
                    pass  # An explicitly unknown cash opening stays unknown through replay.
                else:
                    amount = decimal(row["amount"], nonnegative=kind != "correction")
                    if kind != "opening_cash" and kind != "correction" and amount <= 0:
                        raise DomainError("The gross cash amount must be positive.")
            fee = decimal(row["fee"], nonnegative=True)
            if kind not in {"purchase", "sale", "distribution"} and fee != 0:
                raise DomainError("Use a separate fee row for this event type.")
            if kind == "sale" and fee > decimal(row["amount"]):
                raise DomainError("Sale fee exceeds gross proceeds.")
            if kind == "correction" and not row["corrects"]:
                raise DomainError("A cash correction must reference an approved event ID.")
            if kind != "correction" and row["corrects"]:
                raise DomainError("Only a correction row can reference a corrected event.")
            fact = Fact(
                **{key: row[key] for key in HEADER if key != "version"},
                source=f"{source}:row-{index}",
            )
            if kind == "opening_holding" and not row["basis"]:
                issues.append(
                    "Missing opening basis: quantity can be approved, P&L will remain unavailable."
                )
            if kind == "opening_cash" and not row["amount"]:
                issues.append(
                    "Missing opening cash: cash and total equity will remain unavailable."
                )
        except DomainError as exc:
            fact = None
            issues.append(str(exc))
        result.append(ParsedRow(index, raw_row, fact, issues))
        if len(result) > 2000:
            raise DomainError("One import supports at most 2,000 rows.")
    if not result:
        raise DomainError("The statement contains no data rows.")
    return result


def replay(facts: list[Fact], as_of: str | None = None) -> Book:
    book = Book(None, {}, Decimal(0), [])
    seen: set[str] = set()
    cash_opened = False
    for fact in facts:
        if as_of and fact.date > as_of:
            continue
        if fact.event_id in seen:
            raise DomainError("An event ID is already approved. Nothing was posted.")
        if fact.type == "correction" and fact.corrects not in seen:
            raise DomainError("Cash correction must reference an earlier approved fact.")
        seen.add(fact.event_id)
        book.sources.append(fact.source)
        amount = decimal(fact.amount) if fact.amount else None
        fee = decimal(fact.fee)
        quantity = decimal(fact.quantity) if fact.quantity else Decimal(0)
        delta = Decimal(0)
        if fact.type == "opening_cash":
            if cash_opened:
                raise DomainError("An opening cash fact already exists. Use a dated correction.")
            cash_opened = True
            book.cash = amount
        elif fact.type == "opening_holding":
            if fact.instrument in book.holdings:
                raise DomainError("Opening holding already exists for this instrument.")
            book.holdings[fact.instrument] = Holding(
                quantity, decimal(fact.basis) if fact.basis else None
            )
        elif fact.type == "purchase":
            assert amount is not None
            holding = book.holdings.get(fact.instrument, Holding(Decimal(0), Decimal(0)))
            basis = None if holding.basis is None else holding.basis + amount + fee
            book.holdings[fact.instrument] = Holding(holding.quantity + quantity, basis)
            delta = -amount - fee
        elif fact.type == "sale":
            assert amount is not None
            sold_holding = book.holdings.get(fact.instrument)
            if sold_holding is None or quantity > sold_holding.quantity:
                raise DomainError("Sale exceeds recorded holdings. Approval was rolled back.")
            removed = (
                None
                if sold_holding.basis is None
                else sold_holding.basis * quantity / sold_holding.quantity
            )
            if book.realized is not None:
                book.realized = None if removed is None else book.realized + amount - fee - removed
            sold_holding.quantity -= quantity
            sold_holding.basis = None if removed is None else sold_holding.basis - removed  # type: ignore[operator]
            if sold_holding.quantity == 0:
                del book.holdings[fact.instrument]
            delta = amount - fee
        else:
            assert amount is not None
            delta = -amount if fact.type in {"withdrawal", "fee"} else amount - fee
        if book.cash is not None:
            book.cash += delta
            if book.cash < 0:
                raise DomainError(
                    "Recorded cash becomes negative. Resolve missing history before approval."
                )
    return book


def parse_snapshot(text: str) -> list[tuple[int, dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames != SNAPSHOT_HEADER:
        raise DomainError("Expected the exact Kosh snapshot v1 CSV header.")
    observations: list[tuple[int, dict[str, str]]] = []
    seen: set[tuple[str, str, str]] = set()
    for index, row in enumerate(reader, 2):
        if None in row or any(value is None for value in row.values()):
            raise DomainError("Snapshot row has a different number of fields from its header.")
        if row["version"] != "kosh-snapshot-v1" or row["currency"] != "INR":
            raise DomainError("Only Kosh snapshot v1 in INR is supported.")
        if day(row["date"]) > today():
            raise DomainError("A reported snapshot cannot be future dated.")
        key = (row["date"], row["kind"], row["instrument"])
        if key in seen:
            raise DomainError("Duplicate snapshot observation.")
        seen.add(key)
        valid_cash = row["kind"] == "cash" and not row["instrument"]
        valid_holding = row["kind"] == "holding" and supported_identity(row["instrument"])
        if not valid_cash and not valid_holding:
            raise DomainError("Snapshot kind or instrument is unsupported.")
        decimal(row["value"], nonnegative=True)
        observations.append((index, row))
        if len(observations) > 2000:
            raise DomainError("A snapshot supports at most 2,000 observations.")
    if not observations:
        raise DomainError("Supply at least one independent snapshot observation.")
    return observations


def reconcile(text: str, facts: list[Fact]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for index, row in parse_snapshot(text):
        book = replay(facts, row["date"])
        if row["kind"] == "cash" and not row["instrument"]:
            actual = book.cash
            unit = "INR"
        elif row["kind"] == "holding" and supported_identity(row["instrument"]):
            holding = book.holdings.get(row["instrument"])
            actual = holding.quantity if holding else Decimal(0)
            unit = "units"
        else:
            raise DomainError("Snapshot kind or instrument is unsupported.")
        reported = decimal(row["value"], nonnegative=True)
        difference = None if actual is None else actual - reported
        result.append(
            {
                "id": f"snapshot-row-{index}",
                "date": row["date"],
                "instrument": row["instrument"] or "Cash",
                "unit": unit,
                "reported": str(reported),
                "reconstructed": "Unknown" if actual is None else str(actual),
                "difference": "Unknown" if difference is None else str(difference),
                "status": "missing"
                if difference is None
                else "matched"
                if difference == 0
                else "conflicting",
            }
        )
    return result


def valuation(
    facts: list[Fact], marks: dict[str, tuple[str, str]], as_of: str
) -> dict[str, object]:
    book = replay(facts, as_of)
    holdings: list[dict[str, object]] = []
    total = book.cash
    known = book.cash or Decimal(0)
    known_components = int(book.cash is not None)
    any_stale = False
    for instrument, holding in sorted(book.holdings.items()):
        quoted = marks.get(instrument)
        mark = decimal(quoted[0]) if quoted else None
        value = holding.quantity * mark if mark is not None else None
        stale = quoted is not None and (day(as_of) - day(quoted[1])).days > 4
        any_stale |= stale
        source = [f"sample-eod-v1:{instrument}:{quoted[1]}"] if quoted else []
        mv = figure(
            value,
            quoted[1] if quoted else as_of,
            status="stale" if stale else "supported",
            reason="Stored sample EOD mark is older than four calendar days."
            if stale
            else "No dated price for this identity; valuation remains unavailable."
            if mark is None
            else "",
            method="Quantity × EOD mark; no FX conversion.",
            sources=book.sources + source,
        )
        pnl = None if value is None or holding.basis is None else value - holding.basis
        holdings.append(
            {
                "instrument": instrument,
                "name": instrument_name(instrument),
                "quantity": str(holding.quantity),
                "basis": figure(
                    holding.basis,
                    as_of,
                    reason="Opening acquisition basis was not supplied."
                    if holding.basis is None
                    else "",
                    method="Average-cost book basis including purchase fees.",
                    sources=book.sources,
                ),
                "mark": figure(
                    mark,
                    quoted[1] if quoted else as_of,
                    status=mv["status"],
                    reason=mv["reason"],
                    method="Versioned synthetic EOD close, not a live quote.",
                    sources=source,
                ),
                "market_value": mv,
                "unrealized": figure(
                    pnl,
                    as_of,
                    status="missing" if pnl is None else "stale" if stale else "supported",
                    reason="Requires both acquisition basis and a dated price."
                    if pnl is None
                    else "",
                    method="Market value minus recorded average-cost basis.",
                    sources=book.sources + source,
                ),
            }
        )
        if total is not None:
            total = None if value is None else total + value
        if value is not None:
            known += value
            known_components += 1
    return {
        "as_of": as_of,
        "cash": figure(
            book.cash,
            as_of,
            reason="No known opening cash was supplied." if book.cash is None else "",
            method="Replay of approved cash facts, including fees.",
            sources=book.sources,
        ),
        "equity": figure(
            total,
            as_of,
            status="missing" if total is None else "stale" if any_stale else "supported",
            reason="Total requires known cash and a mark for every holding."
            if total is None
            else "Contains older sample marks."
            if any_stale
            else "",
            method="Recorded cash plus every marked holding.",
            sources=book.sources,
        ),
        "known_subtotal": figure(
            known if known_components else None,
            as_of,
            status="stale" if any_stale else "supported",
            reason="No known monetary components." if not known_components else "",
            method="Known components only; this is not total equity.",
            sources=book.sources,
        ),
        "holdings": holdings,
        "realized": figure(
            book.realized,
            as_of,
            reason="A sale has unknown opening basis." if book.realized is None else "",
            method="Sale proceeds less fees and average-cost basis released.",
            sources=book.sources,
        ),
        "performance": figure(
            None,
            as_of,
            status="not_applicable",
            reason=(
                "TWR requires valuations at external-flow boundaries. MWR requires "
                "complete dated external flows and reliable opening/terminal values. "
                "This sample has not established that coverage; both are unavailable."
            ),
            method="No substitute P&L/net-deposit return is calculated.",
            sources=book.sources,
        ),
    }


def fact_dict(fact: Fact) -> dict[str, str]:
    return asdict(fact)
