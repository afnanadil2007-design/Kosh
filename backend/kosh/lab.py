"""Daily, long-only simulation. Inputs are frozen data, never executable strategies."""

from dataclasses import asdict, dataclass
from decimal import ROUND_FLOOR, Decimal, localcontext
from statistics import mean

from kosh.common import DomainError, day, decimal, money

ENGINE_VERSION = "kosh-daily-1.0"


def risk_ratios(
    returns: list[Decimal], closed_trades: int
) -> tuple[Decimal | None, Decimal | None]:
    if len(returns) < 60 or closed_trades < 2:
        return None, None
    average = mean(returns)
    variance = mean([(r - average) ** 2 for r in returns])
    downside = mean([min(r, Decimal(0)) ** 2 for r in returns])
    scale = Decimal(252).sqrt()
    sharpe = average / variance.sqrt() * scale if variance else None
    sortino = average / downside.sqrt() * scale if downside else None
    return sharpe, sortino


@dataclass(frozen=True)
class Bar:
    date: str
    instrument: str
    timeframe: str
    open: str
    close: str


@dataclass(frozen=True)
class Specification:
    fast: int
    slow: int
    start: str
    split: str
    end: str
    capital: str = "100000"
    commission_bps: str = "10"
    slippage_bps: str = "5"
    quantity_step: str = "1"
    allocation: str = "1"
    instrument: str = "KOSH-EQUITY"
    adjustment_policy: str = "synthetic-no-corporate-actions"
    calendar: str = "kosh-weekdays-v1"
    engine_version: str = ENGINE_VERSION


def sma(values: list[Decimal], period: int) -> list[Decimal | None]:
    total = Decimal(0)
    output: list[Decimal | None] = []
    for index, value in enumerate(values):
        total += value
        if index >= period:
            total -= values[index - period]
        output.append(total / period if index >= period - 1 else None)
    return output


def validate(spec: Specification, bars: list[Bar], sessions: list[str]) -> None:
    if not 2 <= spec.fast < spec.slow <= 100:
        raise DomainError("Use integer SMA periods with 2 ≤ fast < slow ≤ 100.")
    if not day(spec.start) < day(spec.split) < day(spec.end):
        raise DomainError("Development start must precede held-out split, which must precede end.")
    if (
        spec.adjustment_policy != "synthetic-no-corporate-actions"
        or spec.calendar != "kosh-weekdays-v1"
        or spec.engine_version != ENGINE_VERSION
    ):
        raise DomainError("Unsupported dataset adjustment, calendar or engine version.")
    if spec.instrument != "KOSH-EQUITY" or spec.quantity_step not in {"1", "0.1", "0.01"}:
        raise DomainError("Unsupported instrument or permitted quantity increment.")
    capital = decimal(spec.capital, nonnegative=True)
    if not Decimal(1000) <= capital <= Decimal(10000000):
        raise DomainError("Initial capital must be between INR 1,000 and INR 10,000,000.")
    if not Decimal(0) < decimal(spec.allocation) <= 1:
        raise DomainError("Allocation must be greater than zero and at most one.")
    for value in (spec.commission_bps, spec.slippage_bps):
        if not 0 <= decimal(value) <= 100:
            raise DomainError("Each cost must be between 0 and 100 basis points.")
    dates = [bar.date for bar in bars]
    if dates != sorted(set(dates)):
        raise DomainError("Bars must have unique, strictly increasing session dates.")
    if sessions != sorted(set(sessions)):
        raise DomainError("Calendar sessions must be unique and increasing.")
    if any(bar.instrument != spec.instrument or bar.timeframe != "1d" for bar in bars):
        raise DomainError("Bars must belong to the frozen instrument and daily timeframe.")
    for bar in bars:
        day(bar.date)
        if decimal(bar.open) <= 0 or decimal(bar.close) <= 0:
            raise DomainError("Prices must be positive finite decimals.")
    if not all(value in dates for value in (spec.start, spec.split, spec.end)):
        raise DomainError("Start, split and end must be recorded sessions in the dataset.")
    first = dates.index(spec.start)
    last = dates.index(spec.end)
    if first < spec.slow + 1:
        raise DomainError("Insufficient pre-period history for the slow SMA and prior crossover.")
    required = [s for s in sessions if dates[first - spec.slow - 1] <= s <= spec.end]
    actual = dates[first - spec.slow - 1 : last + 1]
    if actual != required:
        raise DomainError(
            "Unexplained session gap or off-calendar bar in the scoring/warmup interval."
        )
    if dates.index(spec.split) - first < 20 or last - dates.index(spec.split) + 1 < 20:
        raise DomainError(
            "Development and held-out segments must each contain at least 20 sessions."
        )


