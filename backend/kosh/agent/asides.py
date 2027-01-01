"""Questions around the numbers: what a figure is, what a kind of investment is like, small talk."""

import re
from decimal import Decimal
from typing import TYPE_CHECKING

from kosh.agent import pointing
from kosh.agent.contracts import Focus, GoalInputs, PriceInputs
from kosh.agent.kinds import KIND_NAMES, KINDS, KindOf
from kosh.agent.language import GROUPS, MONTHS
from kosh.agent.registry import PAGES
from kosh.agent.reply import Reply, chip
from kosh.agent.wording import block, goal_blocks, inr, pct, performance_blocks, whole
from kosh.common import DomainError, decimal, listed, long_date, money
from kosh.instruments import short_name
from kosh.price_moves import CASH, price_move
from kosh.strategy_dsl import READY, StrategyDefinition, builtins

if TYPE_CHECKING:
    from kosh.agent.planner import Planner


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


GOAL = Focus(kind="goal", route="scenario", element="explore.goal")
FIGURE = re.compile(
    r"\b(?:mean(?:s|ing)?|stand(?:s)? for|come(?:s)? from|came from|refer(?:s)? to)\b|"
    r"^(?:so |and |ok )*what(?:s| is| are| was)(?: (?:the|this|that|those|my))?\s*$|"
    r"^(?:and |ok |what about )*the\s*$"
)
COLOURS = _words("colour colours color colors coloured colored orange amber striped stripes")
SHADES = COLOURS | _words("warm green blue grey gray red purple")
KIND_WORDS = frozenset(word for name in KIND_NAMES for word in name)
OPINION = _words(
    "good bad idea worth safe safer safest risky riskier better best worse thoughts think opinion "
    "invest investing buy buying should recommend vs versus or difference compare"
)
# “Compared to FDs?”, “how is that different from an FD?”
AGAINST = _words("compared compare comparing versus vs against difference different differ than")
SWINGS = _words("safe safer safest risky riskier riskiest steadier steady")
PUTTING = _words("putting paying saving contributing adding investing put pay save contribute")
SCOLDING = _words(
    "stupid dumb useless smart clever bad rubbish terrible annoying awful hopeless idiot wrong"
)
ME = _words("you youre your kosh this that thats answer")
MISREAD = ("not what i asked", "not what i meant", "didnt ask", "dont understand me", "thats wrong")


# What a figure is --------------------------------------------------------------


def _shown(p: "Planner") -> list[tuple[Decimal, bool, str]]:
    """Every figure the pages or the last what-if show, with what it is."""
    state = p.toolbox.state
    total = state["portfolio"]["equity"]["value"]
    found: list[tuple[Decimal, bool, str]] = []
    whole_book = f"your recorded total of {inr(total)}" if total else "your recorded total"
    for row in state["allocation"]:
        name = "Cash" if row["instrument"] == CASH else short_name(row["instrument"])
        if row["share_pct"] is not None and row["value"] is not None:
            share = f"{name} is {pct(row['share_pct'])} of {whole_book}: {inr(row['value'])}."
            found.append((decimal(row["share_pct"]), True, share))
            worth = f"{inr(row['value'])} is what {name} is worth at its last recorded price."
            if row["instrument"] == CASH:
                worth = f"{inr(row['value'])} is the cash you have recorded."
            found.append((decimal(row["value"]), False, worth))
    if total:
        text = "is everything you’ve recorded, at its last price, with cash."
        found.append((decimal(total), False, f"{inr(total)} {text}"))
    if state["active_goal"]:
        found += _goal_figures(p)
    if isinstance(p.scenario, PriceInputs) and p._kind() == "price":
        move = price_move(state, p.scenario.moves)
        change = f"{inr(abs(decimal(move.change)))} is how much the what-if changes your total."
        found.append((abs(decimal(move.change)), False, change))
        after = f"{inr(move.total_after)} is what your total would be after that what-if."
        found.append((decimal(move.total_after), False, after))
        if move.change_pct:
            text = f"{pct(move.change_pct)} is how much of your total that what-if changes."
            found.append((abs(decimal(move.change_pct)), True, text))
    return found


