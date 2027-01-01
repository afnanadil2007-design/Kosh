"""Dated scoped holdings and unit reservations using the existing Decimal authority."""

from decimal import ROUND_FLOOR, Decimal
from typing import Any

from kosh.common import DomainError, add_months, day, decimal, listed, long_date, money
from kosh.companion_contracts import Plan
from kosh.goals import calculate_goal
from kosh.instruments import short_name


def assigned_value(plan: Plan, portfolio: dict[str, Any]) -> tuple[str | None, list[str]]:
    """What the goal starts from, and any reason to look twice at that figure."""
    holdings = {h["instrument"]: h for h in portfolio["holdings"]}
    total = decimal(plan.cash, nonnegative=True)
    warnings: list[str] = []
    cash = portfolio["cash"]
    if total and (cash["value"] is None or total > decimal(cash["value"])):
        raise DomainError("That is more cash than you have recorded.")
    if total and cash["status"] != "supported":
        warnings.append(f"Your cash balance is from {long_date(cash['as_of'])}.")
    priced: dict[str, list[str]] = {}
    for instrument, units in plan.assignments.items():
        quantity = decimal(units, nonnegative=True)
        if not quantity:
            continue
        holding = holdings.get(instrument)
        if holding is None or quantity > decimal(holding["quantity"]):
            raise DomainError("That is more units than you hold. Check the units in this goal.")
        if holding["mark"]["value"] is None:
            return None, [
                f"{short_name(instrument)} has no recorded price, so Kosh can’t work out what "
                "this goal starts from."
            ]
        if (
            holding["mark"]["status"] != "supported"
            or holding["market_value"]["status"] != "supported"
        ):
            priced.setdefault(holding["mark"]["as_of"], []).append(short_name(instrument))
        total += quantity * decimal(holding["mark"]["value"])
    for date, names in sorted(priced.items()):
        warnings.append(f"The last price for {listed(names)} is from {long_date(date)}.")
    return money(total), warnings


def preview(plan: Plan, portfolio: dict[str, Any], as_of: str) -> dict[str, Any]:
    current, warnings = assigned_value(plan, portfolio)
    known = portfolio["known_subtotal"]["value"]
    unassigned = (
        money(decimal(known) - decimal(current))
        if known is not None and current is not None
        else None
    )
    if day(plan.target_date) <= day(as_of):
        return {
            "target_date": plan.target_date,
            "current": current,
            "unassigned_known_value": unassigned,
            "remaining_target": money(max(Decimal(0), decimal(plan.target) - decimal(current)))
            if current is not None
            else None,
            "warnings": warnings,
            "calculation": None,
            "points": [],
            "gap": None,
            "state": "deadline_reached",
        }
    calc = calculate_goal(
        target=plan.target,
        target_date=plan.target_date,
        monthly=plan.monthly,
        annual_return=plan.annual_return,
        inflation="0",
        as_of=as_of,
        current=current,
    )
    count = int(calc["months"] or "0")
    points: list[dict[str, Any]] = []
    if current is not None:
        balance, monthly = decimal(current), decimal(plan.monthly, nonnegative=True)
        rate = (Decimal(1) + decimal(plan.annual_return) / 100) ** (Decimal(1) / 12) - 1
        scenario = balance
        for i in range(count + 1):
            if i:
                scenario = scenario * (1 + rate) + monthly
            points.append(
                {
                    "date": add_months(as_of, i),
                    "contributions": money(balance + monthly * i),
                    "scenario": money(scenario),
                }
            )
    endpoint = calc["scenario_value"]
    if points and points[-1]["date"] != plan.target_date:
        # The model accrues complete months. Carry the last value to the selected day.
        points.append({**points[-1], "date": plan.target_date, "scenario": endpoint})
    return {
        "target_date": plan.target_date,
        "current": current,
        "unassigned_known_value": unassigned,
        "remaining_target": money(max(Decimal(0), decimal(plan.target) - decimal(current)))
        if current is not None
        else None,
        "warnings": warnings,
        "calculation": calc,
        "points": points,
        "state": "ready",
        "gap": money(max(Decimal(0), decimal(plan.target) - decimal(endpoint)))
        if endpoint is not None
        else None,
    }


def allocation_comparison(
    weights: dict[str, str], portfolio: dict[str, Any]
) -> list[dict[str, Any]]:
    if not weights:
        return []
    if portfolio["equity"]["value"] is None:
        raise DomainError("Allocation comparison needs prices and cash for this observed scope.")
    if set(weights) - {h["instrument"] for h in portfolio["holdings"]} - {"Cash"}:
        raise DomainError("Choose only instruments present in this portfolio, or Cash.")
    values = {key: decimal(value, nonnegative=True) for key, value in weights.items()}
    entered = sum(values.values(), Decimal(0))
    if entered != 100:
        raise DomainError(
            f"Entered {entered}%. Proposed percentages must total 100% "
            f"(difference {100 - entered}%)."
        )
    total = decimal(portfolio["equity"]["value"])
    observed = {h["instrument"]: h["market_value"]["value"] for h in portfolio["holdings"]}
    observed["Cash"] = portfolio["cash"]["value"]
    # Distribute residual paise by largest remainder. Stable instrument IDs break ties.
    exact = {key: total * values.get(key, Decimal(0)) for key in observed}
    cents = {key: value.to_integral_value(rounding=ROUND_FLOOR) for key, value in exact.items()}
    remaining = int(decimal(money(total)) * 100 - sum(cents.values()))
    for key in sorted(exact, key=lambda key: (cents[key] - exact[key], key))[:remaining]:
        cents[key] += 1
    return [
        {
            "instrument": key,
            "original": original,
            "proposed": money(cents[key] / 100),
            "delta": money(cents[key] / 100 - decimal(original)) if original is not None else None,
            "weight": str(values.get(key, Decimal(0))),
        }
        for key, original in observed.items()
    ]
