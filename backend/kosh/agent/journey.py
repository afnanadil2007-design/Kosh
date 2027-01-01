"""Requests about the conversation itself, or about what is on the screen beside it.

“Show me”, “compare it with 25%”, “explain the chart I’m looking at”, “take me back and sum up what
we learned”. Each takes its subject from the last what-if or from the page the browser reported,
and hands complete inputs to the same calculations as any other question.
"""

import re
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

from kosh.agent import everyday
from kosh.agent.contracts import (
    Focus,
    GoalInputs,
    MixInputs,
    PriceInputs,
    ScenarioInputs,
)
from kosh.agent.language import GROUPS, understand
from kosh.agent.reply import Reply, chip
from kosh.agent.wording import block, inr, moved_names, pct, priced_on, signed, whole
from kosh.assistant_runtime import AnswerBlock
from kosh.common import DomainError, add_months, day, decimal, listed, long_date, money
from kosh.instruments import short_name
from kosh.price_moves import CASH, percent_text

if TYPE_CHECKING:
    from kosh.agent.planner import Planner
    from kosh.agent.toolbox import Toolbox

GOAL = Focus(kind="goal", route="scenario", element="explore.goal")
BESIDE = frozenset("compare compared comparing versus vs against beside alongside".split())
AGAINST = re.compile(r"\b(?:with|next to|to|against|versus|vs|and|beside|alongside)\b")
WAITING = frozenset("date later longer wait waiting deadline postpone delay delaying".split())
SAVING = frozenset("more monthly month contributing contribution saving adding".split())
PLANNED = re.compile(r"\b(?:planned|plan|already|currently|right now|at the moment|today)\b")
SAVED = re.compile(r"\b(?:my|the|what i have|current|saved|original|existing) ?(?:plan|now)\b")


def _words(p: "Planner") -> set[str]:
    return set(p.u.words)


# Showing what was just worked out --------------------------------------------------


SCREENING = frozenset("on up bring pull put get screen the here visually now my page".split())
ON_PAGE = re.compile(r"\bon (?:to )?(?:the|my) (?:page|screen)\b")


def shown(p: "Planner") -> Reply | None:
    """“Show me”, with nothing else said, is about the last answer."""
    raised = re.search(r"\b(?:bring|pull|put|get)\b.*\b(?:up|screen)\b", p.u.text)
    raised = raised or ON_PAGE.search(p.u.text)
    if not (p.u.any("see") or raised) or p.route or p.u.any("test", "order"):
        return None
    # Any verb will do in “stick it on the page”.
    verb = frozenset(p.u.words[:1]) if ON_PAGE.search(p.u.text) and p.u.any("that") else frozenset()
    if not p._only(GROUPS["see"], GROUPS["that"], SCREENING, verb):
        return None
    if p._kind() in {"price", "mix", "goal"} and p.scenario is not None:
        return p.show()
    if p._kind() in {"ranking", "holding"} and p.workspace.route != "scenario":
        reply = p._point_at("overview.allocation")
        reply.focus = p.focus  # “that asset” still means the one just named
        return reply
    return None


# Two what-ifs side by side ------------------------------------------------------------


SIDE_BY_SIDE = re.compile(r"\b(?:next to|side by side|up against|stack(?:ed)? (?:it|that|this))\b")


def beside(p: "Planner") -> Reply | None:
    """“Compare it with a 25% fall”, “…with changing my goal date”, “…with my plan”."""
    if reply := _last_two(p):
        return reply
    if not (_words(p) & BESIDE or SIDE_BY_SIDE.search(p.u.text)) or p.u.any("test", "order"):
        return None
    if isinstance(p.scenario, PriceInputs) and p._kind() == "price":
        return _beside_price(p, p.scenario)
    if isinstance(p.scenario, GoalInputs) and p._kind() == "goal":
        return _both_named(p) or _beside_goal(p, p.scenario)
    return None


def _both_named(p: "Planner") -> Reply | None:
    """“20,000 a month or two years later” names both plans, whatever is on screen."""
    ways = p._two_ways(_saved(p))
    return p._side_by_side(*ways) if ways else None


TOGETHER = frozenset("side together put set".split())
PAIR = frozenset("two both them those these each other last".split())


