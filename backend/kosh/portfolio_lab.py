"""Read-only, causal multi-asset daily experiments with an explicit data contract.

This extends the lab without changing the legacy single-instrument engine. Starting
positions are hypothetical window-start resources, never reconstructed account history.
"""

import csv
import hashlib
import io
import json
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import Any, Literal
from zoneinfo import ZoneInfo

from kosh.common import DomainError, day, decimal, money
from kosh.portfolio_metrics import return_metrics
from kosh.strategy_dsl import StrategyDefinition, indicator_series, resolve

ENGINE_VERSION = "kosh-portfolio-daily-1.2"
FAMILIES = ("sma", "rebalance")
PRICE_COLUMNS = ("date", "instrument", "open", "close")


@dataclass(frozen=True)
class PriceBar:
    date: str
    instrument: str
    open: str
    close: str
    available_at: str = ""


@dataclass(frozen=True)
class Dataset:
    id: str
    revision: str
    source_url: str
    license: str
    calendar: str
    adjustment: str
    synthetic: bool
    sessions: tuple[str, ...]
    bars: tuple[PriceBar, ...]
    currency: str = "INR"
    captured_at: str = ""
    actions_complete: bool = False


@dataclass(frozen=True)
class Cashflow:
    date: str
    amount: str


@dataclass(frozen=True)
class PortfolioSpec:
    start: str
    end: str
    initial_cash: str
    initial_positions: dict[str, str]
    target_weights: dict[str, str]
    validation_start: str | None = None
    as_of: str | None = None
    strategy: dict[str, Any] | None = None
    goal_id: str | None = None
    fast: int = 5
    slow: int = 20
    commission_bps: str = "10"
    slippage_bps: str = "5"
    rebalance: Literal["monthly", "quarterly"] = "monthly"
    cashflows: tuple[Cashflow, ...] = ()
    quantity_steps: dict[str, str] = field(default_factory=dict)
    code_revision: str = "working-tree"
    starting_resources: str = "hypothetical window-start positions; not account history"


