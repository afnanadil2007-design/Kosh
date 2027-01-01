"""The short version of one finished strategy test.

A test's full record is frozen and large. The Studio, the assistant and the list of earlier tests
all read this report of it instead, so they can't disagree about a name or a figure.
"""

from decimal import Decimal
from typing import Any, Literal

from kosh.api_types import Contract
from kosh.common import DomainError, day, money
from kosh.instruments import short_name
from kosh.strategy_dsl import READY, StrategyDefinition, builtins, crossover

LineId = Literal["rules", "sma", "rebalance", "baseline"]
HOLDING = "Buy and hold"


class Fall(Contract):
    """The deepest drop: how far, from which high, and the day it was lowest."""

    pct: str
    high: str | None = None
    low: str | None = None


class LineReport(Contract):
    line: LineId
    name: str
    final: str
    return_pct: str
    costs: str
    trades: int
    fall: Fall
    # The last stretch of the test on its own, and the ending with higher trading costs.
    check_return_pct: str | None = None
    costlier_final: str | None = None


class StrategyReport(Contract):
    rule_id: str | None
    rule: str
    plain: str
    prices: str
    synthetic: bool
    start: str
    end: str
    days: int
    initial: str
    fee_pct: str
    gap_pct: str
    costlier_fee_pct: str | None = None
    costlier_gap_pct: str | None = None
    check_from: str | None = None
    # The tested rule comes first and simply holding comes last.
    lines: list[LineReport]


class StrategyRun(Contract):
    """One entry in the list of tests. The full record is read separately, by its identity."""

    id: str
    status: Literal["running", "completed", "failed", "cancelled"]
    created_at: str
    error: str | None
    report: StrategyReport | None


