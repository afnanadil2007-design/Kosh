"""Read-model operations composed with the existing book transaction adapter."""

import sqlite3
import uuid
from contextlib import closing
from decimal import Decimal
from typing import TYPE_CHECKING

from kosh import contracts as c
from kosh.common import DomainError, day, decimal, figure, now
from kosh.goals import calculate_goal
from kosh.insights import (
    allocation_percentages,
    cash_effect,
    scenario_breakdown,
    target_after_months,
)
from kosh.ledger import Fact, fact_dict, replay
from kosh.storage import decode, encode

if TYPE_CHECKING:
    from kosh.desk import DeskService


def composition(service: "DeskService", db: sqlite3.Connection, p: c.Portfolio) -> c.Composition:
    book = replay(service.facts(db), p.as_of)
    amounts: dict[str, Decimal | None] = {"CASH": book.cash}
    for key, holding in book.holdings.items():
        mark = service.dataset["marks"].get(key)
        amounts[key] = holding.quantity * decimal(mark["close"]) if mark else None
    complete, percentages = allocation_percentages(amounts)
    parts = [
        c.AllocationPart(
            id="CASH",
            name="Recorded cash",
            quantity=None,
            amount=p.cash,
            mark=None,
            share_pct=percentages["CASH"],
        )
    ]
    parts.extend(
        c.AllocationPart(
            id=h.instrument,
            name=h.name,
            quantity=h.quantity,
            amount=h.market_value,
            mark=h.mark,
            share_pct=percentages[h.instrument],
        )
        for h in p.holdings
    )
    return c.Composition(
        as_of=p.as_of,
        complete=complete,
        total=p.equity,
        known_subtotal=p.known_subtotal,
        parts=parts,
        reason=(
            "Shares include cash and every recorded holding; older or disputed "
            "inputs remain labelled."
        )
        if complete
        else (
            "A complete percentage needs known cash, every required mark and a "
            "positive total. Known amounts are shown without inventing coverage."
        ),
    )


def status_snapshot(p: c.Portfolio) -> dict[str, str]:
    states: dict[str, str] = {"Recorded value": p.equity.status, "Cash": p.cash.status}
    for h in p.holdings:
        states[h.instrument] = (
            f"{h.market_value.status} · price {h.mark.as_of} · basis {h.basis.status}"
        )
    return states


