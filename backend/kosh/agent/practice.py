"""Questions about Paper Practice: what is being asked, and the answer in plain words.

Every figure comes from the practice account's own report, or from the same check the page runs.
Nothing here can place, send or cancel an order.
"""

import re
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from kosh.agent.contracts import PracticeTrade, Suggestion
from kosh.agent.language import FILLER, GROUPS, Utterance
from kosh.agent.wording import block, inr, pct
from kosh.assistant_runtime import AnswerBlock
from kosh.common import decimal, listed, long_date
from kosh.paper_report import OrderCheck, PracticeAccount, PracticeOrder, Side

PRETEND = frozenset(
    "pretend paper practice practise practising practicing practised simulated simulation".split()
)
BUYING = frozenset("buy buys buying bought purchase purchasing".split())
SELLING = frozenset("sell sells selling sold liquidate".split())
ORDER = frozenset("order orders ordered trade trades".split())
CANCELLING = frozenset("cancel stop withdraw".split())
FEES = GROUPS["cost"] - {"cost", "costs", "costing", "expensive"}
SPENDING = frozenset("cash money left remaining spend spending available free funds".split())
HELD = frozenset(
    "account balance total worth value hold holding holdings own have got doing going "
    "inside".split()
)
FATE = frozenset(
    "fill filled fills filling refused refuse rejected cancelled canceled pending happened happen "
    "happening status stuck reply half partly partially partial through aside waiting placed open "
    "sent complete completed done".split()
)
STILL = frozenset(
    "rise rises rising fall falls falling go goes move moves moving change changes changing "
    "changed same still stay stays".split()
)
SIZES: dict[str, Literal["all", "half"]] = {
    "all": "all",
    "everything": "all",
    "max": "all",
    "maximum": "all",
    "most": "all",
    "half": "half",
}
WHY_LESS = frozenset("why down drop dropped went lower less lost lose changed".split())
KNOWN = (
    FILLER.union(
        *(
            GROUPS[name]
            for name in (
                "ask see where explain simple result that why cost total worth order holding other "
                "go instead more less first second largest smallest"
            ).split()
        )
    )
    | PRETEND
    | BUYING
    | SELLING
    | ORDER
    | CANCELLING
    | SPENDING
    | HELD
    | FATE
    | STILL
    | WHY_LESS
    | frozenset(SIZES)
    | frozenset(
        "about if out up afford many much pay paid any only one ones each last latest recent new "
        "put place make try yes sure ahead form set work works does did has had been would many "
        "real this but not no isnt wasnt didnt doesnt cant dont im its thats never always worked "
        "price prices rupees rupee inr when long take took way today yet ever for as".split()
    )
)
# Longer words worth correcting typos in when an order is being discussed.
VOCABULARY = frozenset(word for word in KNOWN if len(word) > 4) - FILLER
PAUSING = frozenset("pause pausing paused halt freeze".split())
LAST_ORDER = re.compile(r"\bmy (?:last|latest|most recent|recent) orders?\b")
PAUSE_STEPS = (
    "The button is under your practice account: Pause new orders. Only you can press it. An "
    "order that was already sent stays open, and you can allow new ones again there."
)
HOW = ("how do i", "how can i", "how to", "where do i", "how does")
# Agreeing to an order that was just worked out.
AGREED = (
    "fill it in",
    "fill that in",
    "fill in that order",
    "fill in the order",
    "fill in the form",
    "do it",
    "do that",
    "go ahead",
    "place it",
    "place that",
    "set it up",
    "order it",
    "order them",
    "buy it",
    "buy them",
    "buy that",
    "sell it",
    "sell them",
    "sell that",
)

About = Literal[
    "account", "cash", "order", "cost", "draft", "fees", "prices", "cancel", "how", "real"
]


@dataclass(frozen=True)
class Asked:
    about: About
    side: Side | None = None
    units: Decimal | None = None
    amount: Decimal | None = None
    portion: Literal["all", "half"] | None = None
    # “Can I buy 10?” gets its yes or no first.
    yes_or_no: bool = False


def side_of(u: Utterance) -> Side | None:
    words = set(u.words)
    buying, selling = bool(words & BUYING), bool(words & SELLING)
    return None if buying == selling else "buy" if buying else "sell"


def _size(u: Utterance, words: set[str]) -> Literal["all", "half"] | None:
    if words & {"many", "much"} and words & (BUYING | SELLING | {"afford"}):
        return "all"
    return next((SIZES[word] for word in u.words if word in SIZES), None)