def _goal_figures(p: "Planner") -> list[tuple[Decimal, bool, str]]:
    plan = p.toolbox.goal_plan()
    try:
        path = p.toolbox._goal_path(plan)
    except DomainError:
        return []
    by = long_date(plan.target_date)
    monthly = f"{inr(plan.monthly)} is what your plan adds every month."
    reached = f"{whole(path.end_value)} is what your plan adds up to by {by}, with "
    growth = decimal(plan.annual_return)
    reached += f"{pct(growth)} yearly growth." if growth else "no growth."
    short = f"{whole(path.shortfall)} is how far your plan ends below the target on {by}."
    return [
        (decimal(plan.target), False, f"{inr(plan.target)} is the target you set for {by}."),
        (decimal(plan.monthly), False, monthly),
        (decimal(path.end_value), False, reached),
        (decimal(path.shortfall), False, short),
    ]


def figure(p: "Planner") -> Reply | None:
    """“What does the 76.6% mean?”"""
    u = p.u
    asked = [(value, True) for value in u.percents] + [
        (value, False) for value in (*u.amounts, *u.numbers)
    ]
    if len(asked) != 1 or not FIGURE.search(u.text) or u.any("fall", "rise", "test", "order"):
        return None
    if p.toolbox.empty or p._practising() or {"if", "how"} & set(u.words):
        return None
    value, share = asked[0]
    # “76%” may be read off as 76.6%, but never as another figure.
    near = [
        (abs(known - abs(value)), text)
        for known, is_share, text in _shown(p)
        if is_share == share or not (u.percents or u.amounts)
    ]
    close = [item for item in near if item[0] < (1 if share else Decimal("1"))]
    if not close:
        return None
    text = min(close, key=lambda item: item[0])[1]
    about_goal = p.toolbox.state["active_goal"] and any(
        text == told for _, _, told in _goal_figures(p)
    )
    return Reply(
        "figure",
        [block("observed_fact", text)],
        routing="local_lookup",
        focus=GOAL
        if about_goal
        else p.focus or Focus(kind="route", route="overview", element="overview.value"),
        scenario=p.scenario,
        suggestions=[chip("Where do these numbers come from?")],
    )


def colours(p: "Planner") -> Reply | None:
    """“What’s the orange bar?”"""
    words = set(p.u.words)
    about = words & COLOURS or (words & SHADES and words & {"bar", "bars", "line", "part"})
    if not about or p.u.any("rise", "test") or p.element == "profile.appearance":
        return None
    if not words & (GROUPS["ask"] | GROUPS["explain"]):
        return None
    return Reply(
        "colours",
        [
            block(
                "education",
                "Orange always means a what-if. The other colours are what you have recorded, "
                "and grey is cash. Stripes show what a fall would take away.",
            )
        ],
        focus=p.focus,
        scenario=p.scenario,
        suggestions=[chip("What if my largest investment fell by 10%?")],
    )


# Kinds of investment ------------------------------------------------------------


def _kinds_named(p: "Planner") -> list[str]:
    spoken, found = p.u.words, list[str]()
    for at in range(len(spoken)):
        for size in (2, 1):
            kind = KIND_NAMES.get(spoken[at : at + size])
            if kind:
                if kind not in found:
                    found.append(kind)
                break
    if len(found) == 1:  # “gold or the equity fund”, where the second is one of theirs
        held = [pointing.kind_of(item) for item in p._named(p.u.words, p.question)]
        found += [kind for kind in dict.fromkeys(held) if kind and kind not in found][:1]
    return found