def _last_two(p: "Planner") -> Reply | None:
    """“Show me both” and “compare the two”: the last two what-ifs of the same kind."""
    if p.u.numbers or p.u.percents or p.u.amounts or p.u.date or p.u.any("holding", "test"):
        return None
    # “Both” alone means both holdings, so this needs a word like show or compare.
    if (
        not _words(p) & {"two", "both", "each"}
        or not (p.u.any("see") or _words(p) & BESIDE or "together" in p.u.words)
        or not p._only(PAIR, BESIDE, GROUPS["see"], GROUPS["that"], TOGETHER)
    ):
        return None
    if p.scenario is None or p._kind() != p.scenario.kind:
        return None
    now = p.scenario
    earlier = next((one for one in p.tried if one.kind == now.kind and one != now), None)
    if isinstance(now, PriceInputs) and isinstance(earlier, PriceInputs):
        cases = [{k: Decimal(v) for k, v in one.moves.items()} for one in (earlier, now)]
        return p._price(cases, shows=1)
    if isinstance(now, GoalInputs):
        first = earlier if isinstance(earlier, GoalInputs) else _saved(p)
        return p._side_by_side(first, now) if first != now else None
    return None


def nothing_beside(p: "Planner") -> Reply | None:
    """“Compare those two” before there are two. It comes last, after every pair it could mean."""
    if p.scenario or p.tried or p._kind() == "strategy" or not _words(p) & BESIDE:
        return None
    if not _words(p) & PAIR or not p._only(PAIR, BESIDE, GROUPS["see"], GROUPS["that"], TOGETHER):
        return None
    return Reply(
        "nothing_beside",
        [block("education", "There aren’t two what-ifs to compare yet. Try one, then another.")],
        focus=p.focus,
        clarifying=True,
        suggestions=[chip("What if everything fell by 10%?"), chip("What if I save 500 more?")],
    )


def _beside_price(p: "Planner", before: PriceInputs) -> Reply | None:
    percents = p._sized() or (p.u.numbers if len(p.u.numbers) == 1 else ())
    if len(percents) != 1 or not 0 < abs(percents[0]) <= 1000 or p.u.any("goal", "monthly"):
        return None
    named = p._named(p.u.words, p.question)
    old = {key: Decimal(value) for key, value in before.moves.items()}
    size = abs(percents[0])
    if p.u.any("fall", "rise"):
        size = -size if p.u.has("fall") else size
    elif next(iter(old.values())) < 0:
        size = -size
    new = dict.fromkeys(named or old, size)
    if new == old:
        return None
    reply = p._price([old, new], shows=1)
    reply.suggestions = [
        chip("Show it in Explore"),
        chip("What would that do to my goal?"),
    ]
    return reply


def _saved(p: "Planner") -> GoalInputs:
    plan = p.toolbox.goal_plan()
    return GoalInputs(
        monthly=money(decimal(plan.monthly)),
        target_date=plan.target_date,
        annual_return=plan.annual_return,
    )


def _beside_goal(p: "Planner", current: GoalInputs) -> Reply | None:
    text = re.sub(r"[’'`]", "", p.question.lower())
    parts = AGAINST.split(text, maxsplit=1)
    other = understand(parts[1]) if len(parts) == 2 else p.u
    saved = _saved(p)
    note, changes = "", {}
    amount = next(iter((*other.amounts, *(n for n in other.numbers if n >= 100))), None)
    if amount is not None:
        base = decimal(saved.monthly) if other.has("more") else Decimal(0)
        changes["monthly"] = money(base + amount)
    if other.date:
        changes["target_date"] = other.date
    elif other.within:
        changes["target_date"] = add_months(p.toolbox.as_of, other.within)
    elif other.months:
        changes["target_date"] = add_months(saved.target_date, other.months)
    if not changes:
        words = set(other.words)
        reach = p.toolbox.aside().call("reach_goal")
        if words & WAITING:
            if reach.reached_on is None:
                raise DomainError(
                    f"At {inr(saved.monthly)} a month you wouldn’t reach the target within 50 "
                    "years, so there is no later date to compare."
                )
            changes["target_date"] = reach.reached_on
            note = (
                f"You didn’t name a date, so the second keeps {inr(saved.monthly)} a month and "
                f"waits until it is enough, on {long_date(reach.reached_on)}."
            )
        elif SAVED.search(text) or PLANNED.search(parts[-1]):
            changes = {"monthly": saved.monthly}
        elif words & SAVING:
            changes["monthly"] = reach.needed
            note = f"You didn’t name an amount, so the second uses {inr(reach.needed)} a month."
        else:
            return None
    second = saved.model_copy(update=changes)
    if day(second.target_date) <= day(p.toolbox.as_of):
        raise DomainError("Choose a target date in the future.")
    if second == current:
        return None
    reply = p._side_by_side(current, second)
    if note:
        reply.blocks.insert(0, block("scenario_assumption", note))
    return reply


