"""The reason behind a result, for someone who told Kosh that investing is new to them.

Each idea is given once in a conversation, straight after the figure it explains.
"""

from decimal import ROUND_HALF_EVEN, Decimal

from kosh.agent.contracts import (
    Card,
    Focus,
    GoalCard,
    HoldingCard,
    Idea,
    MixCard,
    PerformanceCard,
    PriceCard,
    RankingCard,
    SummaryCard,
)
from kosh.agent.toolbox import cash_row
from kosh.agent.wording import pct
from kosh.common import decimal

TESTS: dict[str, tuple[Idea, str]] = {
    "result": ("test", "A rule only helped if it ended ahead of simply holding, after its costs."),
    "costs": (
        "cost",
        "Every trade costs something, so a rule that trades often has to gain more just to keep "
        "up.",
    ),
    "falls": (
        "fall",
        "The largest fall shows how bad the worst stretch was, even when the end result is good.",
    ),
}


def _share(card: PriceCard) -> tuple[Idea, str] | None:
    case = card.cases[0]
    moved = [row for row in case.rows if row.percent != "0"]
    total = decimal(case.total_before)
    if len(moved) != 1 or not total:
        return None
    share = decimal(moved[0].before or "0") / total * 100
    if share == 100:
        return None
    shown = pct(share.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN))
    whole = "your total with cash" if case.includes_cash and cash_row(case) else "your total"
    return "share", f"{moved[0].name} is {shown} of {whole}, so the total moves less."


def reason(cards: list[Card], focus: Focus | None) -> tuple[Idea, str] | None:
    """The idea that explains this result, or None when there is nothing to explain."""
    if focus and focus.kind == "strategy":
        return TESTS.get(focus.aspect or "")
    match cards:
        case [PriceCard() as card, *_]:
            return _share(card)
        case [MixCard(), *_]:
            return "mix", "The more of your total one investment is, the more its price matters."
        case [GoalCard() as goal, *_]:
            # With no growth the plan only adds up payments, so no price is involved.
            if decimal((goal.proposed or goal.saved).annual_return) == 0:
                return None
            return "path", "Real prices don’t move this smoothly."
        case [RankingCard(rows=[_, *_]), *_] | [HoldingCard(), *_]:
            return "value", "A value is the number of units times the last recorded price."
        case [SummaryCard(), PerformanceCard(), *_] | [PerformanceCard(), *_]:
            return (
                "return",
                "A return leaves out money you added or took out, so a deposit never looks like a "
                "gain.",
            )
        case [SummaryCard(), *_]:
            return (
                "total",
                "The total is each investment at its last recorded price, plus any recorded cash.",
            )
    return None