def _percent(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.0001")))


def _from_points(basis_points: str | None) -> str | None:
    """The engine takes basis points, 100 to a percent."""
    return None if basis_points is None else format(Decimal(basis_points) / 100, "f")


def _indexes(segment: dict[str, Any]) -> list[tuple[str, Decimal]]:
    """Growth from 100, with money paid in or out already removed."""
    curve = segment["curve"]
    if any("flow_adjusted_index" not in point for point in curve):
        return []
    return [(point["date"], Decimal(point["flow_adjusted_index"])) for point in curve]


def deepest_fall(segment: dict[str, Any]) -> Fall:
    worst, found, points = Decimal(0), Fall(pct=segment["max_drawdown_pct"]), _indexes(segment)
    if not points:
        return found
    high = (points[0][0], Decimal(100))
    for date, index in points:
        if index >= high[1]:
            high = (date, index)
        fall = (high[1] - index) / high[1]
        if fall > worst:
            worst = fall
            found = Fall(pct=segment["max_drawdown_pct"], high=high[0], low=date)
    return found


def _check_return(segment: dict[str, Any], check_from: str | None) -> str | None:
    points = _indexes(segment)
    before = [index for date, index in points if check_from and date < check_from]
    return _percent((points[-1][1] / before[-1] - 1) * 100) if before else None


def rule_of(specification: dict[str, Any], saved_name: str | None) -> tuple[str | None, str, str]:
    """The tested rule's identity, name and plain wording."""
    definition = specification.get("strategy")
    fast, slow = specification.get("fast", 5), specification.get("slow", 20)
    tested = definition or crossover(fast, slow)
    plain = StrategyDefinition.from_dict(tested).explain()
    for key, ready in builtins().items():
        if ready == tested:
            return key, READY[key], plain
    if definition is None:
        return None, f"Trend rule, {fast} and {slow} days", plain
    return specification.get("strategy_id"), saved_name or "Your rule", plain


def report(
    specification: dict[str, Any], result: dict[str, Any], saved_name: str | None = None
) -> StrategyReport:
    families, dataset = result["families"], result["dataset"]
    evidence = result.get("evidence_quality") or {}
    stress = evidence.get("cost_sensitivity") or {}
    check_from = specification.get("validation_start")
    rule_id, rule, plain = rule_of(specification, saved_name)
    fast, slow = specification.get("fast", 5), specification.get("slow", 20)

    def line(key: LineId, name: str, segment: dict[str, Any]) -> LineReport:
        return LineReport(
            line=key,
            name=name,
            final=segment["final"],
            return_pct=segment["flow_adjusted_return_pct"],
            costs=segment["total_costs"],
            trades=len(segment["fills"]),
            fall=deepest_fall(segment),
            check_return_pct=_check_return(segment, check_from),
            costlier_final=((stress.get("families") or {}).get(key) or {}).get("final"),
        )

    lines = []
    if "rules" in families:
        lines.append(line("rules", rule, families["rules"]))
        # The engine always replays its own rule too. It is left out when it is the tested one.
        if crossover(fast, slow) != specification.get("strategy"):
            lines.append(line("sma", f"Trend rule, {fast} and {slow} days", families["sma"]))
    else:
        lines.append(line("sma", rule, families["sma"]))
    cadence = "Quarterly" if specification.get("rebalance") == "quarterly" else "Monthly"
    lines += [
        line("rebalance", f"{cadence} rebalancing", families["rebalance"]),
        line("baseline", HOLDING, result["baseline"]),
    ]
    synthetic = dataset.get("synthetic") is True
    return StrategyReport(
        rule_id=rule_id,
        rule=rule,
        plain=plain,
        prices="Made-up sample prices"
        if synthetic
        else f"{dataset.get('id')} ({dataset.get('revision')})",
        synthetic=synthetic,
        start=specification["start"],
        end=specification["end"],
        days=len(result["baseline"]["curve"]),
        initial=result["baseline"]["initial"],
        fee_pct=_from_points(specification.get("commission_bps")) or "0",
        gap_pct=_from_points(specification.get("slippage_bps")) or "0",
        costlier_fee_pct=_from_points(stress.get("commission_bps")),
        costlier_gap_pct=_from_points(stress.get("slippage_bps")),
        check_from=check_from,
        lines=lines,
    )


def differences(new: StrategyReport, old: StrategyReport) -> list[str]:
    """What else changed between two tests, in the words the form uses."""
    changed = {
        "dates": (new.start, new.end) != (old.start, old.end),
        "prices": new.prices != old.prices,
        "starting money": new.initial != old.initial,
        "trading costs": (new.fee_pct, new.gap_pct) != (old.fee_pct, old.gap_pct),
    }
    return [name for name, different in changed.items() if different]


class SatOut(Contract):
    """What happened to investments on days the rule held none of them.

    Buy and hold never trades after the first day, so its change is exactly the sum of its units
    times each day's price change. That sum splits into days the rule was in and days it was out.
    """

    days: int
    of_days: int
    holding_change: str


def sat_out(specification: dict[str, Any], result: dict[str, Any], key: LineId) -> SatOut | None:
    snapshot = specification.get("dataset_snapshot") or {}
    closes = {(b["instrument"], b["date"]): Decimal(b["close"]) for b in snapshot.get("bars", [])}
    ours = (result["baseline"] if key == "baseline" else result["families"][key])["curve"]
    holding = result["baseline"]["curve"]
    if not closes or len(result["baseline"]["fills"]) > len(holding[0]["orders"]):
        return None
    change, days = Decimal(0), 0
    for before, after, units in zip(ours, ours[1:], holding, strict=False):
        out = [
            asset
            for asset, held in after["positions"].items()
            if not Decimal(held) and not Decimal(before["positions"][asset])
        ]
        days += bool(out)
        for asset in out:
            move = closes[asset, after["date"]] - closes[asset, before["date"]]
            change += Decimal(units["positions"][asset]) * move
    return SatOut(days=days, of_days=len(ours) - 1, holding_change=money(change))


# One day, and everything else a question about a test can ask -------------------


class DayTrade(Contract):
    name: str
    side: Literal["bought", "sold"]
    units: str
    price: str
    fee: str


class StrategyDay(Contract):
    date: str
    # Set when the day asked about had no prices and this is the last one before it.
    asked: str | None = None
    value: str
    cash: str
    below_high_pct: str | None
    trades: list[DayTrade]
    # Units the rule wants to hold from the next day, by name.
    next_orders: dict[str, str]


class StrategyFacts(Contract):
    run: str
    line: LineId
    report: StrategyReport
    bought: int
    sold: int
    first_trade: str | None
    last_trade: str | None
    highest: str | None
    average_invested_pct: str | None
    sat_out: SatOut | None
    day: StrategyDay | None


Moment = Literal["first_trade", "last_trade", "highest", "lowest"]


def _session(curve: list[dict[str, Any]], wanted: str) -> tuple[int, str]:
    """The last day with prices up to the one asked about, and that day in full.

    ``MM-DD`` means the latest such day in the test.
    """
    dates = [point["date"] for point in curve]
    if len(wanted) == 5:
        years = range(int(dates[-1][:4]), int(dates[0][:4]) - 1, -1)
        inside = [f"{y}-{wanted}" for y in years if dates[0] <= f"{y}-{wanted}" <= dates[-1]]
        wanted = inside[0] if inside else ""
    if not dates[0] <= wanted <= dates[-1]:
        first, last = (f"{day(d).day} {day(d):%B %Y}" for d in (dates[0], dates[-1]))
        raise DomainError(f"That test runs from {first} to {last}. Pick a day in between.")
    return max(n for n, date in enumerate(dates) if date <= wanted), wanted


def _one_day(segment: dict[str, Any], wanted: str) -> StrategyDay:
    curve = segment["curve"]
    number, wanted = _session(curve, wanted)
    point = curve[number]
    return StrategyDay(
        date=point["date"],
        asked=wanted if wanted != point["date"] else None,
        value=point["equity"],
        cash=point["cash"],
        below_high_pct=point.get("drawdown_pct"),
        trades=[
            DayTrade(
                name=short_name(fill["instrument"]),
                side="sold" if fill["side"] == "sale" else "bought",
                units=fill["quantity"],
                price=fill["fill_price"],
                fee=fill["commission"],
            )
            for fill in segment["fills"]
            if fill["date"] == point["date"]
        ],
        next_orders={short_name(k): v for k, v in (point.get("next_orders") or {}).items()},
    )


def facts(
    run: dict[str, Any],
    summary: StrategyReport,
    line: LineId | None = None,
    date: str | None = None,
    moment: Moment | None = None,
) -> StrategyFacts:
    chosen = next((item for item in summary.lines if item.line == line), None)
    if line is not None and chosen is None:
        raise DomainError("That test doesn’t have the line you asked about.")
    chosen = chosen or summary.lines[0]
    result = run["result"]
    is_holding = chosen.line == "baseline"
    segment = result["baseline"] if is_holding else result["families"][chosen.line]
    fills, points = segment["fills"], _indexes(segment)
    highest = max(points, key=lambda point: point[1])[0] if points else None
    moments = {
        "first_trade": fills[0]["date"] if fills else None,
        "last_trade": fills[-1]["date"] if fills else None,
        "highest": highest,
        "lowest": chosen.fall.low,
    }
    if moment is not None:
        date = moments[moment]
        if date is None:
            raise DomainError("There is no such day in that test.")
    return StrategyFacts(
        run=run["id"],
        line=chosen.line,
        report=summary,
        bought=sum(fill["side"] != "sale" for fill in fills),
        sold=sum(fill["side"] == "sale" for fill in fills),
        first_trade=moments["first_trade"],
        last_trade=moments["last_trade"],
        highest=highest,
        average_invested_pct=segment.get("mean_exposure_pct"),
        sat_out=None if is_holding else sat_out(run["specification"], result, chosen.line),
        day=_one_day(segment, date) if date else None,
    )
