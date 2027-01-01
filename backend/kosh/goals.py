"""Deterministic goal scenarios. User assumptions are never forecasts."""

from calendar import monthrange
from decimal import Decimal, localcontext

from kosh.common import DomainError, day, decimal, money


def calculate_goal(
    *,
    target: str,
    target_date: str,
    monthly: str,
    annual_return: str,
    inflation: str,
    as_of: str,
    current: str | None,
) -> dict[str, str | None]:
    amount, contribution = decimal(target, nonnegative=True), decimal(monthly, nonnegative=True)
    rate, inflation_rate = decimal(annual_return), decimal(inflation)
    if amount <= 0 or not -50 <= rate <= 30 or not 0 <= inflation_rate <= 20:
        raise DomainError(
            "Target must be positive; return assumption −50% to 30%, inflation 0% to 20%."
        )
    end, start = day(target_date), day(as_of)
    months = (end.year - start.year) * 12 + end.month - start.month
    if end.day < min(start.day, monthrange(end.year, end.month)[1]):
        months -= 1
    if not 1 <= months <= 600:
        raise DomainError(
            "Goal horizon must contain 1–600 complete months from the valuation date."
        )
    if current is None:
        return {
            "method_version": "kosh-goal-2",
            "months": str(months),
            "progress_pct": None,
            "gap": None,
            "required_monthly": None,
            "scenario_value": None,
            "inflated_target": None,
            "reason": (
                "Goal calculations require a complete portfolio valuation. Resolve "
                "missing cash or prices first."
            ),
        }
    balance = decimal(current)
    with localcontext() as ctx:
        ctx.prec = 28
        monthly_rate = (1 + rate / 100) ** (Decimal(1) / 12) - 1
        growth = (1 + monthly_rate) ** months
        factor = (growth - 1) / monthly_rate if monthly_rate else Decimal(months)
        inflated = amount * (1 + inflation_rate / 100) ** (Decimal(months) / 12)
        future = balance * growth + contribution * factor
        needed = max(Decimal(0), (inflated - balance * growth) / factor)
    return {
        "method_version": "kosh-goal-2",
        "months": str(months),
        "progress_pct": money(balance / amount * 100),
        "gap": money(max(Decimal(0), amount - balance)),
        "required_monthly": money(needed),
        "scenario_value": money(future),
        "inflated_target": money(inflated),
        "reason": (
            "Hypothetical scenario; end-of-month contributions, effective annual "
            "rates and no tax. Not an expected or guaranteed return."
        ),
    }
