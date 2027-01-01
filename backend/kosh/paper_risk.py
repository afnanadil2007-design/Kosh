"""Pure projected policy for isolated, INR, long-only paper accounts.

SELL is subject to holdings, freshness and policy checks. Pending sales neither fund
purchases nor reduce exposure until filled; pending purchases reserve their worst cost.
"""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Policy:
    max_order_notional: Decimal = Decimal("1000000")
    max_position_fraction: Decimal = Decimal("1")
    max_gross_fraction: Decimal = Decimal("1")
    max_drawdown_fraction: Decimal = Decimal(".20")
    fee_bps: Decimal = Decimal("10")
    halted: bool = False
    max_open_positions: int = 10


@dataclass(frozen=True)
class AccountState:
    cash: Decimal
    positions: dict[str, Decimal]
    prices: dict[str, Decimal]
    steps: dict[str, Decimal]
    market_date: str
    high_water: Decimal
    currency: str = "INR"


@dataclass(frozen=True)
class Proposal:
    instrument: str
    side: str
    quantity: Decimal


@dataclass(frozen=True)
class PendingOrder:
    instrument: str
    side: str
    quantity: Decimal
    price: Decimal
    fee: Decimal


@dataclass(frozen=True)
class Decision:
    approved: bool
    reasons: tuple[str, ...]
    equity: str | None
    reserved_cash: str


def reserved_cash(pending: list[PendingOrder]) -> Decimal:
    """Cash kept aside for buys that are still open, with their fees."""
    return sum((p.quantity * p.price + p.fee for p in pending if p.side == "buy"), Decimal(0))


def assess(
    state: AccountState, proposal: Proposal, policy: Policy, pending: list[PendingOrder], as_of: str
) -> Decision:
    reasons = []
    if state.currency != "INR":
        reasons.append("unsupported_currency")
    if state.market_date != as_of:
        reasons.append("stale_or_future_state")
    if policy.halted:
        reasons.append("kill_switch")
    required = set(state.positions) | {proposal.instrument} | {p.instrument for p in pending}
    if any(a not in state.prices or state.prices[a] <= 0 for a in required):
        return Decision(False, (*reasons, "unknown_equity"), None, "0")
    equity = state.cash + sum((q * state.prices[a] for a, q in state.positions.items()), Decimal(0))
    if equity <= 0 or state.cash < 0 or any(q < 0 for q in state.positions.values()):
        reasons.append("invalid_account_state")
    if state.high_water <= 0 or equity <= state.high_water * (1 - policy.max_drawdown_fraction):
        reasons.append("drawdown_halt")
    quantity, asset = proposal.quantity, proposal.instrument
    step = state.steps.get(asset)
    if not quantity.is_finite() or quantity <= 0 or not step or quantity % step:
        return Decision(False, (*reasons, "unit_increment"), str(equity), "0")
    if proposal.side not in {"buy", "sell"}:
        return Decision(False, (*reasons, "unsupported_side"), str(equity), "0")
    price = state.prices[asset]
    notional = price * quantity
    if notional > policy.max_order_notional:
        reasons.append("order_limit")
    reserved = reserved_cash(pending)
    pending_units = sum(
        (p.quantity for p in pending if p.instrument == asset and p.side == "sell"), Decimal(0)
    )
    if proposal.side == "sell" and quantity + pending_units > state.positions.get(
        asset, Decimal(0)
    ):
        reasons.append("insufficient_held_units")
    fee = notional * policy.fee_bps / 10000
    if proposal.side == "buy" and notional + fee + reserved > state.cash:
        reasons.append("insufficient_cash")
    # Risk limits reserve pending buys but never assume an unfilled sale will succeed.
    projected = dict(state.positions)
    for order in pending:
        if order.side == "buy":
            projected[order.instrument] = (
                projected.get(order.instrument, Decimal(0)) + order.quantity
            )
    projected[asset] = projected.get(asset, Decimal(0)) + (
        quantity if proposal.side == "buy" else -quantity
    )
    if sum(q > 0 for q in projected.values()) > policy.max_open_positions:
        reasons.append("position_count_limit")
    resulting_equity = equity - fee - sum((p.fee for p in pending if p.side == "buy"), Decimal(0))
    if resulting_equity <= 0:
        reasons.append("invalid_projected_equity")
    else:
        if (
            max((q * state.prices[a] for a, q in projected.items()), default=Decimal(0))
            > resulting_equity * policy.max_position_fraction
        ):
            reasons.append("position_limit")
        if (
            sum((q * state.prices[a] for a, q in projected.items()), Decimal(0))
            > resulting_equity * policy.max_gross_fraction
        ):
            reasons.append("gross_limit")
    return Decision(not reasons, tuple(reasons), str(equity), str(reserved))