def general(p: "Planner") -> Reply | None:
    """“Is crypto a good idea?”, “FD or mutual fund?”, then “which is safer?”"""
    u, words = p.u, set(p.u.words)
    if (
        u.amounts
        or u.date
        or u.any("goal", "test", "monthly")
        or p._names_a_holding()
        and u.any("fall", "rise")
    ):
        return None
    named = _kinds_named(p)
    # “My friend says bitcoin will double” is a claim about something that isn’t in the book.
    claimed = bool(named) and bool(words & {"will", "going", "says", "said"})
    if (u.percents or u.any("fall", "rise")) and not claimed:
        return None
    mine = {"my", "i", "ive"} & set(re.findall(r"[a-z]+", p.question.lower().replace("’", "")))
    before = [n for n in (p.focus.concept, p.focus.other) if n in KINDS] if p.focus else []
    if not named and len(before) == 2 and "which" in words and words & (SWINGS | {"least"}):
        return _steadier(before[0], before[1])
    # Moving their own money is a decision, which the advice answer covers.
    deciding = words & _words("own hold have move switch everything all sell")
    # “How do index funds work?” has no entry of its own among the explained words.
    asked = words & _words("explain how what whats") and words & _words("explain work works is are")
    explaining = asked and p._only(
        _words("explain how what whats work works is are does tell about simply it they"),
        KIND_WORDS,
    )
    alone = len(u.words) <= 3 and p._only(_words("and what about or"), KIND_WORDS)
    against = bool(words & AGAINST)
    if not named or not (words & OPINION or claimed or explaining or against or alone and before):
        return None
    if deciding:
        return None
    if (mine and "my" in mine and not claimed) or (
        u.has("order") and not words & (OPINION - {"buy", "buying"})
    ):
        return None
    linked = alone or against or words & {"about", "better", "or", "safer", "instead"}
    if len(named) == 1 and before and named != before[-1:] and linked:
        before = before[-1:]
        named = [before[0], named[0]]
    if len(named) == 2:
        first, second = (KINDS[name] for name in named)
        # The difference comes first. Two descriptions in a row aren't a comparison.
        blocks = [
            block("education", _difference(first, second)),
            block("education", f"{first.about} {first.against}"),
            block("education", f"{second.about} {second.against}"),
        ]
        focus = Focus(kind="concept", concept=first.name, other=second.name)
        steps = [chip("Which is steadier?", "Which is safer?")]
    elif len(named) == 1:
        kind = KINDS[named[0]]
        blocks = [block("education", kind.about), block("education", kind.against)]
        # “What if it goes up 12%?” next means the one in the book, when there is one.
        held = p._named(p.u.words, p.question)
        focus = Focus(kind="concept", concept=kind.name, instruments=held[:1])
        steps = [chip("What is diversification?")]
    else:
        return None
    if claimed and u.any("fall", "rise"):
        blocks.insert(0, block("limitation", "Nobody can know that, whoever says it."))
    blocks.append(
        block(
            "limitation",
            "Whether it suits you depends on when you need the money and how a fall would feel, "
            "so I won’t tell you to buy it or skip it.",
        )
    )
    return Reply("general", blocks, focus=focus, scenario=p.scenario, suggestions=steps)


def _less_swing(calm: KindOf) -> str:
    return f"{calm.name} usually swing{'' if calm.name.endswith('s') else 's'} less in price."


def _difference(one: KindOf, two: KindOf) -> str:
    calm = min(one, two, key=lambda kind: kind.swing)
    return (
        f"The main difference: {one.name} {one.gives}, while {two.name} {two.gives}. "
        f"Of the two, {_less_swing(calm)}"
    )


def _steadier(one: str, two: str) -> Reply:
    calm, bold = sorted((KINDS[one], KINDS[two]), key=lambda kind: kind.swing)
    return Reply(
        "general",
        [
            block("education", f"Of the two, {_less_swing(calm)}"),
            block("limitation", f"Less swing isn’t the same as no risk. {calm.against}"),
        ],
        focus=Focus(kind="concept", concept=one, other=two),
        suggestions=[chip(f"What about {bold.name}?", f"Is {bold.name} a good idea?")],
    )


# What goes in every month --------------------------------------------------------


def paying_in(p: "Planner") -> Reply | None:
    """“How much am I actually putting in?”"""
    u, words = p.u, set(p.u.words)
    if not (words & PUTTING and u.said("how much")) or "if" in words or p._practising():
        return None
    if words & _words("should need must would more less") or u.any("test", "order", "cost"):
        return None
    if u.percents or u.amounts or p._names_a_holding() or not p.toolbox.state["active_goal"]:
        return None
    plan = p.toolbox.goal_plan()
    card = p.toolbox.call("get_goal")
    return Reply(
        "goal_status",
        [
            block("observed_fact", f"Your plan puts in {inr(plan.monthly)} a month."),
            *goal_blocks(card, p.depth),
        ],
        routing="local_calculation",
        focus=Focus(kind="goal", route="overview", element="overview.goal"),
        scenario=p.scenario if isinstance(p.scenario, GoalInputs) else None,
        suggestions=[chip("What should I change?", "What should I change to get there?")],
    )


