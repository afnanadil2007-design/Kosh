"""A practice account in plain terms, for the page and the assistant alike.

Everything is worked out at the account's one fixed day. Its prices never move, so fees are the
only thing that changes its total.
"""

from decimal import ROUND_FLOOR, Decimal
from typing import Any, Literal

from kosh.api_types import Contract
from kosh.common import decimal, format_inr, money
from kosh.instruments import short_name
from kosh.paper_risk import PendingOrder, reserved_cash
from kosh.paper_service import TERMINAL, PaperService, internal_decimal

Side = Literal["buy", "sell"]
OrderStatus = Literal["queued", "accepted", "unknown", "partial", "filled", "cancelled", "refused"]
# What the person asked the pretend broker to do with an order.
Outcome = Literal["fill", "partial", "timeout_after_accept", "refuse", "delay"]
RECENT = 50


class PracticeOrder(Contract):
    id: str
    instrument: str
    name: str
    side: Side
    units: str
    filled: str
    status: OrderStatus
    open: bool
    price: str
    # Cash the filled units have cost or brought in so far, with their fee.
    settled: str
    fee: str
    # Pretend cash kept aside for the units still to be bought.
    held_back: str
    # What is going on, when the status alone doesn't say.
    note: str
    outcome: Outcome
    created_at: str
    cancelling: bool
    # Kosh stopped asking the pretend broker after its last allowed attempt.
    stuck: bool


class PracticeInvestment(Contract):
    """Something the account can trade, whether or not it holds any."""

    instrument: str
    name: str
    units: str
    price: str
    value: str
    step: str


class PracticeAccount(Contract):
    id: str
    name: str
    created_at: str
    market_date: str
    synthetic: bool
    # The strategy test its prices came from.
    run: str | None
    started_with: str
    value: str
    change: str
    fees: str
    fee_pct: str
    cash: str
    held_back: str
    free_cash: str
    paused: bool
    investments: list[PracticeInvestment]
    orders: list[PracticeOrder]
    order_count: int


class OrderCheck(Contract):
    """What an order would do right now. Checking one records nothing."""

    instrument: str
    name: str
    side: Side
    units: str
    price: str
    value: str
    fee: str
    # What leaves the pretend cash, or comes back to it.
    total: str
    free_after: str
    units_after: str
    most: str
    problems: list[str]


def plain(value: Decimal) -> str:
    return format(value.normalize(), "f")


def why_not(
    reasons: list[str], policy: dict[str, Any], *, cost: Decimal, free: Decimal, step: str
) -> list[str]:
    """The risk check's reasons as sentences. A shortage of cash also breaks both exposure limits,
    so it is explained once."""
    if "insufficient_cash" in reasons:
        reasons = [reason for reason in reasons if reason not in {"position_limit", "gross_limit"}]
    unsound = "The account’s balances don’t add up, so it takes no orders."
    fall = plain(decimal(policy["max_drawdown_fraction"]) * 100)
    words = {
        "insufficient_cash": f"It costs {format_inr(cost)} with the fee, and "
        f"{format_inr(max(free, Decimal(0)))} is free.",
        "insufficient_held_units": "The account doesn’t hold that many units.",
        "unit_increment": "Enter a whole number of units."
        if decimal(step) == 1
        else f"Enter units in steps of {step}.",
        "order_limit": "One practice order can be worth "
        f"{format_inr(decimal(policy['max_order_notional']))} at most.",
        "kill_switch": "New orders are paused in this account.",
        "drawdown_halt": f"The account has lost {fall}% or more, so it takes no new orders.",
        "position_count_limit": "The account can hold "
        f"{policy.get('max_open_positions', 10)} different investments at most.",
        "position_limit": "It would put too much of the account into one investment.",
        "gross_limit": "It would put too much of the account into investments.",
        "stale_or_future_state": "The order is for a different day from the account’s prices.",
        "unknown_equity": "There is no price for it in this account.",
        "invalid_account_state": unsound,
        "invalid_projected_equity": unsound,
        "unsupported_currency": "Practice accounts work in rupees only.",
        "unsupported_side": "An order has to buy or sell.",
    }
    return list(dict.fromkeys(words[reason] for reason in reasons))