# What the chart on screen shows ----------------------------------------------------------

CHART = frozenset(
    "picture pictures image drawing chart charts graph graphs lines bars diagram plot curve".split()
)
READING = frozenset("explain mean means meaning showing shows show read understand tell".split())
LOOKING = re.compile(r"\b(?:looking at|on (?:my|the|this) screen|in front of me|am i seeing)\b")


def chart(p: "Planner") -> Reply | None:
    """“Explain the chart I’m looking at”, from the figures it is drawn with."""
    words = _words(p)
    asks = words & READING or words & GROUPS["ask"]
    looking = LOOKING.search(p.question.lower())
    if not asks or not (words & CHART or looking) or p.u.percents or p.u.amounts:
        return None
    if words & {"draw", "make", "as", "instead", "switch"} or p.u.any("where", "example"):
        return None
    if p.toolbox.empty or p.route not in {None, p.workspace.route}:
        return None
    if p.workspace.route == "lab" and p.workspace.test is None and words & CHART:
        told = (
            "There’s no finished test on this page yet, so there is no chart to read. Run one and "
            "it draws two lines: the rule, and simply holding from the same start."
        )
        return Reply(
            "chart",
            [block("limitation", told)],
            focus=p.focus,
            scenario=p.scenario,
            certain=True,
            suggestions=[chip("Set up a test"), chip("What is a backtest?")],
        )
    on_page, inputs = p.workspace.route, p.workspace.scenario
    if on_page == "scenario" and inputs is not None:
        blocks, focus = _explore_chart(p, inputs)
    elif on_page == "overview" and (words & CHART or "chart" in p.question.lower()):
        blocks, focus = _mix_chart(p)
    else:
        return None
    return Reply(
        "chart",
        blocks,
        routing="local_lookup",
        focus=focus,
        scenario=inputs or p.scenario,
        certain=True,
        suggestions=[chip("What would that do to my goal?")]
        if inputs and inputs.kind == "price"
        else [chip("What can I do here?")],
    )


def _explore_chart(p: "Planner", inputs: ScenarioInputs) -> tuple[list[AnswerBlock], Focus]:
    look = p.toolbox.aside()
    if isinstance(inputs, PriceInputs):
        case = look.call("simulate_market_shock", cases=[inputs.moves]).cases[0]
        change = decimal(case.change)
        told = (
            f"There are two bars. The top one is what you’ve recorded, {inr(case.total_before)}. "
            f"The one below is the what-if, {inr(case.total_after)}, with "
            f"{moved_names(inputs.moves)}."
        )
        length = "shorter" if change < 0 else "longer"
        names = listed([short_name(item) for item in inputs.moves])
        why = (
            f"Each colour is one holding, and the last part is cash. The lower bar is {length} "
            f"because {names} would be worth {inr(money(abs(change)))} "
            f"{'less' if change < 0 else 'more'}. Everything else keeps its length."
        )
        focus = Focus(
            kind="price", instruments=list(inputs.moves), percents=list(inputs.moves.values())[:1]
        )
        last = "It is arithmetic on your records. It isn’t a forecast."
        return [
            block("computed_result", told),
            block("education", why),
            block("scenario_assumption", last),
        ], focus
    if isinstance(inputs, MixInputs):
        card = look.call("compare_allocation", weights=inputs.weights)
        moved = max(card.rows, key=lambda row: abs(decimal(row.change)))
        told = (
            f"Both bars are {inr(card.total)}, so they are the same length. The top one is how it "
            "is split now, and the one below is the what-if."
        )
        biggest = (
            f"The biggest difference is {moved.name}: {pct(moved.before_pct)} now and "
            f"{pct(moved.after_pct)} in the what-if."
        )
        focus = Focus(
            kind="mix", route="scenario", element="explore.mix", instruments=list(inputs.weights)
        )
        return [block("computed_result", told), block("computed_result", biggest)], focus
    card = look.call("simulate_goal_path", **inputs.model_dump(exclude={"kind"}))
    path = card.proposed or card.saved
    short = decimal(path.shortfall)
    told = (
        f"The line for the what-if climbs to {whole(path.end_value)} by "
        f"{long_date(path.target_date)}, adding {inr(path.monthly)} a month. The other line is "
        f"your saved plan, which ends at {whole(card.saved.end_value)}."
    )
    target = f"The dashed line across the top is your target, {inr(card.target)}. " + (
        f"The space between it and the end of the what-if is the {whole(path.shortfall)} still "
        "missing."
        if short
        else "The what-if reaches it."
    )
    rate = decimal(path.annual_return)
    shape = (
        f"The line bends up because it assumes steady growth of {pct(rate)} a year. Real prices "
        "don’t move that smoothly."
        if rate
        else "It is nearly straight because it assumes no growth, only the money you add."
    )
    return [
        block("computed_result", told),
        block("computed_result", target),
        block("scenario_assumption", shape),
    ], GOAL


