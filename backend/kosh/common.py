"""Shared numerical and date conventions; no persistence or framework imports."""

from calendar import monthrange
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Literal, TypedDict
from zoneinfo import ZoneInfo

Status = Literal["supported", "missing", "stale", "conflicting", "unsupported", "not_applicable"]


class Figure(TypedDict):
    value: str | None
    unit: str
    as_of: str
    status: Status
    reason: str
    method: str
    sources: list[str]


class DomainError(Exception):
    """An actionable refusal that does not expose input rows or credentials."""


def decimal(value: str, *, nonnegative: bool = False) -> Decimal:
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise DomainError("Enter a finite decimal number, without commas.") from exc
    if not result.is_finite() or abs(result) > Decimal("1e12"):
        raise DomainError("Amount must be finite and at most 1 trillion in magnitude.")
    if nonnegative and result < 0:
        raise DomainError("Amount must be zero or positive.")
    exponent = result.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -8:
        raise DomainError("At most eight decimal places are supported.")
    return result


def money(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN))


def now() -> str:
    return datetime.now(UTC).isoformat()


def today() -> date:
    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


def book_date(timestamp: str) -> str:
    """The day in the book for an exact moment. A plain date already names one."""
    if len(timestamp) == 10:
        return timestamp
    return datetime.fromisoformat(timestamp).astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()


def listed(names: list[str]) -> str:
    """“A”, “A and B” or “A, B and C”."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def long_date(value: str) -> str:
    parsed = day(value)
    return f"{parsed.day} {parsed:%B %Y}"


def day(value: str) -> date:
    try:
        result = date.fromisoformat(value)
        if result.isoformat() != value:
            raise ValueError("Date must include ISO separators")
    except ValueError as exc:
        raise DomainError("Use an ISO date: YYYY-MM-DD.") from exc
    return result


def add_months(start: str, months: int) -> str:
    value = day(start)
    index = value.year * 12 + value.month - 1 + months
    year, month0 = divmod(index, 12)
    return date(year, month0 + 1, min(value.day, monthrange(year, month0 + 1)[1])).isoformat()


def figure(
    value: Decimal | None,
    as_of: str,
    *,
    status: Status = "supported",
    reason: str = "",
    method: str,
    sources: list[str],
    unit: str = "INR",
) -> Figure:
    return {
        "value": None if value is None else money(value),
        "unit": unit,
        "as_of": as_of,
        "status": "missing" if value is None and status == "supported" else status,
        "reason": reason,
        "method": method,
        "sources": sources,
    }


def format_inr(value: Decimal) -> str:
    sign = "−" if value < 0 else ""
    whole, fraction = f"{abs(value):.2f}".split(".")
    tail = whole[-3:]
    head = whole[:-3]
    groups = []
    while head:
        groups.append(head[-2:])
        head = head[:-2]
    prefix = ",".join(reversed(groups))
    return sign + "₹" + (prefix + "," if prefix else "") + tail + "." + fraction