def scheduled(p: "Planner") -> Reply | None:
    """“Do I have a SIP?” from the payments listed in a statement."""
    words = set(p.u.words)
    pot = p.focus and p.focus.concept == "emergency fund" and words & {"one", "that", "mine"}
    if pot and words & {"do", "have", "got"} and len(p.u.words) <= 6:
        cash = p.toolbox.call("get_portfolio_summary").cash
        told = f"You have {inr(cash)} in cash recorded. " if cash else "No cash is recorded. "
        told += "Kosh can’t tell whether that is set aside for emergencies."
        return Reply(
            "scheduled",
            [block("observed_fact", told)],
            routing="local_lookup",
            focus=p.focus,
            scenario=p.scenario,
        )
    spoken = "sip" in words or "sips" in words
    pointed = p.focus and p.focus.concept == "sip" and words & {"one", "it", "that", "mine"}
    asks = words & _words("have got do when run runs next due any")
    if not (spoken or pointed) or not asks or p.u.percents or p.u.amounts or "if" in words:
        return None
    if words & GROUPS["explain"] or not words & _words("i my have got run runs due next one it"):
        return None
    planned = [row for row in p.toolbox.state["schedules"] if row["kind"] == "sip"]
    if planned:
        parts = [
            f"{inr(money(decimal(row['amount'])))} into {short_name(row['instrument'])}"
            for row in planned
            if row["amount"]
        ]
        told = f"Your records list {'an SIP' if len(planned) == 1 else f'{len(planned)} SIPs'}: "
        told += f"{listed(parts)}. "
        date = planned[0].get("date")
        told += f"The date on it is {long_date(date)}. " if date and len(planned) == 1 else ""
        told += "Kosh only shows it. Your bank or fund runs it."
    else:
        told = "No SIP is in your records. That doesn’t mean you have none elsewhere."
    return Reply(
        "scheduled",
        [block("observed_fact" if planned else "unknown", told)],
        routing="local_lookup",
        focus=Focus(kind="concept", concept="sip"),
        scenario=p.scenario,
        suggestions=[chip("How is my goal going?")],
    )


def rules(p: "Planner") -> Reply | None:
    """“Which rule should I pick?” and “what’s the difference between them?” in the Studio."""
    words, talking = set(p.u.words), p.focus is not None and p.focus.concept == "rules"
    choosing = words & _words("pick choose use difference between options available")
    named = words & {"rule", "rules"}
    if not choosing or not (named or (talking and p.u.any("that"))) or p.u.any("result"):
        return None
    if p.workspace.route != "lab" and not talking and "rules" not in words:
        return None
    if p.u.percents or p.u.amounts or words & {"my", "last", "won", "beat"}:
        return None
    ready = [(READY[key], StrategyDefinition.from_dict(builtins()[key])) for key in READY]
    blocks = [block("education", f"{name}: {rule.explain()}") for name, rule in ready]
    blocks.append(
        block(
            "education",
            "The quick one reacts sooner and trades more, so it pays more in costs. The slow one "
            "misses short turns. Testing both against simply holding shows how each would have "
            "done, and past prices don’t promise the next ones.",
        )
    )
    return Reply(
        "rules",
        blocks,
        focus=Focus(kind="route", route="lab", element="lab.compare", concept="rules"),
        scenario=p.scenario,
        suggestions=[chip("Try the slow rule"), chip("Try the quick rule")],
    )


def updating(p: "Planner") -> Reply | None:
    """“Can you update them?” Prices only change when the person records new ones."""
    words = set(p.u.words)
    after = p.last == "dated" and p.u.any("that")
    if not words & {"update", "refresh"} or not (after or words & {"price", "prices"}):
        return None
    if not p._only(_words("update refresh price prices them it these all how do what whats")):
        return None
    reply = p._point_at("sources.add")
    told = "I can’t fetch prices. Add newer ones, with their dates, under Add records."
    reply.blocks = [block("limitation", told)]
    return reply


def adding(p: "Planner") -> Reply | None:
    """“Where’s the button to add stuff?”"""
    words = set(p.u.words)
    if not words & {"where", "wheres", "how"} or not words & {"add", "enter", "import"}:
        return None
    if not words & _words("stuff things something button") or p.toolbox.empty:
        return None
    if p.u.percents or p.u.amounts or p.u.numbers or p.u.any("goal", "monthly", "test"):
        return None
    return p._point_at("sources.add")