def _mix_chart(p: "Planner") -> tuple[list[AnswerBlock], Focus]:
    rows = [r for r in p.toolbox.state["allocation"] if r["value"] is not None and r["share_pct"]]
    rows.sort(key=lambda row: -decimal(row["share_pct"]))
    parts = [f"{short_name(r['instrument'])} {pct(decimal(r['share_pct']))}" for r in rows[:4]]
    summary = p.toolbox.aside().call("get_portfolio_summary")
    told = (
        f"It splits your recorded total, {inr(summary.total)}, into what it is made of: "
        f"{listed(parts)}."
    )
    why = "The longer a part is, the more of your money is in it, so its price matters more."
    blocks = [block("observed_fact", told), block("education", why)]
    if priced := priced_on(summary):
        blocks.append(block("observed_fact", priced))
    held = [row["instrument"] for row in rows if row["instrument"] != CASH]
    return blocks, Focus(kind="ranking", instruments=held[:20])


# What the conversation has worked out -------------------------------------------------------

RECAP = re.compile(
    r"\bwhat (?:have |did |ve )?we(?:ve)? (?:just )?(?:learn(?:t|ed)?|cover(?:ed)?|"
    r"found|find|do|done|tr(?:y|ied)|look(?:ed)? at|work(?:ed)? out|talk(?:ed)? about|"
    r"discuss(?:ed)?|compar(?:e|ed)|see|seen)\b|"
    r"\b(?:give|tell) me the (?:short version|gist|rundown|highlights)\b|"
    r"\b(?:recap|sum up|summar(?:y|ise|ize)|go over|remind me)\b[^.?!]*"
    r"\b(?:we|weve|us|chat|conversation|so far|everything|that|this|today)\b|"
    r"^(?:(?:so|ok|okay|please|now|can you|could you|give me a|a|quick) )*(?:recap|sum up|summary)"
    r"(?: please)?$"
)


def recap(p: "Planner") -> Reply | None:
    """“Summarise what we learned.” Every figure is worked out again from the saved inputs."""
    text = re.sub(r"[’'`?.!,]", "", p.question.lower()).strip()
    if not RECAP.search(text) or p.element or p._practising() or p.u.any("test"):
        return None
    if {"journal", "document", "entries", "notes", "portfolio", "goal"} & _words(p):
        return None
    if not p.tried:
        return None
    if MOVING.search(p.question):  # half of it would be left undone without a word
        return None
    look = p.toolbox.aside()
    lines = []
    if not look.empty:
        summary = look.call("get_portfolio_summary")
        lines.append(f"Your recorded total is {inr(summary.total)}.")
    for inputs in reversed(p.tried[:4]):
        lines.append(_in_short(look, inputs))
    left = len(p.tried) - 4
    if left > 0:
        lines.append(f"There {'was' if left == 1 else 'were'} {left} earlier.")
    return Reply(
        "recap",
        [
            *[block("computed_result", line) for line in lines],
            block(
                "scenario_assumption",
                "Those are what-ifs on recorded prices. Nothing you own or planned has changed.",
            ),
        ],
        routing="local_calculation",
        focus=p.focus,
        scenario=p.scenario,
        certain=True,
        suggestions=[chip("Go back to the first one")] if len(p.tried) > 1 else [],
    )