def read(u: Utterance, names: frozenset[str], *, discussing: bool) -> Asked | None:
    """What a question wants from the practice account, or None when it is about something else.

    ``names`` are the words of the investments it can trade. ``discussing`` is true just after an
    order was worked out, so that “what about 20?” can change it.
    """
    words = set(u.words)
    if u.percents or u.date or words & {"should", "recommend"} or not words | set(u.numbers):
        return None
    if words - names - KNOWN:
        return None
    side, portion = side_of(u), _size(u, words)
    count, amount = u.numbers[:1], u.amounts[:1]
    if "worth" in words and side and not words & {"unit", "units"}:
        count, amount = (), amount or count  # “buy gold worth 2000” is an amount of money
    trade = Asked(
        "cost",
        side=side,
        units=count[0] if count else None,
        amount=amount[0] if amount else None,
        portion=portion,
    )
    sized = bool(u.numbers or u.amounts or portion)
    named = bool(words & names)
    if (
        "why" in words
        and words & WHY_LESS - {"why"}
        and words
        & {
            "total",
            "balance",
            "account",
            "money",
            "value",
            "worth",
            "cash",
        }
    ):
        return Asked("account")
    if words & CANCELLING and not words & {"what", "if", "happens", "why"}:
        return Asked("cancel")
    if words & (GROUPS["largest"] | GROUPS["smallest"]) and not side:
        return None
    if "real" in words:
        return Asked("real")
    if words & PRETEND and words & ORDER and not sized and not words & (FATE | {"last", "latest"}):
        return Asked("how")
    if u.said(*HOW) and (side or words & ORDER or named):
        return Asked("how")
    if discussing and u.said(*AGREED):
        return Asked("draft", side=side)
    past = words & {"did", "was", "bought", "sold", "happened", "why", "last", "latest"}
    if side and not past and (sized or named or "form" in words):
        asks = words & {"what", "how", "would", "if", "cost", "costs", "afford", "can", "much"}
        about: About = "cost" if asks and not u.said("can you", "could you") else "draft"
        yes_or_no = u.words[:1] == ("can",) and not u.said("can you")
        return replace(trade, about=about, yes_or_no=yes_or_no)
    if (
        "afford" in words
        or (sized and named)
        or (sized and words & (GROUPS["cost"] | {"unit", "units", "price"}))
    ):
        return trade
    if words & (ORDER | FATE) and not sized:
        return Asked("order")
    if discussing and (sized or side or named) and not words & (SPENDING | HELD):
        return trade
    if words & FEES:
        return Asked("fees")
    if words & (STILL | {"up", "down"}) and words & {"price", "prices"}:
        return Asked("prices")
    if words & (STILL - {"go", "goes"}) and words & {"total", "value", "worth", "it", "balance"}:
        return Asked("prices")
    if words & SPENDING:
        return Asked("cash")
    if words & HELD and not u.said("what is a", "what is an"):
        return Asked("account")
    return None


def real_order(u: Utterance) -> bool:
    """An instruction to trade, rather than a question about trading."""
    words = set(u.words)
    if words & {
        "if",
        "should",
        "why",
        "when",
        "would",
        "did",
        "was",
        "best",
        "test",
        "rule",
        "strategy",
    }:
        return False
    if u.said("what", "whats", "how", "which") or u.percents or u.words[:1] in {("is",), ("are",)}:
        return False
    if u.said("get rid of") and not words & {"this", "that", "it", "preview", "chat"}:
        return True
    return bool(words & {"buy", "sell", "purchase", "liquidate"}) or (
        bool(words & {"order", "trade"})
        and bool(words & {"place", "make", "execute", "put", "submit"})
    )


# Wording ----------------------------------------------------------------------


def units(count: str, name: str | None = None) -> str:
    said = f"{count} unit{'' if count == '1' else 's'}"
    return f"{said} of {name}" if name else said


def _open(account: PracticeAccount) -> list[PracticeOrder]:
    return [order for order in account.orders if order.open]


def _set_aside(account: PracticeAccount) -> str:
    waiting = sum(order.side == "buy" for order in _open(account))
    return f"set aside for {'an open order' if waiting == 1 else 'open orders'}"


def cash(account: PracticeAccount) -> list[AnswerBlock]:
    kept = decimal(account.held_back)
    text = f"You have {inr(account.free_cash)} of pretend cash to use."
    if kept:
        text += f" Another {inr(kept)} is {_set_aside(account)}."
    return [block("computed_result", text)]


def worth(account: PracticeAccount) -> list[AnswerBlock]:
    held = [units(item.units, item.name) for item in account.investments if decimal(item.units) > 0]
    made_of = listed([f"{inr(account.cash)} of cash", *held])
    blocks = [
        block(
            "computed_result",
            f"Your practice account is worth {inr(account.value)} in pretend money: {made_of}.",
        )
    ]
    if decimal(account.held_back):
        blocks.append(
            block(
                "computed_result", f"{inr(account.held_back)} of the cash is {_set_aside(account)}."
            )
        )
    if decimal(account.fees):
        blocks.append(
            block(
                "computed_result",
                f"You started with {inr(account.started_with)}. Prices stand still here, so the "
                f"whole difference is {inr(account.fees)} of fees.",
            )
        )
    return blocks