def review(service: "DeskService", db: sqlite3.Connection, p: c.Portfolio) -> c.ReviewComparison:
    saved = db.execute(
        "SELECT * FROM review_checkpoints ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    if not saved:
        return c.ReviewComparison(
            reviewed_at=None, through_sequence=0, new_facts=p.ledger, status_changes=[]
        )
    before = decode(saved["payload"])
    current = status_snapshot(p)
    changes = [
        f"{key}: {before.get(key, 'not recorded')} → {value}"
        for key, value in current.items()
        if before.get(key) != value
    ]
    changes += [f"{key}: no longer held" for key in before if key not in current]
    facts = [
        c.Fact(**decode(r[0]))
        for r in db.execute(
            "SELECT payload FROM ledger_entries WHERE sequence>? ORDER BY sequence",
            (saved["sequence"],),
        )
    ]
    return c.ReviewComparison(
        reviewed_at=saved["created_at"],
        through_sequence=saved["sequence"],
        new_facts=facts,
        status_changes=changes,
    )


def checkpoint(service: "DeskService", request: c.ReviewRequest) -> c.ReviewComparison:
    with service.store.transaction() as db:
        sequence = db.execute("SELECT COALESCE(MAX(sequence),0) FROM ledger_entries").fetchone()[0]
        if (
            sequence != request.expected_sequence
            or service.dataset_hash != request.expected_dataset_hash
        ):
            raise DomainError(
                "The book changed since this screen loaded. Refresh before marking it reviewed."
            )
        p = service.portfolio(db)
        db.execute(
            "INSERT INTO review_checkpoints VALUES(?,?,?,?,?)",
            (uuid.uuid4().hex, now(), sequence, service.dataset_hash, encode(status_snapshot(p))),
        )
        return review(service, db, p)


def activity_event(fact: Fact) -> c.ActivityEvent:
    external = fact.type in {"deposit", "withdrawal"}
    effect = cash_effect(fact)
    return c.ActivityEvent(
        fact=c.Fact(**fact_dict(fact)),
        category="External cash flow"
        if external
        else "Starting balance"
        if fact.type.startswith("opening_")
        else "Income"
        if fact.type == "distribution"
        else "Recorded transaction",
        cash_effect=c.Figure.model_validate(
            figure(
                effect,
                fact.date,
                status="not_applicable" if effect is None else "supported",
                reason="An opening fact sets a starting balance; it is not a measured change."
                if effect is None
                else "Cash movement is not investment performance.",
                method="Gross cash effect including supplied fees; kosh-activity-1.",
                sources=[fact.source],
            )
        ),
    )


def activity(service: "DeskService", start: str | None, end: str | None) -> list[c.ActivityEvent]:
    if start:
        day(start)
    if end:
        day(end)
    if start and end and start > end:
        raise DomainError("Activity start must be on or before its end date.")
    with closing(service.store.connect()) as db:
        return [
            activity_event(f)
            for f in service.facts(db)
            if (not start or f.date >= start) and (not end or f.date <= end)
        ]


def activity_detail(service: "DeskService", event_id: str) -> c.ActivityDetail:
    with closing(service.store.connect()) as db:
        facts = service.facts(db)
    index = next((i for i, f in enumerate(facts) if f.event_id == event_id), None)
    if index is None:
        raise DomainError("Approved event was not found.")
    f = facts[index]
    before, after = replay(facts[:index]), replay(facts[: index + 1])

    def value(amount: Decimal | None, unit: str, label: str, applicable: bool = True) -> c.Figure:
        return c.Figure.model_validate(
            figure(
                amount if applicable else None,
                f.date,
                unit=unit,
                status="not_applicable" if not applicable else "supported",
                reason="Not applicable to a cash-only event."
                if not applicable
                else "Unknown opening fact."
                if amount is None
                else "",
                method=(
                    f"{label} immediately around approved sequence {index + 1}; kosh-activity-1."
                ),
                sources=[fact.source for fact in facts[: index + 1]],
            )
        )

    old, new = before.holdings.get(f.instrument), after.holdings.get(f.instrument)
    return c.ActivityDetail(
        **activity_event(f).model_dump(),
        sequence=index + 1,
        before_cash=value(before.cash, "INR", "Cash before"),
        after_cash=value(after.cash, "INR", "Cash after"),
        before_units=value(
            old.quantity if old else Decimal(0), "units", "Units before", bool(f.instrument)
        ),
        after_units=value(
            new.quantity if new else Decimal(0), "units", "Units after", bool(f.instrument)
        ),
        before_basis=value(
            old.basis if old else Decimal(0), "INR", "Basis before", bool(f.instrument)
        ),
        after_basis=value(
            new.basis if new else Decimal(0), "INR", "Basis after", bool(f.instrument)
        ),
    )


def preview(service: "DeskService", request: c.GoalPreviewInput) -> c.GoalPreview:
    with closing(service.store.connect()) as db:
        db.execute("BEGIN")
        p = service.portfolio(db)
    if (request.target_date is None) == (request.months is None):
        raise DomainError("Choose a target date or a month horizon, not both.")
    target_date = request.target_date or target_after_months(p.as_of, request.months or 0)
    result = scenario_breakdown(
        target=request.target,
        target_date=target_date,
        monthly=request.monthly,
        annual_return=request.annual_return,
        inflation=request.inflation,
        as_of=p.as_of,
        current=p.equity.value,
    )
    months = int(c.GoalCalculation.model_validate(result["calculation"]).months)
    points = [
        c.ScenarioPoint(month=0, date=p.as_of, baseline=p.equity.value, scenario=p.equity.value)
    ]
    stride = max(1, (months + 59) // 60)
    for month in sorted(set(range(stride, months + 1, stride)) | {months}):
        point_date = target_after_months(p.as_of, month)
        values = calculate_goal(
            target=request.target,
            target_date=point_date,
            monthly=request.monthly,
            annual_return=request.annual_return,
            inflation=request.inflation,
            as_of=p.as_of,
            current=p.equity.value,
        )
        baseline = (
            str(decimal(p.equity.value) + decimal(request.monthly) * month)
            if p.equity.value is not None
            else None
        )
        points.append(
            c.ScenarioPoint(
                month=month, date=point_date, baseline=baseline, scenario=values["scenario_value"]
            )
        )
    return c.GoalPreview.model_validate(
        {
            **result,
            "as_of": p.as_of,
            "points": points,
            "target_date": target_date,
            "valuation": p.equity,
            "basis_sequence": p.approved_entries,
            "dataset_hash": service.dataset_hash,
        }
    )