def _progress(order: dict[str, Any]) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Units asked for, units filled, the price, and the fee on the whole order."""
    return (
        decimal(order["quantity"]),
        decimal(order["filled_quantity"]),
        decimal(order["price"]),
        internal_decimal(order["fee"]),
    )


def waiting(orders: list[dict[str, Any]]) -> list[PendingOrder]:
    """What is still to be filled in each open order, as the risk check sees it."""
    found = []
    for order in orders:
        if order["status"] in TERMINAL:
            continue
        units, filled, price, fee = _progress(order)
        rest = units - filled
        found.append(
            PendingOrder(order["instrument"], order["side"], rest, price, fee * rest / units)
        )
    return found


def _paid(order: dict[str, Any]) -> tuple[Decimal, Decimal]:
    """Cash moved by the units filled so far, and the fee inside it."""
    units, filled, price, fee = _progress(order)
    charged = fee * filled / units if filled else Decimal(0)
    return filled * price + (charged if order["side"] == "buy" else -charged), charged


def _refusal(order: dict[str, Any]) -> str:
    units, _, price, fee = _progress(order)
    # A second check just before sending can refuse an order the first one accepted.
    decision, snapshot = order.get("final_decision") or order["decision"], order["risk_snapshot"]
    reasons = why_not(
        list(decision["reasons"]),
        snapshot["policy"],
        cost=units * price + fee,
        free=internal_decimal(snapshot["cash"]) - internal_decimal(decision["reserved_cash"]),
        step=order["step"],
    )
    return " ".join(reasons) or "The pretend broker refused it, as you asked it to."


def _note(order: dict[str, Any]) -> str:
    units, filled, _, _ = _progress(order)
    status, buying = order["status"], order["side"] == "buy"
    if status == "refused":
        return _refusal(order)
    if status not in TERMINAL and order["recovery_status"] == "exhausted":
        return "Kosh asked five times and stopped. It stays open until you try again or cancel it."
    if status not in TERMINAL and order["cancellation_requested"]:
        return "You asked to cancel it, and that isn’t confirmed yet."
    rest = units - filled
    others = f"the other {plain(rest)} unit{'' if rest == 1 else 's'}"
    if status == "partial" and buying:
        kept = format_inr(reserved_cash(waiting([order])))
        return f"{kept} stays aside for {others}, until they fill or you cancel."
    if status == "cancelled" and filled:
        return f"You cancelled {others}."
    return {
        "queued": "It is recorded, but not sent yet.",
        "accepted": "The pretend broker has it, and hasn’t filled any of it yet.",
        "unknown": "It was sent, but the reply got lost. Kosh asks about this same order again, so "
        "it can’t be placed twice.",
        "partial": f"{others[0].upper()}{others[1:]} are still for sale, until they sell or you "
        "cancel.",
        "cancelled": f"Nothing was {'bought' if buying else 'sold'}.",
        "filled": "",
    }[status]


def order_report(order: dict[str, Any]) -> PracticeOrder:
    units, filled, price, _ = _progress(order)
    settled, charged = _paid(order)
    status = order["status"]
    return PracticeOrder(
        id=order["id"],
        instrument=order["instrument"],
        name=short_name(order["instrument"]),
        side=order["side"],
        units=plain(units),
        filled=plain(filled),
        status=status,
        open=status not in TERMINAL,
        price=money(price),
        settled=money(settled),
        fee=money(charged),
        held_back=money(reserved_cash(waiting([order]))),
        note=_note(order),
        outcome=order["fixture"],
        created_at=order["created_at"],
        cancelling=order["cancellation_requested"] and status not in TERMINAL,
        stuck=order["recovery_status"] == "exhausted" and status not in TERMINAL,
    )


def account_report(account: dict[str, Any], orders: list[dict[str, Any]]) -> PracticeAccount:
    cash, start = internal_decimal(account["cash"]), decimal(account["initial_cash"])
    held_back = reserved_cash(waiting(orders))
    held = {item: decimal(units) for item, units in account["positions"].items()}
    prices = {item: decimal(price) for item, price in account["prices"].items()}
    worth = {item: held.get(item, Decimal(0)) * price for item, price in prices.items()}
    value = cash + sum(worth.values())
    strategy = account["strategy"] or {}
    return PracticeAccount(
        id=account["id"],
        name=account["name"],
        created_at=account["created_at"],
        market_date=account["market_date"],
        synthetic=bool(strategy.get("synthetic")),
        run=strategy.get("experiment_id"),
        started_with=money(start),
        value=money(value),
        change=money(value - start),
        fees=money(sum((_paid(order)[1] for order in orders), Decimal(0))),
        fee_pct=plain(decimal(account["policy"]["fee_bps"]) / 100),
        cash=money(cash),
        held_back=money(held_back),
        free_cash=money(cash - held_back),
        paused=account["policy"]["halted"],
        investments=[
            PracticeInvestment(
                instrument=item,
                name=short_name(item),
                units=plain(held.get(item, Decimal(0))),
                price=money(price),
                value=money(worth[item]),
                step=account["steps"][item],
            )
            for item, price in prices.items()
        ],
        orders=[order_report(order) for order in orders[:RECENT]],
        order_count=len(orders),
    )


def practice_accounts(service: PaperService) -> list[PracticeAccount]:
    """Every practice account in the book, newest first."""
    return [account_report(*service.snapshot(account["id"])) for account in service.accounts()]


def order_check(
    account: dict[str, Any],
    orders: list[dict[str, Any]],
    decision: dict[str, Any],
    instrument: str,
    side: Side,
    units: Decimal,
) -> OrderCheck:
    price, step = decimal(account["prices"][instrument]), decimal(account["steps"][instrument])
    policy, pending = account["policy"], waiting(orders)
    rate = decimal(policy["fee_bps"]) / 10000
    value = units * price
    fee, buying = value * rate, side == "buy"
    free = internal_decimal(account["cash"]) - reserved_cash(pending)
    held = decimal(account["positions"].get(instrument, "0"))
    selling = sum(
        (o.quantity for o in pending if o.instrument == instrument and o.side == "sell"), Decimal(0)
    )
    limit = decimal(policy["max_order_notional"]) / price
    most = min(free / (price * (1 + rate)) if buying else held - selling, limit)
    total = value + fee if buying else value - fee
    return OrderCheck(
        instrument=instrument,
        name=short_name(instrument),
        side=side,
        units=plain(units),
        price=money(price),
        value=money(value),
        fee=money(fee),
        total=money(total),
        free_after=money(free - total if buying else free + total),
        units_after=plain(held + units if buying else held - units),
        most=plain(max(Decimal(0), (most / step).to_integral_value(ROUND_FLOOR) * step)),
        problems=why_not(
            list(decision["reasons"]),
            policy,
            cost=total,
            free=free,
            step=account["steps"][instrument],
        ),
    )