def dataset_hash(dataset: Dataset) -> str:
    payload = json.dumps(asdict(dataset), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def load_price_csv(text: str, manifest: dict[str, object]) -> Dataset:
    """Explicit user-licensed daily import. No network, inferred calendar or adjustments.

    The caller must retain the original bytes/manifest as an immutable source edition.
    A declaration is provenance, not independent verification of market-data rights.
    """
    if len(text.encode()) > 4_000_000:
        raise DomainError("Daily price files must be at most 4 MB.")
    required = ("id", "revision", "source_url", "license", "calendar", "adjustment", "captured_at")
    if any(not isinstance(manifest.get(k), str) or not str(manifest[k]).strip() for k in required):
        raise DomainError(
            "Supply source, revision, license, calendar, adjustment and capture time."
        )
    sessions = manifest.get("sessions")
    if not isinstance(sessions, list) or not all(isinstance(s, str) for s in sessions):
        raise DomainError("Supply the explicit ordered exchange-session calendar in the manifest.")
    if manifest.get("currency") != "INR":
        raise DomainError(
            "This daily execution contract supports INR only; no implicit FX conversion."
        )
    adjustment = str(manifest["adjustment"])
    synthetic = manifest.get("synthetic") is True
    if synthetic:
        if adjustment != "synthetic-no-corporate-actions":
            raise DomainError("Synthetic prices need the synthetic adjustment declaration.")
    elif (
        adjustment != "unadjusted-actions-attested-none"
        or manifest.get("actions_complete") is not True
    ):
        raise DomainError(
            "Real execution currently needs unadjusted prices and an explicit complete no-actions "
            "attestation for this window. Adjusted execution and corporate-action modeling "
            "are unsupported."
        )
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
        if tuple(reader.fieldnames or ()) != PRICE_COLUMNS:
            raise DomainError("Use exactly date,instrument,open,close headers in that order.")
        bars = []
        for row in reader:
            if None in row or any(row.get(k) is None for k in PRICE_COLUMNS):
                raise DomainError("Every daily price row must have four fields.")
            bars.append(PriceBar(*(row[k].strip() for k in PRICE_COLUMNS)))
            if len(bars) > 20_000:
                raise DomainError("At most 20,000 daily bars are supported.")
    except (csv.Error, UnicodeError) as exc:
        raise DomainError("The daily price CSV could not be parsed.") from exc
    dataset = Dataset(
        id=str(manifest["id"]),
        revision=str(manifest["revision"]),
        source_url=str(manifest["source_url"]),
        license=str(manifest["license"]),
        calendar=str(manifest["calendar"]),
        adjustment=adjustment,
        synthetic=synthetic,
        sessions=tuple(sessions),
        bars=tuple(bars),
        currency="INR",
        captured_at=str(manifest["captured_at"]),
        actions_complete=manifest.get("actions_complete") is True,
    )
    availability = manifest.get("available_at", {})
    if not isinstance(availability, dict) or any(
        not isinstance(v, str) for v in availability.values()
    ):
        raise DomainError("Information availability must map bar identities to dated timestamps.")
    dataset = Dataset(
        **{
            **asdict(dataset),
            "bars": tuple(
                PriceBar(
                    b.date,
                    b.instrument,
                    b.open,
                    b.close,
                    availability.get(f"{b.date}:{b.instrument}", ""),
                )
                for b in dataset.bars
            ),
        }
    )
    _validate_dataset(dataset)
    return dataset


def _validate_dataset(dataset: Dataset) -> None:
    if not dataset.sessions or len(dataset.sessions) > 10_000:
        raise DomainError("Supply between one and 10,000 explicit trading sessions.")
    if list(dataset.sessions) != sorted(set(dataset.sessions)):
        raise DomainError("Calendar sessions must be unique and increasing.")
    for session in dataset.sessions:
        day(session)
    if dataset.currency != "INR":
        raise DomainError("Only INR experiments are supported.")
    if not all(
        (dataset.id, dataset.revision, dataset.license, dataset.source_url, dataset.calendar)
    ):
        raise DomainError("Dataset provenance and usage-rights declaration are required.")
    if dataset.synthetic:
        if dataset.adjustment != "synthetic-no-corporate-actions":
            raise DomainError("Unsupported synthetic adjustment policy.")
    elif dataset.adjustment != "unadjusted-actions-attested-none" or not dataset.actions_complete:
        raise DomainError("Corporate actions must be explicitly resolved before real execution.")
    keys = [(b.date, b.instrument) for b in dataset.bars]
    if keys != sorted(set(keys)) or not keys:
        raise DomainError("Daily bars must be unique and ordered by date, then instrument.")
    if len(keys) > 20_000:
        raise DomainError("At most 20,000 daily bars are supported.")
    captured = None
    if dataset.captured_at:
        try:
            captured = datetime.fromisoformat(dataset.captured_at)
            if captured.tzinfo is None:
                raise ValueError
        except ValueError as exc:
            raise DomainError("Supply a valid timezone-aware dataset capture timestamp.") from exc
    elif not dataset.synthetic:
        raise DomainError("Real dataset editions require an explicit capture timestamp.")
    for bar in dataset.bars:
        if bar.date not in dataset.sessions or not bar.instrument or len(bar.instrument) > 100:
            raise DomainError("A daily bar is off-calendar or has an invalid instrument identity.")
        if captured and captured < datetime.fromisoformat(f"{bar.date}T15:30:00+05:30"):
            raise DomainError(
                "A daily close cannot be captured before its economic session closes."
            )
        if bar.available_at:
            try:
                available = datetime.fromisoformat(bar.available_at)
                if available.tzinfo is None or available.date().isoformat() < bar.date:
                    raise ValueError
            except ValueError as exc:
                raise DomainError(
                    "Use timezone-aware information-availability timestamps "
                    "after the economic date."
                ) from exc
        if decimal(bar.open) <= 0 or decimal(bar.close) <= 0:
            raise DomainError("Daily prices must be positive finite decimals.")


def validate_portfolio(spec: PortfolioSpec, dataset: Dataset) -> None:
    _validate_dataset(dataset)
    if not 2 <= spec.fast < spec.slow <= 100:
        raise DomainError("Use integer SMA periods with 2 ≤ fast < slow ≤ 100.")
    if spec.start not in dataset.sessions or spec.end not in dataset.sessions:
        raise DomainError("Experiment endpoints must be explicit recorded calendar sessions.")
    first, last = dataset.sessions.index(spec.start), dataset.sessions.index(spec.end)
    if first <= spec.slow or last <= first:
        raise DomainError(
            "Provide slow-period-plus-one warmup sessions and at least two run sessions."
        )
    if spec.as_of and day(spec.end) > day(spec.as_of):
        raise DomainError("Execution window extends beyond the experiment as-of date.")
    if spec.validation_start:
        if spec.validation_start not in dataset.sessions:
            raise DomainError("Validation start must be a recorded session.")
        split = dataset.sessions.index(spec.validation_start)
        if split < first + 2 or split > last - 1:
            raise DomainError("Development and validation each need at least two sessions.")
    if spec.rebalance not in {"monthly", "quarterly"}:
        raise DomainError("Use monthly or quarterly calendar rebalancing.")
    instruments = set(spec.target_weights)
    if not 1 <= len(instruments) <= 10 or set(spec.initial_positions) - instruments:
        raise DomainError("Choose one to ten assets; every starting holding needs a target weight.")
    weights = [decimal(w, nonnegative=True) for w in spec.target_weights.values()]
    if not 0 < sum(weights) <= 1:
        raise DomainError("Target weights must total greater than zero and at most 100%.")
    if decimal(spec.initial_cash, nonnegative=True) > 100_000_000:
        raise DomainError("Initial cash is capped at INR 10 crore.")
    for instrument in instruments:
        units = decimal(spec.initial_positions.get(instrument, "0"), nonnegative=True)
        step = decimal(spec.quantity_steps.get(instrument, "1"))
        if step not in {Decimal("1"), Decimal("0.1"), Decimal("0.01"), Decimal("0.001")}:
            raise DomainError("Use a supported explicit non-margin unit increment.")
        if units % step:
            raise DomainError("Starting holdings must respect their unit increment.")
    if set(spec.quantity_steps) - instruments:
        raise DomainError("Unit increments must belong to the chosen assets.")
    for cost in (spec.commission_bps, spec.slippage_bps):
        if not 0 <= decimal(cost) <= 100:
            raise DomainError("Each execution cost must be between zero and 100 basis points.")
    if len(spec.cashflows) > 500:
        raise DomainError("At most 500 declared external cashflows are supported.")
    for flow in spec.cashflows:
        if flow.date not in dataset.sessions[first : last + 1]:
            raise DomainError("Each declared cashflow must occur inside the execution window.")
        decimal(flow.amount)
    definition = StrategyDefinition.from_dict(spec.strategy) if spec.strategy else None
    if definition and first < definition.warmup:
        raise DomainError("Provide the rule definition’s full warmup before the run.")
    available = {(b.date, b.instrument) for b in dataset.bars}
    required = {
        (session, instrument)
        for session in dataset.sessions[0 if definition else first - spec.slow - 1 : last + 1]
        for instrument in instruments
    }
    for bar in dataset.bars:
        if (bar.date, bar.instrument) in required and bar.available_at:
            available_at = datetime.fromisoformat(bar.available_at).astimezone(
                ZoneInfo("Asia/Kolkata")
            )
            decision_close = datetime.fromisoformat(f"{bar.date}T15:30:00+05:30")
            if available_at > decision_close:
                raise DomainError(
                    "Delayed/revised data was unavailable at the decision close; "
                    "choose another edition/window."
                )
    if required - available:
        raise DomainError(
            "Missing daily bars in warmup or run window. No forward-fill, delayed fill or "
            "delisting assumption is permitted; repair coverage or choose another window."
        )


def _simulate(spec: PortfolioSpec, dataset: Dataset, family: str) -> dict[str, object]:
    bars = {(b.date, b.instrument): b for b in dataset.bars}
    sessions = dataset.sessions
    first, last = sessions.index(spec.start), sessions.index(spec.end)
    assets = sorted(spec.target_weights)
    weights = {a: decimal(spec.target_weights[a]) for a in assets}
    steps = {a: decimal(spec.quantity_steps.get(a, "1")) for a in assets}
    holdings = {a: decimal(spec.initial_positions.get(a, "0")) for a in assets}
    cash = decimal(spec.initial_cash)
    fee_rate, slip_rate = decimal(spec.commission_bps) / 10_000, decimal(spec.slippage_bps) / 10_000
    closes = {
        a: [decimal(bars[s, a].close) if (s, a) in bars else Decimal(0) for s in sessions]
        for a in assets
    }
    definition = StrategyDefinition.from_dict(spec.strategy) if family == "rules" else None
    series = (
        {
            a: {
                i.name: indicator_series(i.kind, closes[a], i.period) for i in definition.indicators
            }
            for a in assets
        }
        if definition
        else {}
    )
    cumulative_flows = commission = slippage = Decimal(0)
    initial = cash + sum(holdings[a] * decimal(bars[spec.start, a].open) for a in assets)
    if initial <= 0:
        raise DomainError("Starting resources must have a positive known INR value.")
    peak = Decimal(100)
    fund_units = initial
    worst_drawdown = Decimal(0)
    traded_notional = exposure_sum = equity_sum = Decimal(0)
    curve: list[dict[str, object]] = []
    fills: list[dict[str, str]] = []
    rejected: list[str] = []
    pending: dict[str, Decimal] = {}
    pending_rule = ""
    pending_date = sessions[first - 1]

    def target(index: int, mode: str) -> dict[str, Decimal]:
        equity = cash + sum(holdings[a] * closes[a][index] for a in assets)
        chosen: dict[str, Decimal] = {}
        for asset in assets:
            desired = weights[asset]
            if mode == "rules":
                assert definition is not None
                condition = definition.exit if holdings[asset] > 0 else definition.entry
                if resolve(condition, series[asset], closes[asset], index) is True:
                    chosen[asset] = (
                        Decimal(0)
                        if holdings[asset] > 0
                        else (
                            equity * desired / closes[asset][index] / steps[asset]
                        ).to_integral_value(rounding=ROUND_FLOOR)
                        * steps[asset]
                    )
            elif mode == "sma":
                previous_fast = sum(closes[asset][index - spec.fast : index]) / spec.fast
                previous_slow = sum(closes[asset][index - spec.slow : index]) / spec.slow
                current_fast = sum(closes[asset][index - spec.fast + 1 : index + 1]) / spec.fast
                current_slow = sum(closes[asset][index - spec.slow + 1 : index + 1]) / spec.slow
                cross_up = previous_fast <= previous_slow and current_fast > current_slow
                cross_down = previous_fast >= previous_slow and current_fast < current_slow
                if cross_down and holdings[asset] > 0:
                    chosen[asset] = Decimal(0)
                elif cross_up and holdings[asset] == 0:
                    chosen[asset] = (
                        equity * desired / closes[asset][index] / steps[asset]
                    ).to_integral_value(rounding=ROUND_FLOOR) * steps[asset]
            else:
                chosen[asset] = (
                    equity * desired / closes[asset][index] / steps[asset]
                ).to_integral_value(rounding=ROUND_FLOOR) * steps[asset]
        return chosen

    # This window-start decision is known before the first execution. All three
    # runs receive identical declared holdings/cash; their rules may then differ.
    pending = target(first - 1, family)
    pending_rule = (
        definition.describe()
        if definition
        else "prior-close SMA crossover"
        if family == "sma"
        else "window-start target weights"
    )
    for index in range(first, last + 1):
        session = sessions[index]
        flow = sum((decimal(f.amount) for f in spec.cashflows if f.date == session), Decimal(0))
        if cash + flow < 0:
            raise DomainError(
                "A declared withdrawal exceeds spendable cash; no automatic sale or margin."
            )
        before_flow = cash + sum(holdings[a] * decimal(bars[session, a].open) for a in assets)
        if before_flow + flow <= 0:
            raise DomainError("A withdrawal cannot empty all experiment resources.")
        # External money creates/redeems units at the observable opening valuation;
        # it is not counted as investment gain. Execution fees then reduce unit NAV.
        if flow:
            fund_units += flow / (before_flow / fund_units)
        cash += flow
        cumulative_flows += flow
        session_fills: list[dict[str, str]] = []
        # Sell before buy; stable identity ordering makes cash-constrained fills reproducible.
        deltas = {a: qty - holdings[a] for a, qty in pending.items()}
        for asset in sorted(deltas, key=lambda a: (deltas[a] >= 0, a)):
            delta = deltas[asset]
            quoted = decimal(bars[session, asset].open)
            if delta == 0:
                continue
            if delta < 0:
                units = min(-delta, holdings[asset])
                price = quoted * (1 - slip_rate)
                fee = units * price * fee_rate
                impact = units * (quoted - price)
                cash += units * price - fee
                holdings[asset] -= units
                side = "sale"
            else:
                price = quoted * (1 + slip_rate)
                affordable = (cash / (price * (1 + fee_rate)) / steps[asset]).to_integral_value(
                    rounding=ROUND_FLOOR
                ) * steps[asset]
                units = min(delta, affordable)
                if units <= 0:
                    rejected.append(
                        f"{session}: {asset} purchase unaffordable at its unit increment."
                    )
                    continue
                if units < delta:
                    rejected.append(
                        f"{session}: {asset} purchase clipped to available non-margin cash."
                    )
                fee = units * price * fee_rate
                impact = units * (price - quoted)
                cash -= units * price + fee
                holdings[asset] += units
                side = "purchase"
            traded_notional += units * price
            commission += fee
            slippage += impact
            fill = {
                "date": session,
                "signal_date": pending_date,
                "instrument": asset,
                "side": side,
                "quantity": str(units),
                "quoted_open": str(quoted),
                "fill_price": str(price),
                "commission": money(fee),
                "slippage": money(impact),
                "rule": pending_rule,
            }
            session_fills.append(fill)
            fills.append(fill)
        equity = cash + sum(holdings[a] * closes[a][index] for a in assets)
        normalized = equity / fund_units * 100
        peak = max(peak, normalized)
        drawdown = (peak - normalized) / peak * 100
        worst_drawdown = max(worst_drawdown, drawdown)
        equity_sum += equity
        exposure_sum += (equity - cash) / equity
        pending_date = session
        pending_rule = definition.describe() if definition else "prior-close SMA crossover"
        if family in {"sma", "rules"}:
            pending = target(index, family)
        elif family == "rebalance" and index < last:
            current, following = day(session), day(sessions[index + 1])
            changed = (current.year, current.month) != (following.year, following.month)
            quarterly = following.month in {1, 4, 7, 10}
            pending = (
                target(index, family)
                if changed and (spec.rebalance == "monthly" or quarterly)
                else {}
            )
            pending_rule = f"{spec.rebalance} target weights, previous session close"
        else:
            pending = {}
        curve.append(
            {
                "date": session,
                "equity": money(equity),
                "cash": money(cash),
                "positions": {a: str(holdings[a]) for a in assets},
                "external_flow": money(flow),
                "cumulative_external_flow": money(cumulative_flows),
                "flow_adjusted_index": str(normalized),
                "orders": session_fills,
                "next_orders": {a: str(q) for a, q in pending.items()},
                "next_rule": pending_rule if pending else "",
                "drawdown_pct": str(drawdown.quantize(Decimal("0.0001"))),
                "marked_at": "recorded session close",
            }
        )
    daily_returns = [
        Decimal(str(point["flow_adjusted_index"]))
        / Decimal(str(curve[n - 1]["flow_adjusted_index"]))
        - 1
        if n
        else Decimal(str(point["flow_adjusted_index"])) / 100 - 1
        for n, point in enumerate(curve)
    ]
    segments = {}
    if spec.validation_start:
        split = next(n for n, point in enumerate(curve) if point["date"] == spec.validation_start)
        for name, start, end in (("development", 0, split), ("validation", split, len(curve))):
            segments[name] = {
                **return_metrics(daily_returns[start:end]),
                "start": curve[start]["date"],
                "end": curve[end - 1]["date"],
                "status": "disclosed_regression_segment",
                "scope": "same frozen strategy; no tuning on validation; "
                "not a fresh sealed evaluation",
            }
    final = Decimal(str(curve[-1]["equity"]))
    return {
        "family": family,
        "evaluation_segments": segments,
        "return_metrics": return_metrics(daily_returns),
        "mean_exposure_pct": str((exposure_sum * 100 / len(curve)).quantize(Decimal("0.0001"))),
        "turnover_pct": str(
            (traded_notional * len(curve) / equity_sum * 100).quantize(Decimal("0.0001"))
        ),
        "initial": money(initial),
        "final": money(final),
        "external_flows": money(cumulative_flows),
        "net_change_excluding_flows": money(final - initial - cumulative_flows),
        "commission": money(commission),
        "slippage": money(slippage),
        "total_costs": money(commission + slippage),
        "max_drawdown_pct": str(worst_drawdown.quantize(Decimal("0.0001"))),
        "flow_adjusted_return_pct": str(
            (Decimal(str(curve[-1]["flow_adjusted_index"])) - 100).quantize(Decimal("0.0001"))
        ),
        "curve": curve,
        "fills": fills,
        "rejected": rejected,
        "dropped_final_signal": bool(pending),
        "metrics_scope": "hypothetical daily simulation, not actual account performance",
    }


def run_comparison(spec: PortfolioSpec, dataset: Dataset) -> dict[str, object]:
    """Run exactly two families and one baseline against the same frozen resources."""
    validate_portfolio(spec, dataset)
    config = asdict(spec)
    families = [*FAMILIES, *(["rules"] if spec.strategy else [])]
    start = dataset.sessions.index(spec.start)
    end = dataset.sessions.index(spec.end)
    validation_count = (
        end - dataset.sessions.index(spec.validation_start) + 1 if spec.validation_start else 0
    )
    stress_fee = decimal(spec.commission_bps) + 5
    stress_slip = decimal(spec.slippage_bps) + 5
    stress: dict[str, Any] = {"status": "outside_cost_limits"}
    if max(stress_fee, stress_slip) <= 100:
        stressed = replace(spec, commission_bps=str(stress_fee), slippage_bps=str(stress_slip))
        summaries: dict[str, Any] = {}
        for family in [*families, "buy_hold"]:
            try:
                variant = _simulate(stressed, dataset, family)
            except DomainError as exc:
                summaries["baseline" if family == "buy_hold" else family] = {"error": str(exc)}
            else:
                summaries["baseline" if family == "buy_hold" else family] = {
                    key: variant[key]
                    for key in ("final", "flow_adjusted_return_pct", "evaluation_segments")
                }
        stress = {
            "status": "evaluated",
            "commission_bps": str(stress_fee),
            "slippage_bps": str(stress_slip),
            "families": summaries,
        }
    result: dict[str, object] = {
        "evidence_quality": {
            "version": 1,
            "coverage": {"valued_sessions": end - start + 1, "assets": len(spec.target_weights)},
            "warmup": {
                "available_sessions": start,
                "required_sessions": max(
                    spec.slow + 1,
                    StrategyDefinition.from_dict(spec.strategy).warmup if spec.strategy else 0,
                ),
            },
            "validation": {"start": spec.validation_start, "sessions": validation_count},
            "holdout": "disclosed_synthetic" if dataset.synthetic else "no_independent_holdout",
            "benchmark": "same_window_resources_and_costs",
            "cost_sensitivity": stress,
        },
        "status": "completed",
        "engine_version": ENGINE_VERSION,
        "specification": config,
        "dataset": {
            "id": dataset.id,
            "revision": dataset.revision,
            "hash": dataset_hash(dataset),
            "source_url": dataset.source_url,
            "license": dataset.license,
            "synthetic": dataset.synthetic,
            "calendar": dataset.calendar,
            "adjustment": dataset.adjustment,
            "currency": dataset.currency,
            "captured_at": dataset.captured_at,
            "start": spec.start,
            "end": spec.end,
        },
        "families": {family: _simulate(spec, dataset, family) for family in families},
        "baseline": _simulate(spec, dataset, "buy_hold"),
        "warnings": [
            "Starting positions are declared hypothetical resources at the selected window start; "
            "current holdings are not treated as historical account holdings.",
            "Close-derived orders execute no earlier than the next recorded session open. "
            "Costs are assumptions; taxes, impact and settlement are not modeled.",
            "No future profitability is established by these results.",
        ]
        + (
            ["Synthetic prices demonstrate the engine; no exchange-market validation."]
            if dataset.synthetic
            else []
        ),
    }
    result["result_hash"] = hashlib.sha256(
        json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return result


def synthetic_dataset(instruments: list[str] | None = None) -> Dataset:
    """Frozen deterministic authored corpus, visibly distinct from exchange data."""
    assets = sorted(set(instruments or ["KOSH-EQUITY", "KOSH-GOLD"]))
    if not assets or len(assets) > 10:
        raise DomainError("Choose one to ten synthetic sample instruments.")
    sessions: list[str] = []
    current = date(2025, 1, 1)
    while len(sessions) < 460:
        if current.weekday() < 5:
            sessions.append(current.isoformat())
        current += timedelta(days=1)
    bars = []
    for index, session in enumerate(sessions):
        for offset, asset in enumerate(assets):
            triangle = Decimal((index + 7 * offset) % 48)
            triangle = triangle if triangle < 24 else 48 - triangle
            close = Decimal(100 + offset * 35) + Decimal(index) / 20 + triangle
            quoted_open = close + Decimal((index % 5) - 2) / 10
            bars.append(PriceBar(session, asset, str(quoted_open), str(close)))
    return Dataset(
        "kosh-authored-portfolio-v1",
        "1",
        "urn:kosh:authored:portfolio-v1",
        "Kosh-authored synthetic fixture; reusable with repository license",
        "synthetic-weekdays-v1 (not NSE/BSE)",
        "synthetic-no-corporate-actions",
        True,
        tuple(sessions),
        tuple(bars),
        captured_at="2026-10-27T00:00:00Z",
        actions_complete=True,
    )
