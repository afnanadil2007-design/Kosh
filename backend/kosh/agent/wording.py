"""Sentences for checked results. Every number here comes from a card, never from the question."""

from decimal import ROUND_HALF_EVEN, Decimal

from kosh.agent.contracts import (
    Depth,
    ExampleCard,
    ExampleCase,
    GoalCard,
    GoalPath,
    HoldingCard,
    PerformanceCard,
    PriceCard,
    RankedHolding,
    RankingCard,
    SummaryCard,
)
from kosh.agent.toolbox import cash_row
from kosh.assistant_runtime import AnswerBlock, Category
from kosh.common import decimal, format_inr, listed, long_date, money
from kosh.instruments import short_name
from kosh.price_moves import CASH, PriceMoveResult, PriceMoveRow


def block(category: Category, text: str) -> AnswerBlock:
    return AnswerBlock(category=category, text=text)


def inr(value: str | Decimal) -> str:
    return format_inr(decimal(value) if isinstance(value, str) else value).removesuffix(".00")


def size(value: str | Decimal) -> str:
    return inr(abs(decimal(value) if isinstance(value, str) else value))


def whole(value: str | Decimal) -> str:
    """A projection has no meaningful paise."""
    number = decimal(value) if isinstance(value, str) else value
    return inr(number.quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def pct(value: str | Decimal) -> str:
    number = abs(decimal(value) if isinstance(value, str) else value)
    return f"{number.normalize():f}%"


def signed(value: str) -> str:
    return ("−" if decimal(value) < 0 else "+") + pct(value)


def _moved(case: PriceMoveResult) -> list[PriceMoveRow]:
    return [row for row in case.rows if row.percent != "0"]


def _direction(row: PriceMoveRow) -> str:
    return "down" if decimal(row.percent) < 0 else "up"


def _case(case: PriceMoveResult) -> str:
    moved = _moved(case)
    name = moved[0].name if len(moved) == 1 else "each investment"
    fall = decimal(moved[0].percent) < 0
    return (
        f"If {name} {'falls' if fall else 'rises'} by {pct(moved[0].percent)}, your total becomes "
        f"{inr(case.total_after)} ({signed(case.change_pct or '0')})."
    )


def price_blocks(card: PriceCard, depth: Depth) -> list[AnswerBlock]:
    case = card.cases[0]
    moved = _moved(case)
    if not moved:
        return [block("computed_result", "A 0% move leaves every balance where it is.")]
    blocks: list[AnswerBlock] = []
    loss = decimal(case.change) < 0
    if len(card.cases) == 2:
        blocks.append(block("computed_result", " ".join(_case(item) for item in card.cases)))
    elif len(moved) == 1:
        row = moved[0]
        if depth == "simple":
            text = (
                f"{row.name} would {'lose' if loss else 'gain'} {size(case.change)}. You would "
                f"have {inr(case.total_after)} in total, not {inr(case.total_before)}."
            )
        else:
            text = (
                f"{row.name} would go from {inr(row.before or '0')} to {inr(row.after or '0')}, a "
                f"{'loss' if loss else 'gain'} of {size(case.change)}. Your total would go from "
                f"{inr(case.total_before)} to {inr(case.total_after)}, "
                f"{'down' if loss else 'up'} {pct(case.change_pct or '0')}."
            )
        blocks.append(block("computed_result", text))
    else:
        everyone = [row for row in case.rows if row.instrument != CASH and row.before is not None]
        if len({row.percent for row in moved}) == 1 and len(moved) == len(everyone):
            group = "both investments" if len(moved) == 2 else f"all {len(moved)} investments"
            parts = [f"{group} {_direction(moved[0])} {pct(moved[0].percent)}"]
        else:
            parts = [f"{row.name} {_direction(row)} {pct(row.percent)}" for row in moved]
        blocks.append(
            block(
                "computed_result",
                f"With {listed(parts)}, your total would go from {inr(case.total_before)} to "
                f"{inr(case.total_after)}. That is {size(case.change)} "
                f"{'less' if loss else 'more'}, or {signed(case.change_pct or '0')}.",
            )
        )
    if depth == "detailed" and len(card.cases) == 1:
        blocks.append(block("computed_result", price_working(card)))
    if case.unpriced:
        verb = "have" if len(case.unpriced) > 1 else "has"
        blocks.append(
            block(
                "limitation",
                f"{listed(case.unpriced)} {verb} no recorded price, so this total leaves "
                f"{'them' if len(case.unpriced) > 1 else 'it'} out.",
            )
        )
    dates = sorted({row.as_of for row in moved})
    dated = long_date(dates[0]) + ("" if len(dates) == 1 else f" to {long_date(dates[-1])}")
    cash = cash_row(case)
    # Someone new to this is told how much of the total moved instead, which says the same.
    held = (
        f"Your {inr(cash)} in cash stays the same. "
        if cash and case.includes_cash and depth in {"standard", "detailed"}
        else ""
    )
    blocks.append(
        block(
            "scenario_assumption",
            f"{held}This uses prices from {dated} and isn’t a forecast.",
        )
    )
    return blocks


def price_working(card: PriceCard) -> str:
    case = card.cases[0]
    moved = _moved(case)
    row = moved[0]
    if len(moved) > 1:
        steps = ", ".join(f"{r.name} {inr(r.before or '0')} → {inr(r.after or '0')}" for r in moved)
        return (
            f"Each price moves on its own: {steps}. Together that is {size(case.change)}, or "
            f"{pct(case.change_pct or '0')} of your {inr(case.total_before)} total."
        )
    direction = "−" if decimal(row.percent) < 0 else "+"
    return (
        f"{inr(row.before or '0')} × (100% {direction} {pct(row.percent)}) = "
        f"{inr(row.after or '0')}. The change of {size(case.change)} divided by your total of "
        f"{inr(case.total_before)} is {pct(case.change_pct or '0')}. Nothing else moves."
    )


def _example_case(case: ExampleCase) -> str:
    return f"If {case.label}, the total becomes {inr(case.total_after)}, {_way(case)}."


def _way(case: ExampleCase) -> str:
    return f"{'down' if decimal(case.change) < 0 else 'up'} {pct(case.change_pct)}"


def example_blocks(card: ExampleCard, depth: Depth) -> list[AnswerBlock]:
    first = card.cases[0]
    a, b = first.rows
    if len(card.cases) == 2:
        return [
            block(
                "education",
                f"Start with {inr(a.before)} in Fund A and {inr(b.before)} in Fund B. "
                + " ".join(_example_case(case) for case in card.cases)
                + " Fund B never moves.",
            )
        ]
    if depth == "simple":
        verb = "loses" if decimal(first.change) < 0 else "gains"
        return [
            block(
                "education",
                f"You start with {inr(first.total_before)}. Fund A {verb} {size(first.change)}, so "
                f"you end with {inr(first.total_after)}.",
            )
        ]
    return [
        block(
            "education",
            f"Say you hold {inr(a.before)} in Fund A and {inr(b.before)} in Fund B, so "
            f"{inr(first.total_before)} in all. If {first.label}, it is worth {inr(a.after)}. "
            f"Fund B is still {inr(b.after)}, so you now have {inr(first.total_after)}, "
            f"{_way(first)}.",
        ),
        block(
            "education",
            f"The total moves by less than {pct(first.percent)} because only part of the money was "
            "in Fund A. These numbers are made up.",
        ),
    ]


def example_working(card: ExampleCard) -> str:
    case = card.cases[0]
    a, b = case.rows
    direction = "−" if decimal(case.percent) < 0 else "+"
    return (
        f"{inr(a.before)} × (100% {direction} {pct(case.percent)}) = {inr(a.after)}. Add "
        f"{inr(b.after)} for Fund B and you get {inr(case.total_after)}, which is "
        f"{size(case.change)} {'less' if direction == '−' else 'more'} than "
        f"{inr(case.total_before)}."
    )


def _unpriced(card: RankingCard) -> list[AnswerBlock]:
    if not card.unpriced:
        return []
    many = len(card.unpriced) > 1
    return [
        block(
            "limitation",
            f"{listed(card.unpriced)} {'have' if many else 'has'} no recorded price, so I can’t "
            f"rank {'them' if many else 'it'}. That is not the same as being worth zero.",
        )
    ]


def ranking_blocks(card: RankingCard, *, with_cash: bool) -> list[AnswerBlock]:
    if not card.rows:
        return [
            block(
                "unknown", "None of your investments has a recorded price, so I can’t rank them."
            ),
            *_unpriced(card),
        ]
    top: RankedHolding = card.rows[0]
    tied = [row.name for row in card.rows if row.value == top.value]
    if len(card.rows) == 1:
        text = f"{top.name} is your only priced investment, at {inr(top.value)}."
    elif len(tied) > 1:
        text = (
            f"{listed(tied)} are tied as your {card.order} investments, at {inr(top.value)} each."
        )
    else:
        text = (
            f"{top.name} is your {card.order} investment by recorded value, at {inr(top.value)} on "
            f"{long_date(top.as_of)}."
        )
    blocks = [block("observed_fact", text)]
    if card.cash:
        cash, value = decimal(card.cash.value), decimal(top.value)
        beyond = cash < value if card.order == "smallest" else cash > value
        if beyond and with_cash:
            blocks.insert(
                0,
                block(
                    "observed_fact",
                    f"Counting cash, the {card.order} is cash itself at {inr(card.cash.value)}.",
                ),
            )
        elif beyond:
            blocks.append(
                block(
                    "observed_fact",
                    f"Cash is {'lower' if card.order == 'smallest' else 'higher'} at "
                    f"{inr(card.cash.value)}, but I count it separately from investments.",
                )
            )
    return [*blocks, *_unpriced(card)]


def list_blocks(card: RankingCard) -> list[AnswerBlock]:
    if not card.rows:
        return ranking_blocks(card, with_cash=False)
    total = sum((decimal(row.value) for row in card.rows), Decimal(0))
    count = len(card.rows)
    text = f"You hold {count} investment{'s' if count > 1 else ''} worth {inr(money(total))}"
    text += f", plus {inr(card.cash.value)} in cash." if card.cash else "."
    if not card.cash:
        text += " No cash balance is recorded."
    return [block("observed_fact", text), *_unpriced(card)]


def holding_blocks(card: HoldingCard) -> list[AnswerBlock]:
    row = card.holding
    text = (
        f"You hold {decimal(card.quantity).normalize():f} units of {row.name}, worth "
        f"{inr(row.value)} at {inr(card.price or '0')} each on {long_date(card.price_as_of)}."
    )
    if row.share_pct:
        text += f" That is {pct(row.share_pct)} of your recorded total."
    blocks = [block("observed_fact", text)]
    if not row.verified:
        blocks.append(
            block(
                "limitation",
                "Kosh can’t confirm which company this identifier belongs to, so no name is shown.",
            )
        )
    if card.status == "stale":
        blocks.append(block("limitation", "That is the last recorded price, not today’s."))
    return blocks


def holding_working(card: HoldingCard) -> str:
    return (
        f"{decimal(card.quantity).normalize():f} units × {inr(card.price or '0')} = "
        f"{inr(card.holding.value)}, using the price recorded on {long_date(card.price_as_of)}."
    )


def _reaches(path: GoalPath, target: str) -> str:
    rate = decimal(path.annual_return)
    growth = f", with {pct(rate)} yearly growth," if rate else ""
    text = (
        f"{inr(path.monthly)} a month{growth} gets you to {whole(path.end_value)} by "
        f"{long_date(path.target_date)}, "
    )
    if decimal(path.shortfall) == 0:
        return text + f"which covers your {inr(target)} target."
    return text + f"{whole(path.shortfall)} short of your {inr(target)} target."


def _simply_reaches(path: GoalPath, target: str) -> str:
    rate = decimal(path.annual_return)
    growth = f" and it grew {pct(rate)} a year" if rate else ""
    text = (
        f"If you save {inr(path.monthly)} every month{growth}, you would have "
        f"{whole(path.end_value)} by {long_date(path.target_date)}. "
    )
    if decimal(path.shortfall) == 0:
        return text + f"That is enough for the {inr(target)} you want."
    return text + f"You want {inr(target)}, so {whole(path.shortfall)} would be missing."


def moved_names(moves: dict[str, str]) -> str:
    """“Sample gold fund falling 15%”, or the same for several."""
    parts = [
        f"{short_name(item)} {'falling' if decimal(move) < 0 else 'rising'} {pct(move)}"
        for item, move in moves.items()
    ]
    return listed(parts)


def after_moves_blocks(
    card: GoalCard, moves: dict[str, str], taken: str, depth: Depth
) -> list[AnswerBlock]:
    """What a price change does to a goal: the start moves, and the ending with it."""
    path = card.proposed or card.saved
    fell = decimal(taken) < 0
    told = (
        f"{moved_names(moves)} would {'take' if fell else 'add'} {size(taken)} "
        f"{'off' if fell else 'to'} what you’ve set aside for this goal, so it starts from "
        f"{inr(path.start or '0')}."
    )
    reaches = _simply_reaches if depth == "simple" else _reaches
    change = decimal(card.saved.end_value) - decimal(path.end_value)
    text = reaches(path, card.target)
    if change:
        text += f" That is {whole(abs(change))} {'less' if change > 0 else 'more'} than your plan."
    return [
        block("computed_result", told),
        block("computed_result", text),
        block(
            "scenario_assumption",
            "This assumes the price change lasts and the same amount goes in every month. It "
            "isn’t a forecast.",
        ),
    ]


def skipped_blocks(card: GoalCard) -> list[AnswerBlock]:
    path = card.proposed or card.saved
    count = path.skipped
    less = decimal(card.saved.end_value) - decimal(path.end_value)
    missed = "one payment" if count == 1 else f"{count} payments"
    text = (
        f"Skipping {missed} would leave you with {whole(path.end_value)} by "
        f"{long_date(path.target_date)}, {whole(less)} less than your plan."
    )
    if decimal(path.shortfall):
        text += f" You would be {whole(path.shortfall)} short of your {inr(card.target)} target."
    else:
        text += f" That still covers your {inr(card.target)} target."
    return [
        block("computed_result", text),
        block(
            "scenario_assumption",
            f"This starts skipping next month, then {inr(path.monthly)} a month carries on with "
            f"{yearly(path.annual_return)}.",
        ),
    ]


def dearer_blocks(card: GoalCard, rate: str) -> list[AnswerBlock]:
    """Rising prices raise what the goal has to pay for. The plan itself ends where it did."""
    path = card.saved
    return [
        block(
            "computed_result",
            f"What costs {inr(card.target_today or card.target)} today would cost "
            f"{whole(card.target)} by {long_date(path.target_date)} if prices rose {pct(rate)} a "
            "year.",
        ),
        block(
            "computed_result",
            f"Your plan reaches {whole(path.end_value)} by then, so it would be "
            f"{whole(path.shortfall)} short of that."
            if decimal(path.shortfall)
            else f"Your plan reaches {whole(path.end_value)} by then, which still covers it.",
        ),
        block(
            "scenario_assumption",
            "This treats your target as today’s cost. The saved goal doesn’t rise with prices.",
        ),
    ]


def two_goal_blocks(card: GoalCard, depth: Depth) -> list[AnswerBlock]:
    """Two ways side by side, with what each one asks for and no verdict."""
    first, second = card.proposed or card.saved, card.beside or card.saved
    reaches = _simply_reaches if depth == "simple" else _reaches
    asks = []
    more = decimal(first.monthly) - decimal(second.monthly)
    if more:
        asks.append(
            f"The {'first' if more > 0 else 'second'} asks for {inr(abs(more))} more each month."
        )
    if first.target_date != second.target_date:
        later = "first" if first.target_date > second.target_date else "second"
        asks.append(f"The {later} finishes later.")
    same = first.annual_return == second.annual_return
    growth = f" and {yearly(first.annual_return)}" if same else ""
    older = f" Both start from {_dated(card)}." if card.older_prices else ""
    return [
        block("computed_result", f"{reaches(first, card.target)} {reaches(second, card.target)}"),
        block("education", f"{' '.join(asks)} The choice is yours."),
        block("scenario_assumption", f"This assumes the same amount every month{growth}.{older}"),
    ]


def goal_blocks(card: GoalCard, depth: Depth) -> list[AnswerBlock]:
    old, new = card.saved, card.proposed or card.saved
    blocks = []
    if card.proposed is not None and old == new:
        blocks.append(block("computed_result", "That is the same as your saved plan."))
    text = (_simply_reaches if depth == "simple" else _reaches)(new, card.target)
    if card.difference is not None and old != new and depth != "simple":
        change = decimal(card.difference)
        text += (
            f" Your saved plan ends {whole(abs(change))} {'lower' if change > 0 else 'higher'}."
            if change
            else " Your saved plan ends with the same amount."
        )
    return [*blocks, block("computed_result", text), goal_basis(card)]


def goal_basis(card: GoalCard) -> AnswerBlock:
    """What every projected amount rests on, in one line."""
    path = card.proposed or card.saved
    older = f" It starts from {_dated(card)}." if card.older_prices else ""
    return block(
        "scenario_assumption",
        f"This assumes the same amount every month and {yearly(path.annual_return)}.{older}",
    )


def _dated(card: GoalCard) -> str:
    """“A price dated 27 October 2026”, from the toolbox's list of old ones."""
    days = sorted({one.rsplit(": ", 1)[1] for one in card.older_prices})
    last = long_date(days[-1])
    if len(days) > 1:
        return f"prices dated {long_date(days[0])} to {last}"
    return f"{'a price' if len(card.older_prices) == 1 else 'prices'} dated {last}"


def yearly(rate: str) -> str:
    return "no growth" if decimal(rate) == 0 else f"steady growth of {pct(rate)} a year"


def priced_on(card: SummaryCard) -> str:
    if card.priced_from is None or card.priced_to is None:
        return ""
    when = (
        long_date(card.priced_to)
        if card.priced_from == card.priced_to
        else f"{long_date(card.priced_from)} to {long_date(card.priced_to)}"
    )
    return f"Prices are from {when}" + (
        ", so today’s value may be different." if card.stale else "."
    )


def summary_blocks(card: SummaryCard, *, about_cash: bool) -> list[AnswerBlock]:
    if about_cash:
        if card.cash is None:
            return [
                block("unknown", "No cash balance is recorded, so I can’t say. That isn’t zero.")
            ]
        return [
            block(
                "observed_fact",
                f"You have {inr(card.cash)} in cash, recorded on {long_date(card.cash_as_of)}.",
            )
        ]
    split = f"{inr(card.invested)} in investments"
    split += (
        f" and {inr(card.cash)} in cash" if card.cash is not None else ", with no cash recorded"
    )
    blocks = [block("observed_fact", f"Your recorded total is {inr(card.total)}: {split}.")]
    if priced := priced_on(card):
        blocks.append(block("observed_fact", priced))
    blocks += [block("limitation", gap.detail) for gap in card.gaps if gap.label == "No price"]
    return blocks


def coverage_blocks(card: SummaryCard) -> list[AnswerBlock]:
    first = (
        "Nothing is missing from your total. Every investment has a price and cash is recorded."
        if card.complete
        else "Your total is incomplete."
    )
    blocks = [block("observed_fact" if card.complete else "limitation", first)]
    if card.gaps:
        blocks.append(
            block(
                "limitation",
                f"{'One thing' if len(card.gaps) == 1 else f'{len(card.gaps)} things'} still "
                f"{'limits' if len(card.gaps) == 1 else 'limit'} what I can tell you.",
            )
        )
    return blocks


def performance_blocks(
    card: PerformanceCard | None, paid: list[tuple[str, str, str]]
) -> list[AnswerBlock]:
    if card is not None:
        gain = decimal(card.gain)
        flow = "added" if decimal(card.net_flow) >= 0 else "took out"
        return [
            block(
                "computed_result",
                f"Your investments {'returned' if gain >= 0 else 'lost'} {pct(card.return_pct)} "
                f"from {long_date(card.start)} to {long_date(card.end)}. That is a "
                f"{'gain' if gain >= 0 else 'loss'} of {size(card.gain)}, not counting the "
                f"{size(card.net_flow)} you {flow}.",
            ),
            block("limitation", "This covers those dates only. It isn’t a yearly rate."),
        ]
    blocks = [
        block(
            "unknown",
            "I can’t work out a return yet. It needs a starting value and every deposit and "
            "withdrawal since then, and your records don’t have both.",
        )
    ]
    compared = []
    for name, cost, value in paid[:3]:
        change = decimal(value) - decimal(cost)
        compared.append(
            f"{name} cost {inr(cost)} and is worth {inr(value)} at its last price, {size(change)} "
            f"{'more' if change >= 0 else 'less'}."
        )
    if compared:
        blocks.append(
            block("computed_result", " ".join(["What I can compare is cost.", *compared]))
        )
    return blocks


def goal_working(card: GoalCard) -> str:
    new = card.proposed or card.saved
    return (
        f"I start from what is set aside for the goal today, add {inr(new.monthly)} each month "
        f"until {long_date(new.target_date)} and apply {yearly(new.annual_return)}. That gives "
        f"{whole(new.end_value)}."
    )
