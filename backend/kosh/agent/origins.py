"""Where a price or a figure came from, and whether the goal is for what the person has in mind.

Both kinds of question point at something without naming it: “that price”, “the kids’ education”.
The answer has to say what it took them to mean, using only what is in the book. A price comes with
its date and the record it was read from. A purpose the book doesn't mention is never made up.
"""

import re
from functools import cache
from typing import TYPE_CHECKING

from kosh.agent.contracts import Focus, GoalInputs, PriceInputs
from kosh.agent.kinds import KIND_NAMES
from kosh.agent.language import GROUPS
from kosh.agent.meaning import Vector, closeness, meaning, word
from kosh.agent.reply import Reply, chip
from kosh.agent.wording import block, goal_basis, inr, yearly
from kosh.common import day, listed, long_date
from kosh.instruments import short_name
from kosh.price_moves import CASH

if TYPE_CHECKING:
    from kosh.agent.planner import Planner


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


FROM = re.compile(
    r"\b(?:come|comes|came|coming|taken|pulled) from\b|\b(?:source|origin|sourced)\b|"
    r"\bbehind (?:that|this|the)\b|"
    r"\bwho(?:s)? (?:says?|said|set|decided|recorded|told|gave)\b|"
    r"\bwhere (?:did|do|does|are|is) (?:you|kosh|we|it) (?:get|got|getting|find|take|taking)\b|"
    r"\bwhere(?:s| is| was) (?:that|this|it|the|the \w+) (?:price |number |figure |value )?from\b"
)
AGED = re.compile(
    r"\bhow (?:old|recent|fresh|current)\b|\bup to date\b|\bout of date\b|"
    r"\bwhen (?:was|were|is|did)\b.*\b(?:from|recorded|price|priced|taken|updated|that)\b"
)
PRICE = _words("price prices priced rate quote valuation valued worth")
FIGURE = _words("number figure amount total value that this it sum answer result")
SEVERAL = _words("numbers figures data records balances everything these those")
OTHER = _words("test rule journal entry news article document file chat model colour color")


def _held(p: "Planner") -> list[str]:
    return [row["instrument"] for row in p._investments()]


def _meant(p: "Planner") -> list[str]:
    """The holdings a price question points at: named, just discussed, or picked on the page."""
    if named := p._named(p.u.words, p.question):
        return named
    if p.focus and p.focus.kind == "price" and isinstance(p.scenario, PriceInputs):
        return [item for item in p.scenario.moves if item != CASH]
    if p.focus and p.focus.kind in {"holding", "ranking"} and p.focus.instruments:
        ranked = [item for item in p.focus.instruments if item != CASH]
        # “That price” after “which is largest?” is the one at the top.
        return ranked if "prices" in p.u.words or p.focus.kind == "holding" else ranked[:1]
    if p._kind() == "goal" and p.toolbox.state["active_goal"]:
        return [item for item in p.toolbox.goal_plan().assignments if item in _held(p)]
    return [p.workspace.instrument] if p.workspace.instrument in _held(p) else []


def _record_of(p: "Planner", instrument: str) -> str | None:
    """What the accepted record holding this price is called."""
    mark = p.toolbox._holding(instrument)["mark"]
    for source in p.toolbox.state["sources"]:
        if source["status"] != "approved" or source["source_hash"] not in mark["sources"]:
            continue
        for seen in source["observations"]:
            if seen["instrument"] == instrument and seen["price"]:
                return str(seen["provenance"]["source_id"])
    return None


def _ago(p: "Planner", when: str) -> str:
    days = (day(p.toolbox.as_of) - day(when)).days
    return "today" if days == 0 else "yesterday" if days == 1 else f"{days} days ago"


def _told(p: "Planner", chosen: list[str]) -> str:
    """Each price, then its record and date. Prices from the same record share a sentence."""
    groups: dict[tuple[str | None, str], list[str]] = {}
    told = []
    for item in chosen:
        mark = p.toolbox._holding(item)["mark"]
        if mark["value"] is None:
            told.append(f"No price is recorded for {short_name(item)}.")
            continue
        priced = f"{inr(mark['value'])} for {short_name(item)}"
        groups.setdefault((_record_of(p, item), mark["as_of"]), []).append(priced)
    for (record, when), prices in groups.items():
        read = f"the record “{record}”" if record else "a record you accepted"
        one = len(prices) == 1
        told.append(
            f"The price{'' if one else 's'} of {listed(prices)} {'comes' if one else 'come'} from "
            f"{read}, dated {long_date(when)}, {_ago(p, when)}."
        )
    return " ".join(told)


def _no_price(p: "Planner") -> str | None:
    """A kind of investment the question names and the book doesn't have."""
    said = p.u.words
    for name, kind in KIND_NAMES.items():
        if any(said[i : i + len(name)] == name for i in range(len(said))):
            return None if p._named(name, " ".join(name)) else kind
    return None


