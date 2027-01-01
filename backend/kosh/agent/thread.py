"""Follow-ups that only make sense next to what was just said.

A person rarely repeats a whole request. They say “and what would that do to my goal?”, “do the
second” or “both”. Each frame here takes the missing half from the conversation's earlier what-ifs
and hands complete inputs to the same calculations as any other question. None of them guesses: a
frame that lacks a part returns ``None``.
"""

import re
from collections.abc import Sequence
from decimal import Decimal
from typing import TYPE_CHECKING

from kosh.agent.contracts import Focus, GoalInputs, MixInputs, PriceInputs, ScenarioInputs
from kosh.agent.language import GROUPS
from kosh.agent.reply import Reply, chip
from kosh.agent.wording import after_moves_blocks, block, dearer_blocks, inr, moved_names, pct, size
from kosh.common import decimal, listed, long_date, money
from kosh.instruments import short_name
from kosh.price_moves import price_move

if TYPE_CHECKING:
    from kosh.agent.planner import Planner


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


GOAL = Focus(kind="goal", route="scenario", element="explore.goal")
RECOVERING = _words("recover recovery bounce rebound even")
SIZE_MOVED = _words("difference apart gap much by the is between them whats what")
AIM = GROUPS["goal"] | _words("reach meet hit there afford")
PICKING = _words(
    "do go with take try use pick choose show look see one option way plan that the if what about "
    "bigger larger higher smaller lower cheaper sooner later earlier longer "
    "did both second first latter former together combine combined alone just only same time i it "
    "them two of let lets and at bit part half piece thing"
)
WHICH = _words("which whats what one of them two is would the gets get me")
CLOSER = _words("closer nearer better more further most best goal target quicker faster sooner")
HARDER = _words("hurts hurt hits hit worse worst costs cost loses lose bigger biggest more matters")
BESIDES = ("same time", "as well", "also", "too", "together", "on top", "along with")
LEFTOVER = _words("then left leave leaves after still now end")
AMOUNT = GROUPS["worth"] | GROUPS["total"] | _words("where much be am would")
EFFECT = _words(
    "that this it then still affect affects change changes do does hurt hurts impact mean means "
    "happen happens ruin ruins matter matters after"
)
RECOVER = ("make up", "catch up", "making up", "cover it", "cover that", "recover", "fix that")
RETRIED = re.compile(
    r"\b(first|original|earliest|previous|last|earlier|other)\s+"
    r"(?:one|what if|scenario|idea|version|option|try|case)\b"
)
RETURNING = GROUPS["go"] | GROUPS["back"] | GROUPS["see"] | _words("again redo try do use")
DEARER = _words("inflation cost costs costlier expensive dearer pricier prices price stuff things")
UPWARD = GROUPS["rise"] | _words("more costs cost inflation every each expensive dearer costlier")
GROWING = _words("return returns growth grows invest invested earn earns fund equity gold")


def followed(p: "Planner") -> Reply | None:
    """The one entry in the planner's list. More specific readings come first."""
    for frame in (
        at_once,
        on_top,
        so_what,
        picked,
        compared,
        recovering,
        moving,
        retried,
        moved_too,
        still_worth,
        goal_after,
        making_up,
    ):
        if reply := frame(p):
            return reply
    return None


def _plain(p: "Planner") -> bool:
    """No figure of its own, so every figure has to come from the conversation."""
    u = p.u
    return not (u.percents or u.amounts or u.numbers or u.date or u.months or u.within)


def _prices(p: "Planner") -> dict[str, str]:
    return dict(p.scenario.moves) if isinstance(p.scenario, PriceInputs) else {}


# Two ways that were just compared ---------------------------------------------


def _merged(p: "Planner") -> GoalInputs | None:
    """Both changes at once. ``None`` when they change the same thing, so there is no “both”."""
    plan = p.toolbox.goal_plan()
    saved = {
        "monthly": money(decimal(plan.monthly)),
        "target_date": plan.target_date,
        "annual_return": plan.annual_return,
    }
    changed: dict[str, str] = {}
    for way in p.ways:
        for name, value in saved.items():
            if getattr(way, name) != value:
                if name in changed:
                    return None
                changed[name] = getattr(way, name)
    return p.ways[0].model_copy(update=saved | changed)