def best_doing(p: "Planner") -> Reply | None:
    """“Which of my things did best?” isn’t a question about size."""
    words = set(p.u.words)
    judged = words & _words("best worst better worse most more least")
    if not judged or not words & _words("did do doing done performed performing grew grown gained"):
        return None
    if not words & {"which", "what", "whats"} or p.u.any("test", "goal", "fall"):
        return None
    if not words & _words("my holding holdings fund funds investment investments things one"):
        return None
    if p._practising() or p.workspace.route == "lab" or p._kind() == "strategy":
        return None
    paid = p.toolbox.paid()
    reply = Reply(
        "performance",
        performance_blocks(p.toolbox.call("get_performance"), paid),
        routing="local_calculation",
        focus=Focus(kind="route", route="overview", element="overview.value"),
        scenario=p.scenario,
        suggestions=[chip("What is missing from my portfolio?")],
    )
    return reply


def checking(p: "Planner") -> Reply | None:
    """“How do I know you’re right?” and “show your working”."""
    u = p.u
    working = u.said("your working", "your workings", "your maths", "your math")
    if not working and not u.said("youre right", "you right", "you sure", "trust you", "you wrong"):
        return None
    if u.any("order", "test"):
        return None
    if p.focus and (told := p.again("How did you work that out?")) and told.frame == "why":
        return told
    return Reply(
        "checking",
        [
            block(
                "education",
                "Every figure I give comes from a fixed calculation on your records, never a "
                "guess. Open “Figures behind this answer” to see the records and dates "
                "it used, and check them against your statement.",
            ),
            block("limitation", "If a record is wrong or old, the answer will be too."),
        ],
        focus=p.focus,
        scenario=p.scenario,
        suggestions=[chip("Where do these numbers come from?")],
    )


def prices_from(p: "Planner") -> Reply | None:
    """“Where did you get the prices?”"""
    words = set(p.u.words)
    if "where" not in words or not words & _words("price prices numbers figures data"):
        return None
    return p.again("Where do these numbers come from?") if words & {"get", "got"} else None


def beaten_by(p: "Planner") -> Reply | None:
    """“By how much?” right after how a test went."""
    if p._kind() != "strategy" or not p.u.said("by how much", "how much by"):
        return None
    return p.again("Did my test beat holding?") if len(p.u.words) <= 5 else None


# The conversation itself ------------------------------------------------------------


def told_off(p: "Planner") -> Reply | None:
    """An unhappy remark gets a way forward and no argument."""
    u, words = p.u, set(p.u.words)
    wrong = u.said(*MISREAD)
    if not wrong and not (words & SCOLDING and words & {"you", "youre", "your", "kosh"}):
        return None
    if len(u.words) > 9 or u.any("goal", "order", "test", "holding") or u.percents or u.amounts:
        return None
    return Reply(
        "told_off",
        [
            block(
                "education",
                "Sorry, I missed what you were after. Say it another way, or name the investment, "
                "amount or date you mean. I’m best with your records and what-ifs.",
            )
        ],
        focus=p.focus,
        scenario=p.scenario,
        suggestions=[chip("What can I do here?"), chip("Explain my portfolio")],
    )


def before_this(p: "Planner") -> Reply | None:
    """“What was I looking at before?”"""
    if not re.search(r"\b(?:what|which|where) (?:page )?(?:was|were) (?:i|we)\b", p.u.text):
        return None
    if set(p.u.words) & set(MONTHS) or p.u.percents or p.u.amounts:
        return None
    earlier = p.workspace.previous_route
    if earlier is None or earlier == p.workspace.route:
        return None
    title = PAGES[earlier].title
    return Reply(
        "before_this",
        [block("observed_fact", f"Before this page you were on {title}.")],
        focus=Focus(kind="route", route=earlier),
        scenario=p.scenario,
        suggestions=[chip(f"Take me to {title}")],
    )


def running(p: "Planner") -> Reply | None:
    """“Run it” in the Studio. The person presses the button themselves."""
    if p.workspace.route != "lab" or not p.u.words or p.u.percents or p.u.amounts:
        return None
    if not {"run", "start"} & set(p.u.words) or len(p.u.words) > 5:
        return None
    if not p._only(_words("run start it the test comparison rule go again this that")):
        return None
    reply = p._point_at("lab.compare")
    told = "Check the rule and the money, then press Run the comparison. I can’t press it for you."
    reply.blocks = [block("education", told)]
    return reply