def _price_origin(p: "Planner") -> Reply:
    if (kind := _no_price(p)) and not p._named(p.u.words, p.question):
        return _unheld(p, kind)
    chosen = _meant(p)
    chosen = (chosen or _held(p))[:3]
    # “That price” with nothing to point at gets them all, and says which is which.
    guessed = not _meant(p) and len(chosen) > 1 and "prices" not in p.u.words
    if not chosen:
        return p._records_first("No price is recorded yet.")
    for item in chosen:
        p.toolbox.call("find_holding", instrument=item)
    told = [block("observed_fact", _told(p, chosen))]
    note = "Kosh doesn’t fetch live prices and hasn’t checked this one with anyone else."
    if len(chosen) > 1:
        note = "Kosh doesn’t fetch live prices and hasn’t checked these with anyone else."
    if p.toolbox.state["sample"]:
        note = "This is the sample book, so its prices are made up. Kosh has no live prices."
    told.append(block("limitation", note))
    return Reply(
        "origin",
        told,
        routing="local_lookup",
        focus=Focus(kind="holding", instruments=chosen) if len(chosen) == 1 else p.focus,
        scenario=p.scenario,
        guessed=guessed,
        certain=not guessed,
        suggestions=[chip("Show me the record", "Where do these numbers come from?")],
    )


def _unheld(p: "Planner", kind: str) -> Reply:
    text = f"Your book has no {kind}, so I have no price for it. Kosh doesn’t look up live prices."
    names = listed([short_name(item) for item in _held(p)][:3])
    return Reply(
        "origin",
        [
            block("limitation", text),
            *([block("observed_fact", f"It does have {names}.")] if names else []),
        ],
        routing="local_lookup",
        focus=p.focus,
        scenario=p.scenario,
        certain=True,
        suggestions=[chip("How old are these prices?")],
    )


def _figure_origin(p: "Planner") -> Reply | None:
    """“Where did that number come from?” is about the last answer, so show its calculation."""
    if p.focus is None:
        return None
    if p.focus.element == "overview.value" and p.last in {"summary", "coverage", "overall"}:
        chosen, reply = _held(p), p._summary(coverage=False)
        reply.blocks = [
            block(
                "computed_result",
                "I multiply the units of each investment by its last recorded price, then add "
                "your recorded cash.",
            )
        ]
    elif (found := p.again("How did you work that out?")) and found.frame == "why":
        reply, chosen = found, _meant(p)
    else:
        return None
    priced = [item for item in chosen if p.toolbox._holding(item)["mark"]["value"]][:3]
    if priced:
        reply.blocks.append(block("observed_fact", _told(p, priced)))
    reply.frame, reply.certain = "origin", True
    reply.suggestions = [chip("Show me the record", "Where do these numbers come from?")]
    return reply


def came_from(p: "Planner") -> Reply | None:
    """“Where did that price come from?”, “who says it’s worth that?”, “how old is it?”"""
    words = set(p.u.words)
    origin, aged = FROM.search(p.u.text), AGED.search(p.u.text)
    if not origin and not aged or p.toolbox.empty or words & OTHER or words & SEVERAL:
        return None
    if p._practising() or p.workspace.route == "lab" or p.u.any("order", "test"):
        return None
    if p._kind() in {"strategy", "practice", "journal", "concept", "example", "document"}:
        return None
    if words & PRICE:
        # “How old are these prices?” is about all of them, which another answer covers.
        return _price_origin(p) if origin or "prices" not in words else None
    if not words & FIGURE or p.focus is None:
        return None
    if aged:
        return _price_origin(p) if p._kind() in {"holding", "ranking", "price"} else None
    return _figure_origin(p)


ASSUMED = _words("assume assumes assuming assumed assumption assumptions based basis")
ASSUMING = ASSUMED | _words(
    "what whats which are is you your did does make made making this that it the there any behind "
    "here on in answer number figure using calculation result kosh"
)


