"""Pure allocation, activity and scenario presentation calculations."""

from decimal import Decimal

from kosh.common import DomainError, add_months, decimal, money
from kosh.goals import calculate_goal
from kosh.ledger import Fact


def allocation_percentages(
    components: dict[str, Decimal | None],
) -> tuple[bool, dict[str, str | None]]:
    complete = all(value is not None for value in components.values())
    total = sum((v for v in components.values() if v is not None), Decimal(0))
    return complete and total > 0, {
        key: str((value / total * 100).quantize(Decimal(".0001")))
        if complete and total > 0 and value is not None
        else None
        for key, value in components.items()
    }


def cash_effect(fact: Fact) -> Decimal | None:
    if fact.type in {"opening_cash", "opening_holding"}:
        return None
    amount, fee = decimal(fact.amount), decimal(fact.fee)
    if fact.type == "purchase":
        return -amount - fee
    if fact.type in {"withdrawal", "fee"}:
        return -amount
    return amount - fee


def target_after_months(as_of: str, months: int) -> str:
    if not 1 <= months <= 600:
        raise DomainError("Explore a horizon of 1–600 months.")
    return add_months(as_of, months)


def scenario_breakdown(
    *,
    target: str,
    target_date: str,
    monthly: str,
    annual_return: str,
    inflation: str,
    as_of: str,
    current: str | None,
) -> dict[str, object]:
    calculation = calculate_goal(
        target=target,
        target_date=target_date,
        monthly=monthly,
        annual_return=annual_return,
        inflation=inflation,
        as_of=as_of,
        current=current,
    )
    months = int(calculation["months"] or "0")
    contributions = decimal(monthly) * months
    base = decimal(current) if current is not None else None
    baseline = base + contributions if base is not None else None
    future = decimal(calculation["scenario_value"]) if calculation["scenario_value"] else None
    adjusted = decimal(calculation["inflated_target"]) if calculation["inflated_target"] else None
    values = {
        "present": base,
        "contributions": contributions,
        "baseline": baseline,
        "growth_effect": future - baseline if future is not None and baseline is not None else None,
        "scenario": future,
        "target": adjusted,
        "shortfall": max(Decimal(0), adjusted - future)
        if adjusted is not None and future is not None
        else None,
    }
    scale = max([v for v in values.values() if v is not None] + [Decimal(1)])
    return {
        "calculation": calculation,
        "values": {key: money(v) if v is not None else None for key, v in values.items()},
        "widths": {
            key: money(max(Decimal(0), v) / scale * 100) if v is not None else None
            for key, v in values.items()
        },
        "scale": money(scale),
    }