def fees(account: PracticeAccount) -> list[AnswerBlock]:
    taken = decimal(account.fees)
    so_far = f"They have taken {inr(taken)} so far." if taken else "You haven’t paid any yet."
    return [
        block(
            "computed_result",
            f"Each practice order pays a fee of {pct(account.fee_pct)} of its value. {so_far}",
        )
    ]


def prices(account: PracticeAccount) -> list[AnswerBlock]:
    kind = "made-up sample prices" if account.synthetic else "past prices"
    return [
        block(
            "education",
            f"This account uses {kind} from {long_date(account.market_date)}, the last day of the "
            "strategy test they came from, and they stay there. It is for practising orders, not "
            "for seeing gains, so only fees change the total.",
        )
    ]


def real(_: PracticeAccount) -> list[AnswerBlock]:
    return [
        block(
            "education",
            "No. This is pretend money, kept apart from your portfolio, and no order here ever "
            "reaches a broker.",
        )
    ]


def fate(order: PracticeOrder) -> list[AnswerBlock]:
    buying, some = order.side == "buy", decimal(order.filled) > 0
    asked = f"Your order to {order.side} {units(order.units, order.name)}"
    fee = f"{inr(order.fee)} fee"
    paid = (
        f"for {inr(order.settled)}, with a {fee} in it"
        if buying
        else f"and got {inr(order.settled)}, after a {fee}"
    )
    if order.status == "filled":
        text = f"You {'bought' if buying else 'sold'} {units(order.units, order.name)} {paid}."
    elif order.status == "refused":
        text = f"{asked} was refused."
    elif order.status == "cancelled":
        text = f"{asked} was cancelled"
        text += f" after {units(order.filled)}, {paid}." if some else "."
    elif some:
        text = f"{asked} is part done: {units(order.filled)} so far, {paid}."
    else:
        text = f"{asked} isn’t filled yet."
    blocks = [block("computed_result", text)]
    if order.note:
        blocks.append(block("education", order.note))
    return blocks


def refused(check: OrderCheck) -> str:
    problem = " ".join(check.problems)
    if decimal(check.most) <= 0 or decimal(check.units) <= decimal(check.most):
        return problem
    return f"{problem} The most you can {check.side} is {check.most}."


def cost(check: OrderCheck, *, yes_or_no: bool = False) -> list[AnswerBlock]:
    buying, told = check.side == "buy", units(check.units, check.name)
    verdict = "" if not yes_or_no else "No. " if check.problems else "Yes. "
    each = f"{inr(check.value)} at {inr(check.price)} each"
    text = (
        f"{told} would cost {inr(check.total)}: {each}, plus a {inr(check.fee)} fee."
        if buying
        else f"Selling {told} would bring in {inr(check.total)}: {each}, less a {inr(check.fee)} "
        "fee."
    )
    blocks = [block("computed_result", verdict + text)]
    if check.problems:
        blocks.append(block("limitation", refused(check)))
    else:
        left = f"That would leave {inr(check.free_after)} of pretend cash to use."
        blocks.append(block("computed_result", left))
    return blocks


def drafted(check: OrderCheck) -> list[AnswerBlock]:
    """Names what to review. Whether the form is filled in is for the page to say."""
    if check.problems:
        return [block("limitation", refused(check))]
    verb, money = ("Buy", "pay") if check.side == "buy" else ("Sell", "get")
    return [
        block(
            "scenario_assumption",
            f"{verb} {units(check.units, check.name)} at {inr(check.price)} each. You would "
            f"{money} {inr(check.total)}, with the {inr(check.fee)} fee "
            f"{'included' if check.side == 'buy' else 'taken off'}.",
        ),
        block("education", "Look it over. Only you can place it, and only pretend money moves."),
    ]


def remembered(trade: PracticeTrade | None) -> dict[str, str | None]:
    """The size of the order being discussed, for a question that doesn’t give another."""
    return {
        "units": trade.units if trade else None,
        "amount": None,
        "portion": trade.portion if trade and not trade.units else None,
    }


def next_steps(check: OrderCheck, *, filled: bool) -> list[Suggestion]:
    if check.problems:
        most = check.most
        if decimal(most) <= 0 or decimal(most) >= decimal(check.units):
            return []
        ask = f"What about {most} units?"
        return [Suggestion(label=ask, ask=ask)]
    return [] if filled else [Suggestion(label="Fill it in for me", ask="Fill in that order")]


def practise(side: Side, count: Decimal | None, name: str) -> Suggestion:
    """A real order can't be placed, but the same one can be practised."""
    how_much = units(format(count, "f")) + " of " if count else ""
    return Suggestion(
        label="Practise it with pretend money",
        ask=f"Practise {side}ing {how_much}{name}",
    )


def trade_of(check: OrderCheck) -> PracticeTrade:
    return PracticeTrade(side=check.side, instrument=check.instrument, units=check.units)