def assumed(p: "Planner") -> Reply | None:
    """“What are you assuming?” after a calculation."""
    words = set(p.u.words)
    if not words & ASSUMED or not p._only(ASSUMING) or p.focus is None:
        return None
    if words & {"based", "basis"} and not words & {"what", "whats"}:
        return None
    told = p.again("How did you work that out?")
    if told is None or told.frame != "why":
        return None
    look = p.toolbox.aside()
    if p.last == "goal_after":
        # The sum was about the plan. The working of the price move alone would leave that out.
        growth = yearly(p.toolbox.goal_plan().annual_return)
        rest = (
            "That assumes the price change lasts, the same amount goes in every month and there is "
            f"{growth} after that. It uses the last recorded prices and isn’t a forecast."
        )
        told.blocks = []
    elif p.scenario and p.scenario.kind == "price":
        rest = "Only those prices change. It uses the last recorded prices and isn’t a forecast."
    elif p.focus.kind == "goal":
        inputs = p.scenario if isinstance(p.scenario, GoalInputs) else None
        card = (
            look.call("simulate_goal_path", **inputs.model_dump(exclude={"kind"}))
            if inputs
            else look.call("get_goal")
        )
        rest = goal_basis(card).text
    else:
        rest = "It uses the last recorded price of each investment, which may be old."
    told.frame, told.certain = "assumed", True
    told.blocks.insert(0, block("scenario_assumption", rest))
    return told


NOW = _words("price prices worth doing performing cost costs costing trading today now")
ABOUT = _words("what whats how hows much is are the of a an at right for tell me about can you")


def unheld(p: "Planner") -> Reply | None:
    """“What’s the price of silver?” when the book has none."""
    if not set(p.u.words) & NOW or "if" in p.u.words or p.u.any("rise", "fall", "order", "goal"):
        return None
    if p.u.percents or p.u.amounts or p.toolbox.empty or p._practising():
        return None
    kind = _no_price(p)
    kinds = frozenset(part for name in KIND_NAMES for part in name)
    return _unheld(p, kind) if kind and p._only(NOW, ABOUT, kinds) else None


# What the goal is for ---------------------------------------------------------------------

PURPOSES = {
    "education": "education school college university tuition",
    "a home": "house home flat apartment property",
    "retirement": "retirement retire pension",
    "a wedding": "wedding marriage",
    "travel": "holiday vacation travel trip",
    "a vehicle": "car vehicle bike",
    "emergencies": "emergency rainy medical",
}
FAMILY = _words(
    "kid kids child children childrens childs son sons daughter daughters baby family parents wife "
    "husband"
)
# How sure a single word must be. “Schooling” scores 0.75 and “plan” never passes 0.27.
SAME = 0.45
ENOUGH = _words(
    "covered cover covers sorted enough okay ok fine alright funded paid pay afford ready set "
    "handled secure secured track reach doing going looking short put aside behind ahead saved "
    "saving"
)
# What else such a question may say. “How is the weather for travel looking?” says more than this.
AROUND = _words(
    "money savings plan goal goals fund funds pot thing side enough of got right far still yet all "
    "fees costs cost bill bills deposit there any much someday later one day s"
)
ENQUIRING = _words("is are am will do does can could have has how hows whats would")


@cache
def _purposes() -> dict[str, Vector]:
    return {name: meaning(words.split(), lambda _: 1.0) for name, words in PURPOSES.items()}


def _purpose(words: tuple[str, ...]) -> str | None:
    """What a goal would be for, from the meaning of the words and not a list of phrases."""
    scored = [
        (closeness(word(said), middle), name)
        for said in words
        for name, middle in _purposes().items()
    ]
    best = max(scored, default=(0.0, ""))
    if best[0] >= SAME:
        return best[1]
    return "family" if set(words) & FAMILY else None


def purpose(p: "Planner") -> Reply | None:
    """“Is my kids’ education covered?” The book has one goal, which may not say what it is for."""
    u, words = p.u, set(p.u.words)
    if not words & ENOUGH or not u.words or not words & ENQUIRING or "if" in words:
        return None
    if u.percents or u.amounts or u.numbers or u.date or u.any("fall", "rise", "order", "test"):
        return None
    meant = _purpose(u.words)
    about = frozenset(said for said in u.words if _purpose((said,)))
    if u.unexplained(ENOUGH, ENQUIRING, AROUND, about):
        return None
    if meant is None or p._practising() or p.toolbox.empty or p._names_a_holding():
        return None
    goal = p.toolbox.state["active_goal"]
    if not goal:
        text = "No goal is saved yet, so I can’t tell. A goal needs an amount and a date."
        reply = p._point_at("overview.goal")
        reply.blocks.insert(0, block("limitation", text))
        return reply
    title = str(goal["title"])
    named = tuple(re.findall(r"[a-z]+", title.lower()))
    intended = _purpose(named)
    reply = p._goal_status()
    if intended == meant or set(named) & words - GROUPS["goal"] - {"my", "for", "the"}:
        reply.blocks.insert(0, block("observed_fact", f"This is your goal “{title}”."))
        return reply
    if intended:
        text = f"Your one goal is “{title}”, and I see none for that. Here is how it is going."
    else:
        text = (
            f"Your one goal is called “{title}”, and it doesn’t say what it is for. If that is "
            "the one you mean, here is how it is going."
        )
    reply.blocks.insert(0, block("limitation", text))
    reply.guessed = True
    return reply