def picked(p: "Planner") -> Reply | None:
    """“Do the second”, “what if I did both?”"""
    words = set(p.u.words)
    if len(p.ways) != 2 or not _plain(p) or not p._only(PICKING):
        return None
    if words & {"both", "together", "combine", "combined"}:
        merged = _merged(p)
        if merged is None:
            return None
        return p._goal(merged, GOAL)
    if words & {"second", "latter"}:
        return p._goal(p.ways[1], GOAL)
    if words & {"first", "former"}:
        return p._goal(p.ways[0], GOAL)
    monthly = sorted(p.ways, key=lambda way: decimal(way.monthly))
    dated = sorted(p.ways, key=lambda way: way.target_date)
    if words & {"bigger", "larger", "higher"} and monthly[0].monthly != monthly[1].monthly:
        return p._goal(monthly[1], GOAL)
    if words & {"smaller", "lower", "cheaper"} and monthly[0].monthly != monthly[1].monthly:
        return p._goal(monthly[0], GOAL)
    if words & {"later", "longer"} and dated[0].target_date != dated[1].target_date:
        return p._goal(dated[1], GOAL)
    if words & {"sooner", "earlier"} and dated[0].target_date != dated[1].target_date:
        return p._goal(dated[0], GOAL)
    return None


def compared(p: "Planner") -> Reply | None:
    """“Which one gets me closer?” and “which hurts more?”"""
    words = set(p.u.words)
    if len(p.ways) == 2 and _plain(p) and words & {"difference", "apart", "much"}:
        if p._only(SIZE_MOVED):
            return _closer(p, p.ways)
    if "which" not in words or not _plain(p):
        return None
    # Two plans compared in one answer, or tried one after the other.
    plans = (
        [one for one in p.tried if isinstance(one, GoalInputs)][:2] if p._kind() == "goal" else []
    )
    ways = p.ways if len(p.ways) == 2 else plans[::-1]
    if len(ways) == 2 and words & CLOSER:
        if p._only(WHICH, CLOSER, GROUPS["that"], _words("so then option")):
            return _closer(p, ways)
    if words & HARDER and p._only(WHICH, HARDER, GROUPS["that"], GROUPS["fall"]):
        tried = [one.moves for one in p.tried if isinstance(one, PriceInputs)][:2]
        return _harder(p, tried[1], tried[0]) if len(tried) == 2 else None
    return None


def _closer(p: "Planner", ways: Sequence[GoalInputs]) -> Reply:
    first, second = ways
    reply = p._side_by_side(first, second)
    card = p.toolbox.cards[-1]
    assert card.kind == "goal_change" and card.proposed and card.beside
    gap = decimal(card.beside.end_value) - decimal(card.proposed.end_value)
    if not gap:
        told = "They end with the same amount."
    else:
        which = "second" if gap > 0 else "first"
        told = f"The {which} ends {inr(money(abs(gap)))} higher."
    reply.blocks.insert(0, block("computed_result", told))
    return reply


def _harder(p: "Planner", older: dict[str, str], newer: dict[str, str]) -> Reply:
    pair = (older, newer)
    lost = [decimal(price_move(p.toolbox.state, moves).change) for moves in pair]
    # “Why?” and “make it simpler” come next, and are about the one this answer names.
    reply = p._price(
        [{k: Decimal(v) for k, v in moves.items()} for moves in pair], shows=int(lost[1] < lost[0])
    )
    card = p.toolbox.cards[-1]
    assert card.kind == "price_move"
    changes = [decimal(case.change) for case in card.cases]
    named = [moved_names(moves) for moves in (older, newer)]
    parts = [f"{name}: {size(money(change))}" for name, change in zip(named, changes, strict=True)]
    apart = inr(money(abs(changes[0] - changes[1])))
    if changes[0] == changes[1]:
        told = "Both change your total by the same amount."
    else:
        worse = named[0] if changes[0] < changes[1] else named[1]
        told = f"{worse} takes more off your total, by {apart}."
        if max(changes) > 0:
            told = f"{worse} leaves you with less, by {apart}."
    reply.blocks = [
        block("computed_result", told),
        block("computed_result", f"Change in your total. {'. '.join(parts)}."),
        *[item for item in reply.blocks if item.category == "scenario_assumption"],
    ]
    return reply


