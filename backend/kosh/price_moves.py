"""Hypothetical price moves over dated balances.

Pure Decimal arithmetic on recorded values. A result is never posted, saved or treated as a
forecast, and a missing price blocks only the calculation that needs it.
"""

import hashlib
import json
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import Field

from kosh.api_types import Contract
from kosh.common import DomainError, decimal, money
from kosh.instruments import short_name

Percent = Annotated[str, Field(pattern=r"^-?\d{1,3}(\.\d{1,2})?$")]
LOWEST, HIGHEST = Decimal(-100), Decimal(200)
CASH = "Cash"


class PriceMoveRequest(Contract):
    base_revision: int = Field(ge=0)
    moves: dict[str, Percent] = Field(min_length=1, max_length=50)


class PriceMoveRow(Contract):
    instrument: str
    name: str
    before: str | None
    after: str | None
    change: str | None
    percent: str
    as_of: str
    status: str


class PriceMoveResult(Contract):
    id: str = Field(pattern=r"^[a-f0-9]{24}$")
    revision: int
    as_of: str
    basis: Literal["portfolio", "recorded_subtotal"]
    includes_cash: bool
    total_before: str
    total_after: str
    change: str
    change_pct: str | None
    rows: list[PriceMoveRow]
    unpriced: list[str]


def percent_text(value: Decimal) -> str:
    """Normalise 10.00 to 10 so equal inputs share one identity."""
    return format(value.normalize() + 0, "f")


def share(part: Decimal, whole: Decimal) -> str | None:
    return money(part / whole * 100) if whole > 0 else None


def move_value(before: str, percent: Decimal) -> str:
    return money(decimal(before) * (1 + percent / 100))


def price_move(state: dict[str, Any], moves: dict[str, str]) -> PriceMoveResult:
    """Apply percentage moves to recorded holdings and keep every other balance fixed."""
    balances = {row["instrument"]: row for row in state["allocation"]}
    changes: dict[str, Decimal] = {}
    for instrument, percent in moves.items():
        if instrument == CASH:
            raise DomainError("Cash has no market price to move. Choose an investment.")
        row = balances.get(instrument)
        if row is None:
            raise DomainError("That holding is not part of this portfolio.")
        value = decimal(percent)
        if not LOWEST <= value <= HIGHEST:
            raise DomainError("Choose a price move between −100% and 200%.")
        if row["value"] is None:
            raise DomainError(
                f"{short_name(instrument)} has no recorded price, so a price move can’t be "
                "valued. Add a dated price in Sources."
            )
        changes[instrument] = value
    rows, difference = [], Decimal(0)
    for instrument, row in balances.items():
        change = changes.get(instrument, Decimal(0))
        before = row["value"]
        after = move_value(before, change) if before is not None else None
        delta = decimal(after) - decimal(before) if after is not None else None
        difference += delta or Decimal(0)
        rows.append(
            PriceMoveRow(
                instrument=instrument,
                name=short_name(instrument),
                before=before,
                after=after,
                change=None if delta is None else money(delta),
                percent=percent_text(change),
                as_of=row["as_of"],
                status=row["status"],
            )
        )
    complete = state["portfolio"]["equity"]["value"]
    total = decimal(complete or state["portfolio"]["known_subtotal"]["value"] or "0")
    revision = state["setup"]["revision"]
    identity = [
        state["setup"]["book_id"],
        revision,
        state["portfolio_version"],
        {key: percent_text(value) for key, value in changes.items()},
    ]
    return PriceMoveResult(
        id=hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24],
        revision=revision,
        as_of=state["as_of"],
        basis="portfolio" if complete is not None else "recorded_subtotal",
        includes_cash=state["portfolio"]["cash"]["value"] is not None,
        total_before=money(total),
        total_after=money(total + difference),
        change=money(difference),
        change_pct=share(difference, total),
        rows=rows,
        unpriced=[row.name for row in rows if row.before is None],
    )
