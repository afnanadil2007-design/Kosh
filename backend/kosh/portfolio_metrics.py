"""Daily unit-return metrics. Undefined ratios remain absent, never infinite scores."""

from decimal import Decimal


def return_metrics(returns: list[Decimal]) -> dict[str, str | int | None]:
    count = len(returns)
    mean = sum(returns, Decimal(0)) / count if count else Decimal(0)
    # All observed periods belong in the downside mean square, including zero shortfalls.
    downside = (
        (sum((min(r, Decimal(0)) ** 2 for r in returns), Decimal(0)) / count).sqrt()
        if count
        else Decimal(0)
    )
    return {
        "observations": count,
        "annualization_sessions": 252,
        "target_daily_return": "0",
        "downside_deviation": str(downside) if count else None,
        "sortino": str(mean / downside * Decimal(252).sqrt()) if count >= 2 and downside else None,
        "convention": "daily unit NAV returns; zero daily target; 252 sessions/year assumed",
    }