def recovering(p: "Planner") -> Reply | None:
    """“How long would it take to recover?” Nobody knows, but the rise it needs is arithmetic."""
    before, words = _prices(p), set(p.u.words)
    falls = {Decimal(move) for move in before.values()}
    if not before or p._kind() != "price" or not _plain(p) or max(falls) >= 0:
        return None
    back = p.u.said("get back", "come back", "go back up", "break even")
    if not (words & RECOVERING or back) or p.u.any("monthly", "test"):
        return None
    if not (p.u.said("how long", "how much") or words & {"when", "will", "would", "does"}):
        return None
    blocks = [
        block("limitation", "Nobody can know how long prices take to recover, or whether they do.")
    ]
    if len(falls) == 1 and (fall := abs(falls.pop())) < 100:
        rise = (fall / (100 - fall) * 100).quantize(Decimal("0.1"))
        told = f"After a {pct(fall)} fall, a price has to rise {pct(rise)} to get back."
        blocks.insert(0, block("computed_result", told))
        why = "The rise is larger than the fall because it starts from a smaller amount."
        blocks.insert(1, block("education", why))
    return Reply(
        "recovering",
        blocks,
        routing="local_calculation",
        focus=p.focus,
        scenario=p.scenario,
        suggestions=[chip("What would that do to my goal?")],
    )


def moving(p: "Planner") -> Reply | None:
    """“How much would I have to move?” after another mix."""
    if not isinstance(p.scenario, MixInputs) or p._kind() != "mix" or not _plain(p):
        return None
    if not p.u.said("how much") or not set(p.u.words) & _words("move sell buy shift change"):
        return None
    if not p._only(_words("how much have need move sell buy shift change that it there get")):
        return None
    card = p.toolbox.call("compare_allocation", weights=p.scenario.weights)
    named = {row.instrument: row for row in card.rows if decimal(row.change)}
    if not named:
        return None
    out = [row for row in named.values() if decimal(row.change) < 0]
    into = [row for row in named.values() if decimal(row.change) > 0]
    total = sum((abs(decimal(row.change)) for row in out), Decimal(0))
    told = (
        f"You would move {inr(money(total))}: out of {listed([row.name for row in out])} and into "
        f"{listed([row.name for row in into])}."
    )
    caution = "Selling can cost a fee and tax, which isn’t counted here. Kosh can’t move it."
    return Reply(
        "mix",
        [block("computed_result", told), block("limitation", caution)],
        routing="local_calculation",
        focus=p.focus,
        scenario=p.scenario,
        suggestions=[chip("How did you work that out?")],
    )


# Earlier what-ifs -------------------------------------------------------------


def _again(p: "Planner", inputs: ScenarioInputs) -> Reply:
    if isinstance(inputs, PriceInputs):
        return p._price([{k: Decimal(v) for k, v in inputs.moves.items()}])
    if isinstance(inputs, MixInputs):
        return p._mix(inputs.weights, list(inputs.weights))
    return p._goal(inputs, GOAL)


def together(p: "Planner") -> dict[str, Decimal] | None:
    """The last two price what-ifs as one, when they move different holdings."""
    tried = [one.moves for one in p.tried if isinstance(one, PriceInputs)][:2]
    if len(tried) != 2 or tried[0].keys() & tried[1].keys():
        return None
    return {key: Decimal(value) for key, value in (tried[1] | tried[0]).items()}


def retried(p: "Planner") -> Reply | None:
    """“Go back to the first one.”"""
    found = RETRIED.search(p.u.text)
    if not found or len(p.tried) < 2 or not _plain(p) or not set(p.u.words) & RETURNING:
        return None
    if not p._only(RETURNING, _words(found[0]), GROUPS["that"], _words("what if version")):
        return None
    oldest = found[1] in {"first", "original", "earliest"}
    return _again(p, p.tried[-1] if oldest else p.tried[1])