def _in_short(look: "Toolbox", inputs: ScenarioInputs) -> str:
    if isinstance(inputs, PriceInputs):
        case = look.call("simulate_market_shock", cases=[inputs.moves]).cases[0]
        return (
            f"With {moved_names(inputs.moves)}, it would be {inr(case.total_after)} "
            f"({signed(case.change_pct or '0')})."
        )
    if isinstance(inputs, MixInputs):
        parts = [
            f"{short_name(item)} {percent_text(decimal(share).quantize(Decimal('0.01')))}%"
            for item, share in inputs.weights.items()
        ]
        return f"You tried a mix of {listed(parts[:4])}. The total stays the same."
    card = look.call("simulate_goal_path", **inputs.model_dump(exclude={"kind"}))
    path = card.proposed or card.saved
    ending = (
        f"{whole(path.shortfall)} short of your {inr(card.target)} goal"
        if decimal(path.shortfall)
        else f"enough for your {inr(card.target)} goal"
    )
    rate = decimal(path.annual_return)
    growth = f" and {pct(rate)} growth a year" if rate else ""
    return (
        f"Saving {inr(path.monthly)} a month until {long_date(path.target_date)}{growth} gets you "
        f"to {whole(path.end_value)}, {ending}."
    )


# Two requests in one sentence -----------------------------------------------------------------

JOINED = re.compile(r"\s*(?:[,;.]\s*)?\b(?:and then|and also|and|then)\b\s+|\s*[;.]\s+", re.I)


def two_requests(p: "Planner") -> Reply | None:
    """“Take me to Overview and summarise what we learned”: a move, then a question."""
    if p.nested or p.u.any("order"):
        return None
    for cut in JOINED.finditer(p.question):
        first, second = p.question[: cut.start()].strip(), p.question[cut.end() :].strip()
        if not first or not second:
            continue
        for move, ask in ((first, second), (second, first)):
            if reply := _moved_and_answered(p, move, ask):
                return reply
    return None


MOVING = re.compile(
    r"\b(?:put|send|bring|drop|return|get|take) me (?:back )?(?:on|onto|to|at|in|into)\b\s*", re.I
)


def _moved_and_answered(p: "Planner", move: str, ask: str) -> Reply | None:
    # “Put me back on” and “send me to” ask to be taken somewhere.
    move = MOVING.sub("take me to ", move)
    trial = p.part(move, p.toolbox.aside())
    going = trial.navigate() or everyday.understood(trial)
    route = going.focus.route if going and going.focus and going.frame == "navigate" else None
    if route is None or route in {"journal", "ai"}:
        return None
    here = p.workspace
    moved = (
        here
        if route == here.route
        else here.model_copy(
            update={"route": route, "previous_route": here.route, "scenario": None, "test": None}
        )
    )
    look = p.toolbox.aside()
    look.workspace = moved
    tried = p.part(ask, look).respond()
    if tried is None or tried.clarifying or tried.guessed or tried.frame in {"navigate", "locate"}:
        return None
    if route != here.route:
        p.toolbox.call("navigate", route=route)
    p.toolbox.workspace = moved
    reply = p.part(ask, p.toolbox).respond()
    assert reply is not None
    return replace(reply, certain=True)


CHOOSING = re.compile(
    r"\bwhich(?: one| way| of (?:them|those|these|the two))? "
    r"(?:would|should|do|is|looks?|seems?)\b|"
    r"\bwhat would you (?:do|pick|choose|go for)\b"
)
PREFERS = frozenset(
    "go pick choose prefer recommend take do better best suggest favour favor smarter".split()
)


def choosing(p: "Planner") -> Reply | None:
    """“Which would you go for?” after a plan. Kosh gives the trade-off and leaves the choice."""
    if p._kind() != "goal" or not isinstance(p.scenario, GoalInputs):
        return None
    if not _words(p) & PREFERS or not CHOOSING.search(p.u.text):
        return None
    if p.u.percents or p.u.any("holding", "order", "test"):
        return None
    if reply := _both_named(p):
        return reply
    if p.u.amounts or p.u.date or p.u.within or p.u.months or any(n >= 100 for n in p.u.numbers):
        return None
    first, second = p.ways if len(p.ways) == 2 else (p.scenario, _saved(p))
    if first == second:
        return None
    reply = p._side_by_side(first, second)
    told = "I can’t choose for you. It depends on what you can spare and how long you can wait."
    reply.blocks.insert(0, block("limitation", told))
    return reply


FRAMES: tuple[Callable[["Planner"], Reply | None], ...] = (
    choosing,
    two_requests,
    recap,
    chart,
    beside,
    shown,
)


def about_this(p: "Planner") -> Reply | None:
    """The one entry in the planner's list."""
    for frame in FRAMES:
        if reply := frame(p):
            return reply
    return None