def segment(
    spec: Specification, bars: list[Bar], start: str, end: str, *, reference: bool = False
) -> dict[str, object]:
    closes = [decimal(bar.close) for bar in bars]
    fast, slow = sma(closes, spec.fast), sma(closes, spec.slow)
    first, last = [bar.date for bar in bars].index(start), [bar.date for bar in bars].index(end)
    cash = initial = decimal(spec.capital)
    quantity = Decimal(0)
    commission = slippage = Decimal(0)
    entry_cost = Decimal(0)
    entry_date: str | None = None
    peak = initial
    worst = Decimal(0)
    curve: list[dict[str, str]] = []
    fills: list[dict[str, str]] = []
    trades: list[dict[str, str]] = []
    rejected: list[str] = []
    step = decimal(spec.quantity_step)
    fee_rate, slip_rate = decimal(spec.commission_bps) / 10000, decimal(spec.slippage_bps) / 10000

    def action(index: int, holding: bool) -> str | None:
        f0, f1, s0, s1 = fast[index - 1], fast[index], slow[index - 1], slow[index]
        if f0 is None or f1 is None or s0 is None or s1 is None:
            return None
        if not holding and f0 <= s0 and f1 > s1:
            return "buy"
        if holding and f0 >= s0 and f1 < s1:
            return "sell"
        return None

    pending = "buy" if reference else action(first - 1, False)
    pending_date = bars[first - 1].date
    invested = 0
    exact_equities = [initial]
    for index in range(first, last + 1):
        bar = bars[index]
        quoted = decimal(bar.open)
        if pending == "buy" and quantity == 0:
            price = quoted * (1 + slip_rate)
            budget = cash * decimal(spec.allocation)
            units = (budget / (price * (1 + fee_rate)) / step).to_integral_value(
                rounding=ROUND_FLOOR
            ) * step
            if units > 0:
                gross = units * price
                fee = gross * fee_rate
                impact = units * (price - quoted)
                cash -= gross + fee
                quantity = units
                commission += fee
                slippage += impact
                entry_cost = gross + fee
                entry_date = bar.date
                fills.append(
                    {
                        "date": bar.date,
                        "signal_date": pending_date,
                        "side": "purchase",
                        "quantity": str(units),
                        "quoted_open": str(quoted),
                        "fill_price": str(price),
                        "commission": money(fee),
                        "slippage": money(impact),
                    }
                )
            else:
                rejected.append(
                    f"{bar.date}: no affordable quantity at the permitted increment; "
                    "position stayed flat."
                )
        elif pending == "sell" and quantity > 0:
            price = quoted * (1 - slip_rate)
            fee = quantity * price * fee_rate
            impact = quantity * (quoted - price)
            cash += quantity * price - fee
            commission += fee
            slippage += impact
            fills.append(
                {
                    "date": bar.date,
                    "signal_date": pending_date,
                    "side": "sale",
                    "quantity": str(quantity),
                    "quoted_open": str(quoted),
                    "fill_price": str(price),
                    "commission": money(fee),
                    "slippage": money(impact),
                }
            )
            trades.append(
                {
                    "entered_at": str(entry_date),
                    "exited_at": bar.date,
                    "net_pnl": money(quantity * price - fee - entry_cost),
                }
            )
            quantity = Decimal(0)
        if quantity:
            invested += 1
        equity = cash + quantity * closes[index]
        exact_equities.append(equity)
        peak = max(peak, equity)
        drawdown = (peak - equity) / peak * 100
        worst = max(worst, drawdown)
        curve.append(
            {
                "date": bar.date,
                "equity": money(equity),
                "cash": money(cash),
                "position_value": money(quantity * closes[index]),
                "drawdown_pct": str(drawdown.quantize(Decimal(".0001"))),
            }
        )
        pending = None if reference else action(index, quantity > 0)
        pending_date = bar.date
    final = cash + quantity * closes[last]
    returns = [(b - a) / a for a, b in zip(exact_equities, exact_equities[1:], strict=False)]
    sharpe, sortino = risk_ratios(returns, len(trades))
    elapsed = (day(end) - day(start)).days
    with localcontext() as ctx:
        ctx.prec = 28
        cagr = (
            ((final / initial) ** (Decimal("365.25") / elapsed) - 1) * 100
            if elapsed >= 365 and final > 0
            else None
        )
    return {
        "start": start,
        "end": end,
        "sessions": len(curve),
        "initial": money(initial),
        "final": money(final),
        "return_pct": str(((final / initial - 1) * 100).quantize(Decimal(".0001"))),
        "max_drawdown_pct": str(worst.quantize(Decimal(".0001"))),
        "commission": money(commission),
        "slippage": money(slippage),
        "total_costs": money(commission + slippage),
        "closed_trades": len(trades),
        "exposure_pct": money(Decimal(invested) / len(curve) * 100),
        "sharpe": None if sharpe is None else money(sharpe),
        "sortino": None if sortino is None else money(sortino),
        "ratio_reason": ""
        if sharpe is not None and sortino is not None
        else (
            "Ratios need ≥60 sessions, ≥2 closed trades and nonzero relevant "
            "deviation. Zero reference rate; 252 synthetic sessions/year."
        ),
        "cagr": None if cagr is None else money(cagr),
        "cagr_reason": ""
        if cagr is not None
        else "At least 365 calendar days and positive terminal equity are required.",
        "ended_open": quantity > 0,
        "dropped_final_signal": pending is not None,
        "curve": curve,
        "fills": fills,
        "trades": trades,
        "rejected": rejected,
    }


def experiment(spec: Specification, bars: list[Bar], sessions: list[str]) -> dict[str, object]:
    validate(spec, bars, sessions)
    dates = [b.date for b in bars]
    development_end = dates[dates.index(spec.split) - 1]
    return {
        "specification": asdict(spec),
        "development": segment(spec, bars, spec.start, development_end),
        "held_out": segment(spec, bars, spec.split, spec.end),
        "development_reference": segment(spec, bars, spec.start, development_end, reference=True),
        "held_out_reference": segment(spec, bars, spec.split, spec.end, reference=True),
        "warmup_sessions": spec.slow + 1,
        "limitations": [
            (
                "Synthetic prices and synthetic weekday calendar: no evidence of real "
                "investment returns."
            ),
            "Flat restart at each segment; prior bars warm indicators only.",
            "Fixed adverse slippage, no liquidity, spread, tax or partial-fill model.",
            "Open positions are marked at final close without assuming a terminal sale.",
            "Repeated inspection contaminates a held-out interval; all runs remain recorded.",
        ],
    }