def moved_too(p: "Planner") -> Reply | None:
    """“…and if equity went down 8 at the same time” adds a move to the ones already there."""
    before = _prices(p)
    percents = p._sized()
    if not before or not percents or not p.u.said(*BESIDES) or not p.u.any("fall", "rise"):
        return None
    chosen = p._choose(p.u.words, p.question)
    if not chosen or p.u.any("goal", "test"):
        return None
    signed = p._signed(percents, default_fall=True)[0]
    moves = {k: Decimal(v) for k, v in before.items()} | dict.fromkeys(chosen, signed)
    return p._price([moves])


def still_worth(p: "Planner") -> Reply | None:
    """“What am I worth then?” right after a what-if means after it."""
    before, words = _prices(p), set(p.u.words)
    if not before or p._kind() != "price" or not _plain(p) or p.u.any("goal", "test", "why"):
        return None
    if not (words & LEFTOVER and words & AMOUNT) or p.route or p._names_a_holding():
        return None
    if not p._only(LEFTOVER, AMOUNT, GROUPS["ask"], GROUPS["that"], _words("portfolio over up")):
        return None
    return p._price([{k: Decimal(v) for k, v in before.items()}])


# What a price change does to the goal -----------------------------------------


def _moves_meant(p: "Planner") -> dict[str, str]:
    """Moves named in this question, or else the ones it points back to."""
    u = p.u
    if (percents := p._sized()) and u.any("fall", "rise"):
        clauses = dict(p._clauses())
        if not clauses and (earlier := _same_size(p, percents[0])):
            return earlier
        chosen = p._choose(u.words, p.question)
        signed = p._signed(percents, default_fall=True)[0]
        moves = clauses or dict.fromkeys(chosen, signed)
        return {key: _percent(value) for key, value in moves.items()}
    points = set(u.words) & EFFECT or u.said("make up")
    return _prices(p) if p._kind() == "price" and points and _plain(p) else {}


def _same_size(p: "Planner", percent: Decimal) -> dict[str, str]:
    """“That 15% drop” is one worked out earlier, even with another subject in between."""
    if not re.search(r"\b(?:that|the|this) -?\d[\d.]*\s*(?:%|percent)", p.question, re.I):
        return {}
    for one in p.tried:
        if isinstance(one, PriceInputs):
            moves = dict(one.moves)
            if any(abs(Decimal(value)) == abs(percent) for value in moves.values()):
                return moves
    return {}


def _percent(value: Decimal) -> str:
    from kosh.price_moves import percent_text

    return percent_text(value)


def goal_after(p: "Planner") -> Reply | None:
    """“And what would that do to my goal?”"""
    u, words = p.u, set(p.u.words)
    if not words & AIM or u.amounts or u.date or u.within or u.months or u.any("test", "rate"):
        return None
    if u.any("monthly") or u.said(*RECOVER):
        return None
    moves = _moves_meant(p)
    if not moves:
        return None
    plan = p.toolbox.goal_plan()
    taken = p.toolbox.moved_start(plan, moves)
    if not taken:
        reply = p._goal_status()
        names = listed([short_name(item) for item in moves])
        told = f"{names} isn’t set aside for this goal, so its path stays the same."
        reply.blocks.insert(0, block("observed_fact", told))
    else:
        saved = GoalInputs(
            monthly=money(decimal(plan.monthly)),
            target_date=plan.target_date,
            annual_return=plan.annual_return,
        )
        card = p.toolbox.call(
            "simulate_goal_path", **saved.model_dump(exclude={"kind"}), moves=moves
        )
        reply = Reply(
            "goal_after",
            after_moves_blocks(card, moves, money(taken), p.depth),
            routing="local_calculation",
        )
        reply.suggestions = [
            chip("What would make up for it?", "How much more a month would make up for it?")
        ]
    # Still about the price move, so “and if it was 20%?” changes that.
    reply.focus = Focus(kind="price", instruments=list(moves), percents=list(moves.values())[:1])
    reply.scenario = PriceInputs(moves=moves)
    return reply


def making_up(p: "Planner") -> Reply | None:
    """“How much would I need to add each month to make up for it?”"""
    u, before = p.u, _prices(p)
    if not before or p._kind() != "price" or not _plain(p):
        return None
    needs = u.any("monthly") and set(u.words) & _words("need must take have should")
    if not (u.said(*RECOVER) or needs) or u.any("test", "order"):
        return None
    plan = p.toolbox.goal_plan()
    taken = p.toolbox.moved_start(plan, before)
    if taken >= 0:
        return None
    saved = p.toolbox._goal_path(plan)
    level = p.toolbox.call("reach_goal", target=saved.end_value, moves=before)
    p.toolbox.cards.clear()
    full = p.toolbox.call("reach_goal", moves=before)
    more = decimal(level.needed) - decimal(plan.monthly)
    by = long_date(plan.target_date)
    blocks = [
        block(
            "computed_result",
            f"{inr(money(more))} more a month, {inr(level.needed)} in all, would bring you back to "
            f"where your saved plan ends on {by}.",
        )
    ]
    if decimal(saved.shortfall):
        reaching = f"Reaching {inr(full.target)} by then would take {inr(full.needed)} a month."
        blocks.append(block("computed_result", reaching))
    blocks.append(
        block("scenario_assumption", "This assumes the fall lasts and nothing else changes.")
    )
    return Reply(
        "making_up",
        blocks,
        routing="local_calculation",
        focus=p.focus,
        scenario=p.scenario,
        suggestions=[chip("How is my goal going?")],
    )


def at_once(p: "Planner") -> Reply | None:
    """“What if both drop 10 and I add 5k a month?” changes the start and the payments."""
    u, words = p.u, set(p.u.words)
    if len(u.amounts) != 1 or not u.any("fall", "rise") or not u.any("monthly"):
        return None
    percents = p._sized() or (u.numbers if len(u.numbers) == 1 and u.numbers[0] <= 100 else ())
    if len(percents) != 1 or u.any("test", "order", "rate", "yearly"):
        return None
    everything = [r["instrument"] for r in p._investments() if r["value"] is not None]
    chosen = everything if words & GROUPS["both"] else p._choose(u.words, p.question)
    if not chosen:
        return None
    signed = p._signed(percents, default_fall=True)[0]
    moves = dict.fromkeys(chosen, _percent(signed))
    return _with_payments(p, moves, u.amounts[0])


def on_top(p: "Planner") -> Reply | None:
    """“And if I also add 5000 a month” after a fall keeps the fall. “Also” says so."""
    u, moves = p.u, _prices(p)
    also = u.said(*BESIDES) or p.last == "goal_after" and u.said("and")
    if not moves or not also or len(u.amounts) + len(u.numbers) != 1 or p._kind() != "price":
        return None
    if u.percents or u.date or u.months or u.any("fall", "rise", "test", "order"):
        return None
    if not u.any("monthly") and p.last != "goal_after":
        return None
    amount = (*u.amounts, *u.numbers)[0]
    return _with_payments(p, moves, amount) if amount >= 100 else None


def _with_payments(p: "Planner", moves: dict[str, str], amount: Decimal) -> Reply | None:
    """A price change and another monthly amount, worked out as one plan."""
    plan = p.toolbox.goal_plan()
    now, u = decimal(plan.monthly), p.u
    monthly = now + amount if u.has("more") else now - amount if u.has("less") else amount
    taken = p.toolbox.moved_start(plan, moves)
    if monthly < 0 or not taken:
        return None
    card = p.toolbox.call(
        "simulate_goal_path",
        monthly=money(monthly),
        target_date=plan.target_date,
        annual_return=plan.annual_return,
        moves=moves,
    )
    return Reply(
        "goal_after",
        after_moves_blocks(card, moves, money(taken), p.depth),
        routing="local_calculation",
        focus=Focus(
            kind="price", instruments=list(moves)[:20], percents=list(dict.fromkeys(moves.values()))
        ),
        scenario=PriceInputs(moves=moves),
    )


SO_WHAT = _words(
    "what does would did do that this it get gets me leave leaves put us still short by how much "
    "enough so where reach there far off left"
)


def so_what(p: "Planner") -> Reply | None:
    """“What does that get me?” and “still short?” about the plan on the table."""
    words = set(p.u.words)
    if p._kind() != "goal" or not _plain(p) or not p.u.words or not words <= SO_WHAT | {"and"}:
        return None
    if not words & _words("short enough reach far off") and not p.u.said(
        "get me", "gets me", "leave me", "leaves me"
    ):
        return None
    return p._goal(p.scenario, GOAL) if isinstance(p.scenario, GoalInputs) else p._goal_status()


# Prices of what the goal pays for ----------------------------------------------


SMALL = _words("and what about if it was were at with try say hits hit only just")


def _needs_more(p: "Planner") -> bool:
    words = set(p.u.words)
    return bool(words & _words("need needs have must should")) and bool(
        words & _words("save saving more monthly month put add")
    )


def _dearer_needs(p: "Planner", rate: str) -> Reply:
    """What the goal takes each month when its cost rises with prices."""
    plan = p.toolbox.goal_plan()
    card = p.toolbox.call(
        "simulate_goal_path",
        monthly=money(decimal(plan.monthly)),
        target_date=plan.target_date,
        annual_return=plan.annual_return,
        prices_rise=rate,
    )
    p.toolbox.cards.clear()
    found = p.toolbox.call("reach_goal", target=card.target)
    more = decimal(found.needed) - decimal(plan.monthly)
    told = f"If prices rise {pct(rate)} a year, reaching what {inr(plan.target)} buys today takes "
    told += f"{inr(found.needed)} a month by {long_date(plan.target_date)}."
    if more > 0:
        told += f" That is {inr(money(more))} more a month than your plan."
    return Reply(
        "dearer",
        [
            block("computed_result", told),
            block("scenario_assumption", "This is only as good as the rate, which nobody knows."),
        ],
        routing="local_calculation",
        focus=GOAL.model_copy(update={"concept": "inflation", "percents": [rate]}),
        suggestions=[chip("What if prices rose 4% a year?")],
    )


def dearer(p: "Planner") -> Reply | None:
    """“What if things cost 6% more every year?” raises the target. It isn't growth."""
    u, words = p.u, set(p.u.words)
    if u.amounts or u.any("test", "order") or words & GROWING or p._names_a_holding():
        return None
    talking = p.focus is not None and p.focus.concept == "inflation"
    asked = (*u.percents, *u.numbers)
    if talking and p.focus and p.focus.percents and _plain(p) and _needs_more(p):
        return _dearer_needs(p, p.focus.percents[0])
    if talking and len(asked) == 1 and 0 < asked[0] < 30 and p._only(SMALL):
        size_given = True  # “and 4%?” right after another rate
    elif talking and words & AIM and words & EFFECT and _plain(p):
        size_given = False  # “Does that affect my goal?” after asking what inflation is
    elif len(u.percents) == 1 and words & DEARER and words & UPWARD:
        size_given = True
        if not (u.any("yearly") or "inflation" in words):
            return None
    else:
        return None
    if p._practising() or p.workspace.route == "lab":
        return None
    plan = p.toolbox.goal_plan()
    rate = _percent(abs(asked[0])) if size_given else "5"
    card = p.toolbox.call(
        "simulate_goal_path",
        monthly=money(decimal(plan.monthly)),
        target_date=plan.target_date,
        annual_return=plan.annual_return,
        prices_rise=rate,
    )
    blocks = dearer_blocks(card, rate)
    if not size_given:
        told = "You didn’t give a rate, so this uses 5% a year. Say another one to change it."
        blocks.insert(0, block("scenario_assumption", told))
    return Reply(
        "dearer",
        blocks,
        routing="local_calculation",
        focus=GOAL.model_copy(update={"concept": "inflation", "percents": [rate]}),
        scenario=p.scenario if isinstance(p.scenario, GoalInputs) else None,
        suggestions=[
            chip("What would I need each month?", "So how much do I need to save a month?"),
            chip("What is inflation?"),
        ],
    )
