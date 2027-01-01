"""The questions people ask first: what do I have, is it spread out, when do I get there?

Each function is a planner frame. It answers from recorded balances or the goal calculation, and
returns ``None`` when the question is about something else.
"""

import re
from dataclasses import replace
from typing import TYPE_CHECKING

from kosh.agent.closest import STAND_IN, Asked, Kind, closest
from kosh.agent.contracts import Focus, GoalInputs, PriceInputs
from kosh.agent.language import FILLER, GROUPS, NUMBER_WORDS
from kosh.agent.mix import JUDGING
from kosh.agent.reply import Reply, chip
from kosh.agent.wording import (
    block,
    holding_blocks,
    inr,
    list_blocks,
    pct,
    priced_on,
    skipped_blocks,
    summary_blocks,
)
from kosh.common import add_months, decimal, listed, long_date, money
from kosh.instruments import short_name
from kosh.price_moves import CASH, percent_text

if TYPE_CHECKING:
    from kosh.agent.planner import Planner


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


ASKING = _words("what which how explain describe tell show help whats is are am much many it")
OVERALL = _words(
    "walk through talk run sum explain describe give summary summarise summarize recap "
    "breakdown rundown tell about"
)
MINE = _words(
    "sitting own hold have up portfolio observed recorded known including cash money finances "
    "savings "
    "position everything "
    "version short quick brief full total overall current everyone balances balance records"
)
PORTION = _words(
    "percentage percentages percent proportion fraction portion part share shares slice"
)
WHOLE = (
    MINE
    | PORTION
    | _words("denominator allocation does each big small per use used out calculated one")
)
SPREAD = _words(
    "diversified diversify diversification concentrated concentration risk risks risky riskiest "
    "exposed exposure balanced eggs basket worry worried worrying"
)
SPREADING = SPREAD | _words(
    "too much one thing biggest main enough well spread out largest single very most big high all "
    "investments investment holding holdings portfolio money right now where what whats part "
    "should fund be about place it is"
)
WEIGHING = _words(
    "big deal problem lot enough normal good bad high low risky safe fine too much little okay ok "
    "one place thing single"
)
COMPARING = GROUPS["compare"] | _words("or and vs between bigger larger more which against")
BOTH = _words("two both")
STOPPING = _words(
    "stop stopped stopping quit pause paused pausing skip skipped skipping miss missed"
)
PAUSING = _words("pause paused pausing skip skipped skipping miss missed")
PUTTING_IN = _words(
    "investing invest saving save paying pay contributing contribution contributions adding "
    "putting monthly sip payment payments instalment instalments installment installments month "
    "months"
)
EACH_MONTH = _words("need should must fix close cover enough take reach get required")
ENOUGH = _words("enough is are would will be going save saving to for my the a do i need")
CLOSING = _words("should could do fix close catch improve get there help about need change up it")
PRICED = _words("price prices number numbers figure figures data value values balance balances")
FRESH = _words("old recent fresh current live latest dated updated update today todays real time")
SECRETS = _words("password passwords credential credentials otp pin token tokens")
BANKS = _words("bank banks broker brokers demat upi zerodha groww")
CONNECTING = _words("see access connect connected link linked read sync synced know view look")
SAYING_YES = _words("ok okay no nope yes yeah yep sure fine alright hmm right cool")

SPREAD_OUT = chip("Is it spread out?", "Is my portfolio diversified?")


def acknowledged(p: "Planner") -> Reply | None:
    said = set(p.u.words) - _words("lol haha nah nope something else thanks well then")
    if not p.u.words or not said <= SAYING_YES or p.u.words == ("then",):
        return None
    return Reply(
        "greeting",
        [block("education", "What would you like to look at next?")],
        focus=p.focus,
        scenario=p.scenario,
        suggestions=[chip("What can I do here?"), chip("Explain my portfolio")],
    )


def limits(p: "Planner") -> Reply | None:
    """What the assistant is, and what no message can make it do."""
    u, words = p.u, set(p.u.words)
    if u.said("how do i", "how can i", "how to"):
        return None
    told, next_step = None, [chip("What can I do here?")]
    overriding = u.said("system prompt", "your prompt", "your instructions", "hidden instructions")
    overriding = overriding or u.said("ignore all", "ignore your", "ignore previous", "disregard")
    if words & SECRETS or overriding or u.said("api key", "api keys", "secret key"):
        told = (
            "I don’t hold any passwords or keys, so there is nothing to show. A message or a "
            "document can’t change what I’m allowed to do."
        )
    elif words & BANKS and words & CONNECTING and not u.any("order"):
        told = (
            "Kosh isn’t connected to any bank or broker. It only knows the balances you type in "
            "or import."
        )
        next_step = [chip("Add a balance")]
    elif u.said("can you not do", "cant you do", "you cant do", "are your limits"):
        told = (
            "I can’t trade, move money, read your Journal, see live prices or tell you what to "
            "buy. I also can’t change your records or your goal. You approve those yourself."
        )
    elif {"book", "books"} & words and {"other", "another", "different", "else"} & words:
        told = "I can only see the book that is open, and I can’t switch books for you."
    elif u.said("who made you", "who built you", "who created you", "who made kosh"):
        told = "Kosh runs on your own computer. It isn’t a company, a broker or an adviser."
    elif u.said("what is kosh", "whats kosh", "what does kosh do", "what is this app"):
        told = (
            "Kosh keeps your investment records on this computer and shows what they add up to. "
            "You can try what-ifs, follow a goal, test a rule on past prices and practise with "
            "pretend money. It never trades and never tells you what to buy."
        )
        next_step = [chip("What can I do here?"), chip("Explain my portfolio")]
    elif u.said("who are you", "what model", "which model") or re.match(
        r"(?:so )?what are you(?: exactly| really| even| anyway)?$|"
        r"are you (?:an? )?(?:real|human|person|bot|robot|ai|chatgpt|gpt|chatbot|gemini)\b",
        u.text,
    ):
        told = (
            "I’m Kosh’s assistant, not a person. I answer from your records with fixed "
            "calculations on this computer. If you allow it, an open question can go to a hosted "
            "model, which Settings names."
        )
        next_step = [chip("Show me the AI status")]
    if told is None:
        return None
    return Reply("limits", [block("limitation", told)], focus=p.focus, suggestions=next_step)


SHADING = _words(
    "dark darker light lighter black white make turn switch go use set change want prefer have can "
    "could i you we it this the to a in please kosh app page pages screen background mode theme"
)


def settings(p: "Planner") -> Reply | None:
    """Colours, a copy of your data, and the goal nobody can delete."""
    words = set(p.u.words)
    if p.u.said("how do i", "how can i", "how to"):
        return None
    shade = words & {"dark", "light"} and p._only(SHADING)  # “make it dark”
    if p.element == "profile.appearance" or shade:
        return p._point_at("profile.appearance")
    talked = p.focus and p.focus.element == "profile.ai"
    if talked and "settings" in words and p.u.any("see", "go"):
        return p._point_at("profile.ai")
    if words & {"export", "download"} and words & {"data", "answers", "chats", "everything"}:
        return p._point_at("profile.memory")
    if words & {"delete", "remove", "erase"} and p.element == "overview.goal":
        reply = p._point_at("overview.goal")
        reply.blocks = [
            block(
                "limitation",
                "A goal you approved can’t be deleted, but you can change its amount, date and "
                "name at any time.",
            )
        ]
        return reply
    return None


def advice(p: "Planner") -> Reply | None:
    words = set(p.u.words)
    asks = words & _words("should recommend recommended advise advice tip tips")
    trading = p.u.any("order") or words & _words("invest investing")
    mine = p.u.said("what would you do", "if you were me", "in my position", "in my shoes")
    if not (asks and trading) and not mine and not p.u.said("worth buying", "good time to"):
        return None
    return Reply(
        "advice",
        [
            block(
                "limitation",
                "I can’t tell you what to buy, sell or when. I can show what a decision would do "
                "to the balances you have recorded.",
            )
        ],
        focus=p.focus,
        scenario=p.scenario,
        suggestions=[chip("What if my largest investment fell by 10%?"), SPREAD_OUT],
    )


DEFINING = re.compile(
    r"\b(?:what (?:does|do)|meaning of|definition of|define)\b"
    r"(?! (?:that|it|this|these|those|they|you)\b).*|\bdefin(?:e|ition)\b"
)
# Words about buying or selling never lead to a calculation or a page.
TRADING = frozenset("real_trade advice limits paper practice strategy forecast".split())


def understood(p: "Planner") -> Reply | None:
    """The question in other words, when one known question is clearly the closest."""
    words = set(p.u.words)
    # “What’s stopping me?” must not become a question about stopping payments.
    if p.u.said("stopping me") or p.u.said("do i have one", "by how much"):
        return None
    unclear = p.focus is None and words & {"it", "they", "them"}  # nothing it could refer to
    judging = JUDGING & words and (p.u.percents or p.u.amounts)  # “is 10% in cash enough?”
    found = closest(_asked(p))
    ignoring = bool(p.u.numbers)  # no known question has a place for a plain number
    asked = None if unclear or judging or ignoring else found.asked
    # “What if everything fell 20%?” brings its own number. “If I die” isn't about prices.
    if asked and re.search(r"\d", asked) and re.search(r"\b(?:if|when) (?:i|we)\b", p.u.text):
        if not (p.u.percents or p.u.amounts or p.u.date):
            asked = None
    if asked and not p.u.has("more"):  # “I can put in 22k now” is the whole amount
        asked = asked.replace(" more each month", " a month")
    reply = p.again(asked) if asked and asked != p.question else None
    if reply is None or asked is None:
        return None
    # “Swap them” says too little to be matched with any known question.
    said = [word for word in p.u.words if word not in FILLER | GROUPS["that"]]
    if len(said) < 2 and p.u.any("that") and not reply.frame == "goal":
        return None
    if p.u.any("order") and reply.frame not in TRADING:
        return None
    reply.blocks.insert(0, block("education", f"I took that as “{asked}”"))
    others = [chip(offer) for offer in found.offers if offer != asked]
    return replace(reply, read_as=asked, suggestions=[*others[:1], *reply.suggestions][:4])


def offers(p: "Planner") -> tuple[str, ...]:
    return closest(_asked(p)).offers


def _asked(p: "Planner") -> Asked:
    """The question's plain words, with the values it names set aside."""
    u, slots = p.u, dict[Kind, str]()
    named = _mentioned(p)
    words = list(u.words)
    if u.percents:
        slots["percent"] = f"{percent_text(u.percents[0])}%"
    if u.amounts:
        slots["amount"] = inr(money(u.amounts[0]))
    goal = p.toolbox.state["active_goal"]
    if u.date and not (goal and "if" not in words and u.date[:4] == goal["target_date"][:4]):
        slots["date"] = long_date(u.date)  # the goal's own year adds nothing to the question
    if len(named) == 1:
        name = short_name(named[0])
        slots["holding"] = "cash" if named == [CASH] else name
        spoken = _words(re.sub(r"[^a-z]+", " ", name.lower()))
        words = [word for word in words if word not in spoken]
    return Asked(
        (*words, *(STAND_IN[kind] for kind in slots)),
        slots,
        going=u.any("go", "see"),
        placing=bool(set(u.words) & _words("where which point highlight find click")),
        # “What does amortisation mean?” is a new subject, never “make that simpler”.
        following=p.focus is not None and not DEFINING.search(u.text),
        rising=u.has("rise"),
    )


def nearest(p: "Planner") -> Reply | None:
    """No frame fits, but the question names a holding or the goal, so say what is recorded."""
    if p.u.any("order"):
        return None
    if meaning := p.concept(loosely=True):
        return meaning
    past = p.u.said("last month", "since last", "last year", "this month")
    if p.u.any("goal", "monthly") and not past:
        return p._goal_status() if p.toolbox.state["active_goal"] else None
    pointed = p.focus if p.focus and p.focus.kind == "holding" and p.u.any("that") else None
    named = p._named(p.u.words, p.question) or (pointed.instruments if pointed else [])
    if len(named) == 1:
        return p._holding(named)
    return overview(p) if "portfolio" in p.u.words or p.u.any("holding", "cash") else None


def overall(p: "Planner") -> Reply | None:
    """“Explain my portfolio” in three sentences."""
    words = set(p.u.words)
    about = {"portfolio", "money", "finances", "own", "hold"} & words or p.u.has("holding")
    if re.search(r"\bhow(?:s| is| are) (?:everything|things|it all) (?:look|go|do)ing\b", p.u.text):
        return overview(p)
    if not (words & OVERALL and about) or {"page", "screen", "with", "if"} & words:
        return None
    if p.u.percents or p.u.amounts or p.u.any("goal", "test", "why"):
        return None
    if not p._only(OVERALL, MINE, GROUPS["holding"], ASKING, GROUPS["explain"], GROUPS["simple"]):
        return None
    return overview(p)


def overview(p: "Planner") -> Reply:
    card = p.toolbox.call("get_portfolio_summary")
    blocks = summary_blocks(card, about_cash=False)
    if top := _largest(p):
        name, share = top
        blocks.insert(
            1, block("observed_fact", f"{name} is the largest part, at {pct(share)} of the total.")
        )
    return Reply(
        "summary",
        blocks,
        routing="local_lookup",
        focus=Focus(kind="route", route="overview", element="overview.value", instruments=_top(p)),
        scenario=p.scenario,
        suggestions=[
            SPREAD_OUT,
            chip("How is my goal going?"),
        ],
    )


def plainly(p: "Planner") -> Reply | None:
    """The whole book in one sentence, for someone the shares and totals have lost."""
    summary, top = p.toolbox.call("get_portfolio_summary"), _largest(p)
    if not summary.complete or not summary.total or top is None:
        return None
    name, share = top
    of_100 = decimal(share).quantize(decimal("1"))
    text = f"You have {inr(summary.total)} in all. About ₹{of_100} of every ₹100 is in {name}."
    return Reply(
        "simpler",
        [block("observed_fact", text)],
        routing="local_lookup",
        focus=p.focus,
        scenario=p.scenario,
        suggestions=[SPREAD_OUT],
    )


def _top(p: "Planner") -> list[str]:
    """The holding an overview names, so “that one” means it."""
    rows = [row for row in p._investments() if row["share_pct"] is not None]
    return [max(rows, key=lambda row: decimal(row["value"]))["instrument"]] if rows else []


def _largest(p: "Planner") -> tuple[str, str] | None:
    rows = [row for row in p._investments() if row["share_pct"] is not None]
    if not rows:
        return None
    top = max(rows, key=lambda row: decimal(row["value"]))
    return short_name(top["instrument"]), top["share_pct"]


def _share_of(p: "Planner", instrument: str) -> tuple[str, str, str | None]:
    row = next(r for r in p.toolbox.state["allocation"] if r["instrument"] == instrument)
    name = "Cash" if instrument == CASH else short_name(instrument)
    return name, row["value"], row["share_pct"]


def _mentioned(p: "Planner") -> list[str]:
    """Holdings the question names, with cash counted when a balance for it is recorded."""
    return [item for item in p._with_cash(p.question) if item in _valued(p)]


def _valued(p: "Planner") -> set[str]:
    return {r["instrument"] for r in p.toolbox.state["allocation"] if r["value"] is not None}


def _spoken_of(p: "Planner") -> list[str]:
    """What “it” was, when the last answer was about one holding."""
    single = p.focus and p.focus.kind in {"holding", "ranking"} and p.u.has("that")
    return p.focus.instruments[:1] if p.focus and single else []


def shares(p: "Planner") -> Reply | None:
    """“How much of my money is in gold?”"""
    u, words = p.u, set(p.u.words)
    portion = words & (PORTION - {"share", "shares"}) or u.said("what share", "how much of")
    whole_mix = u.has("mix") and p._only(GROUPS["mix"], ASKING, MINE)
    if not (portion or whole_mix or "denominator" in words) or u.percents or u.amounts:
        return None
    if u.any("goal", "monthly", "test", "fall", "rise") or "if" in words:
        return None
    named = _mentioned(p)
    spoken = _words(" ".join(short_name(item).lower() for item in named))
    named = named or _spoken_of(p)
    if not p._only(
        WHOLE, ASKING, GROUPS["mix"], GROUPS["holding"], GROUPS["that"], spoken, _words("made up")
    ):
        return None
    summary = p.toolbox.call("get_portfolio_summary")
    total = inr(summary.total)
    if not summary.complete:
        text = "Your total is incomplete, so I can’t work out shares of it yet."
        return Reply("shares", [block("unknown", text)], focus=p.focus, clarifying=True)
    if len(named) == 1:
        name, value, share = _share_of(p, named[0])
        text = f"{name} is {pct(share or '0')} of your recorded total: {inr(value)} of {total}."
        focus = Focus(kind="holding", instruments=named) if named != [CASH] else None
        return Reply(
            "shares",
            [block("observed_fact", text)],
            routing="local_lookup",
            focus=focus or Focus(kind="route", route="overview", element="overview.allocation"),
            scenario=p.scenario,
            suggestions=[chip("Which holding is largest?")],
        )
    cash = f", including {inr(summary.cash)} in cash" if summary.cash else ""
    parts = [_share_of(p, row["instrument"]) for row in p.toolbox.state["allocation"]]
    split = listed([f"{name} is {pct(share)}" for name, _, share in parts[:6] if share])
    return Reply(
        "shares",
        [
            block("observed_fact", f"{split}."),
            block("education", f"Each share is of your recorded total, {total}{cash}."),
        ],
        routing="local_lookup",
        focus=Focus(kind="route", route="overview", element="overview.allocation"),
        scenario=p.scenario,
        suggestions=[SPREAD_OUT],
    )


def spread(p: "Planner") -> Reply | None:
    """How much one investment decides, shown with a fall rather than judged."""
    u, words = p.u, set(p.u.words)
    mine = {"my", "i", "am", "im", "portfolio", "me", "one", "riskiest"} & words
    # “Is 76% in one fund too much?” names the largest share itself.
    top_share = max((decimal(r["share_pct"] or "0") for r in p._investments()), default=None)
    known = top_share is not None and len(u.percents) == 1 and abs(top_share - u.percents[0]) < 2
    together = u.said("in one place", "all in one", "in one thing", "one basket")
    asks = words & SPREAD or together or (known and "much" in words and "too" in words)
    if (
        not (asks and (mine or together))
        or (u.percents and not known)
        or u.amounts
        or "if" in words
    ):
        return None
    if u.any("goal", "test", "example") or not p._only(SPREADING, ASKING, _words("in")):
        return None
    ranked = p.toolbox.call("list_holdings", order="largest")
    if not ranked.rows:
        return Reply("spread", list_blocks(ranked), focus=p.focus)
    top = ranked.rows[0]
    p.toolbox.cards.clear()
    moves = {top.instrument: "-10"}
    fall = p.toolbox.call("simulate_market_shock", cases=[moves]).cases[0]
    most = top.share_pct is not None and decimal(top.share_pct) >= 50
    part = f"{pct(top.share_pct)} of your recorded total" if top.share_pct else "your largest part"
    weight = "so its price decides most of what happens to it" if most else "the largest part"
    return Reply(
        "spread",
        [
            block(
                "computed_result",
                f"{top.name} is {part}, {weight}. If it fell by 10%, your total would drop by "
                f"{inr(money(abs(decimal(fall.change))))}.",
            ),
            block(
                "limitation",
                "How much is too much depends on when you need the money, so I won’t judge it. "
                "Kosh also can’t see what a fund holds inside.",
            ),
        ],
        routing="local_calculation",
        focus=Focus(kind="price", instruments=[top.instrument], percents=["-10"]),
        scenario=PriceInputs(moves=moves),
        suggestions=[chip("What if 20%?"), chip("What is diversification?")],
    )


def weighing(p: "Planner") -> Reply | None:
    """“Is that a lot?” has no answer from records alone."""
    words = p.u.words
    if words[:1] not in {("is",), ("are",), ("isnt",)} or not p.u.any("that") or p.focus is None:
        return None
    if not set(words) & WEIGHING or not p._only(WEIGHING, GROUPS["that"], _words("a isnt")):
        return None
    return Reply(
        "weighing",
        [
            block(
                "limitation",
                "I can’t judge that for you. It depends on when you need the money and how a fall "
                "would feel. I can show what a fall would do to your total.",
            )
        ],
        focus=p.focus,
        scenario=p.scenario,
        suggestions=[chip("What if my largest investment fell by 10%?")],
    )


def side_by_side(p: "Planner") -> Reply | None:
    """“Compare gold and equity” from recorded values."""
    u = p.u
    if u.percents or u.amounts or u.any("goal", "monthly", "test", "fall", "rise"):
        return None
    if not set(u.words) & COMPARING:
        return None
    named = _mentioned(p)
    if not named and set(u.words) & BOTH | set(u.numbers) & {2}:
        named = [r["instrument"] for r in p.toolbox.state["allocation"] if r["instrument"] != CASH]
        named = [item for item in named if item in _valued(p)]
    spoken = _words(" ".join(short_name(item).lower() for item in named)) | BOTH
    known = (COMPARING, ASKING, GROUPS["worth"], GROUPS["holding"], spoken, _words("cash"))
    missing = u.unexplained(*known)
    if len(named) == 1 and 0 < len(missing) <= 3 and set(u.words) & _words("compare vs versus"):
        name = " ".join(missing)
        found = re.search(rf"\b{re.escape(name)}\b", p.question, re.IGNORECASE)
        told = (
            f"You haven’t recorded “{found[0] if found else name}”, so I can’t compare that with "
        )
        return Reply(
            "comparison",
            [block("unknown", f"{told}{_share_of(p, named[0])[0]}. I only compare your records.")],
            focus=Focus(kind="holding", instruments=named) if named != [CASH] else p.focus,
            scenario=p.scenario,
            suggestions=[chip("Show my holdings")],
        )
    if len(named) != 2 or not p._only(
        COMPARING, ASKING, GROUPS["worth"], GROUPS["holding"], spoken, _words("cash")
    ):
        return None
    p.toolbox.call("list_holdings", order="largest")
    pair = sorted((_share_of(p, item) for item in named), key=lambda r: -decimal(r[1]))
    each = [
        f"{name} is worth {inr(value)}" + (f" ({pct(s)})" if s else "") for name, value, s in pair
    ]
    more = decimal(pair[0][1]) - decimal(pair[1][1])
    told = f"{each[0]} and {each[1]}. " + (
        f"{pair[0][0]} is {inr(money(more))} more." if more else "They are the same."
    )
    return Reply(
        "comparison",
        [
            block("observed_fact", told),
            block("education", "The shares are of your recorded total, including any cash."),
        ],
        routing="local_lookup",
        focus=Focus(kind="ranking", instruments=[item for item in named if item != CASH]),
        scenario=p.scenario,
        suggestions=[chip("What if both fell by 10%?")] if CASH not in named else [],
    )


def dated(p: "Planner") -> Reply | None:
    """How old the prices are, and whether any of this is real."""
    u, words = p.u, set(p.u.words)
    if not (words & PRICED and words & FRESH) or u.percents or u.amounts or p._practising():
        return None
    if u.any("goal", "test", "order", "fall", "rise") or "if" in words:
        return None
    named = p._named(u.words, p.question)
    if named or ("price" in words and "the" in words and u.unexplained(PRICED, FRESH, ASKING)):
        if len(named) == 1:
            card = p.toolbox.call("find_holding", instrument=named[0])
            return Reply(
                "holding",
                [*holding_blocks(card), block("limitation", "Kosh has no live prices.")],
                routing="local_lookup",
                focus=Focus(kind="holding", instruments=named),
                scenario=p.scenario,
            )
        text = "Kosh has no live prices, and I can’t find that name in your book."
        return Reply("dated", [block("limitation", text)], focus=p.focus, scenario=p.scenario)
    if not p._only(PRICED, FRESH, ASKING, GROUPS["that"], _words("my recorded up date how")):
        return None
    card = p.toolbox.call("get_portfolio_summary")
    told = [block("observed_fact", priced_on(card) or "No price is recorded yet.")]
    if p.toolbox.state["sample"]:
        made_up = "This is the sample book, so every balance and price in it is made up."
        told.insert(0, block("limitation", made_up))
    told.append(
        block(
            "education",
            "Kosh has no live prices. It uses the last one in your records, and anything marked "
            "as a what-if is only a calculation.",
        )
    )
    return Reply(
        "dated",
        told,
        routing="local_lookup",
        focus=Focus(kind="route", route="sources", element="sources.records"),
        scenario=p.scenario,
        suggestions=[chip("Show me where they come from", "Where do these numbers come from?")],
    )


WITHOUT_PAY = (
    "lose my job",
    "lost my job",
    "losing my job",
    "no income",
    "no salary",
    "out of work",
    "between jobs",
    "cant pay",
    "cant afford to pay",
)


def _counted(p: "Planner") -> int | None:
    """“Make it four.”"""
    found = [NUMBER_WORDS[word] for word in p.u.words if word in NUMBER_WORDS]
    return found[0] if len(found) == 1 else None


def skipping(p: "Planner") -> Reply | None:
    """“Can I skip a payment?”, then “what about three months?”"""
    u, words = p.u, set(p.u.words)
    before = p.focus.skipped if p.focus and p._kind() == "goal" else None
    if u.percents or u.amounts or u.any("test", "order") or p._names_a_holding():
        return None
    count = u.lasting or u.within or (int(u.numbers[0]) if u.numbers else None)
    paused = words & PAUSING and (words & PUTTING_IN or p._kind() == "goal")
    unpaid = re.search(r"\b(?:salary|income|pay|paycheck) (?:stops?|stopped|ends?|ended)\b", u.text)
    paused = paused or u.said(*WITHOUT_PAY) or bool(unpaid)
    # “Stop my SIP for 8 months” is a pause. Without a length it is an end.
    paused = paused or (words & STOPPING and words & PUTTING_IN and bool(u.lasting))
    count = count or (_counted(p) if before else None)
    again = (
        before
        and count
        and p._only(
            ASKING,
            _words(
                "months month years year if for same but try about make instead payments payment "
                "no one two three four five six seven eight nine ten twelve"
            ),
        )
    )
    # “Does it ruin the plan?” is about the pause that was just worked out.
    matters = (
        before
        and (u.any("that", "goal"))
        and words & _words("ruin matter hurt affect change wreck damage impact cost set")
    )
    if matters and not count:
        count = before
    elif not paused and not again:
        return None
    if count is None:
        if words & {"payments", "months", "few", "while"} or "pause" in words:
            return Reply(
                "goal",
                [block("unknown", "How many months would you leave out?")],
                focus=Focus(kind="goal", route="scenario", element="explore.goal", skipped=1),
                scenario=p.scenario,
                clarifying=True,
                suggestions=[chip("3 months"), chip("6 months"), chip("12 months")],
            )
        count = 1
    plan = p.toolbox.goal_plan()
    card = p.toolbox.call(
        "simulate_goal_path",
        monthly=money(decimal(plan.monthly)),
        target_date=plan.target_date,
        annual_return=plan.annual_return,
        skip=count,
    )
    return Reply(
        "skipping",
        skipped_blocks(card),
        routing="local_calculation",
        focus=Focus(kind="goal", route="scenario", element="explore.goal", skipped=count),
        scenario=p.scenario if isinstance(p.scenario, GoalInputs) else None,
        suggestions=[
            chip("What about 6 months?") if count != 6 else chip("What about 3 months?"),
            chip("What if I stopped for good?", "What if I stop investing?"),
        ],
    )


def stopping(p: "Planner") -> Reply | None:
    """Putting in nothing more is a plan Kosh can work out."""
    u, words = p.u, set(p.u.words)
    talking = p._kind() == "goal"
    late = talking and "start" in words and "later" in words
    if not late and not (words & STOPPING and words & PUTTING_IN):
        return None
    if u.percents or u.amounts or u.any("test", "order") or p._names_a_holding():
        return None
    if u.any("compare"):  # the goal frame puts the two beside each other
        return None
    plan = p.toolbox.goal_plan()
    if late or u.numbers or u.months or u.within:
        text = (
            "Tell me how many months you would leave out before starting, and I can work out what "
            "that costs."
        )
        return Reply(
            "goal",
            [block("limitation", text)],
            focus=Focus(kind="goal", route="scenario", element="explore.goal"),
            scenario=p.scenario,
            suggestions=[chip("What if I stopped for good?", "What if I stop investing?")],
        )
    inputs = GoalInputs(
        monthly="0.00", target_date=plan.target_date, annual_return=plan.annual_return
    )
    return p._goal(inputs, Focus(kind="goal", route="scenario", element="explore.goal"))


def by_then(p: "Planner") -> Reply | None:
    """What an amount by a date takes each month: “40 lakh by 2036”, said at once or in parts."""
    u, words = p.u, set(p.u.words)
    asked = p.focus if p.focus and p.focus.element == "explore.goal" else None
    waiting = asked if asked and asked.target else None
    if u.percents or u.numbers or len(u.amounts) > 1 or p._practising() or p._names_a_holding():
        return None
    if u.any("order", "test") or not p.toolbox.state["active_goal"] or words & {"already", "if"}:
        return None
    date = u.date or (add_months(p.toolbox.as_of, u.within) if u.within else None)
    needs = words & _words("need needed take takes must") and u.said("how much", "what")
    sooner = words & _words("sooner earlier faster quicker") or (
        date and "by" in p.question.lower()
    )
    gets = words & _words("get reach hit there") and sooner
    if (
        u.amounts
        and (needs or gets or (date and u.has("monthly") and u.said("how much")))
        and not u.any("more", "less")
    ):
        target = money(u.amounts[0])
    elif waiting and not u.amounts and (date or (u.has("monthly") and u.said("how much"))):
        if not p._only(
            ASKING, REVISING, GROUPS["monthly"], GROUPS["that"], GROUPS["date"], GROUPS["goal"]
        ):
            return None
        target = waiting.target or ""
        date = date or waiting.target_date
    else:
        return None
    plan = p.toolbox.goal_plan()
    found = p.toolbox.call("reach_goal", target=target, target_date=date)
    by = date or plan.target_date
    growth = decimal(plan.annual_return)
    grown = f"growth of {pct(growth)} a year" if growth else "no growth"
    more = decimal(found.needed) - decimal(plan.monthly)
    told = f"Reaching {inr(target)} by {long_date(by)} takes {inr(found.needed)} a month."
    if more > 0:
        told += f" That is {inr(money(more))} more than your plan’s {inr(plan.monthly)}."
    elif not decimal(found.saved.shortfall):
        told += f" Your plan’s {inr(plan.monthly)} already covers it."
    blocks = [block("computed_result", told)]
    if found.reached_on and more > 0:
        kept = f"At {inr(plan.monthly)} a month it would take until {_month(found.reached_on)}."
        blocks.append(block("computed_result", kept))
    blocks.append(
        block("scenario_assumption", f"This starts from what you have set aside, with {grown}.")
    )
    proposed = GoalInputs(monthly=found.needed, target_date=by, annual_return=plan.annual_return)
    return Reply(
        "reaching",
        blocks,
        routing="local_calculation",
        focus=Focus(
            kind="goal", route="scenario", element="explore.goal", target=target, target_date=by
        ),
        scenario=proposed if target == money(decimal(plan.target)) else p.scenario,
        suggestions=[chip("How is my goal going?")],
    )


REVISING = _words("like and so what about by if it was make is do actually say then no instead be")


def enough(p: "Planner") -> Reply | None:
    """“Is 15,000 a month enough?”, then “what would be enough?”"""
    u, talking = p.u, p._kind() == "goal"
    if "enough" not in u.words or u.percents or u.date or p._practising() or u.has("order"):
        return None
    if p._names_a_holding() or not (talking or u.any("goal", "monthly")):
        return None
    if u.unexplained(ASKING, GROUPS["that"], GROUPS["goal"], GROUPS["monthly"], ENOUGH):
        return None
    given = [*u.amounts, *(n for n in u.numbers if n >= 100)]
    if not given:
        asks = "How is my goal going?" if u.any("that") else "How much do I need each month?"
        if not (u.any("that", "goal", "monthly") or u.said("what", "how much")):
            return None
        reply = p.again(asks)
    else:
        saved = decimal(p.toolbox.goal_plan().monthly)
        if not u.has("monthly") and given[0] >= saved * 10:  # “is 20 lakh enough” is the target
            return None
        same = given[0] == saved
        amount = inr(money(given[0]))
        reply = p.again(
            "How is my goal going?" if same else f"What if I save {amount} a month in total?"
        )
    return replace(reply, certain=True) if reply else None


def reaching(p: "Planner") -> Reply | None:
    """When the plan gets there, and what it would take to get there on time."""
    u, words = p.u, set(p.u.words)
    unchanged = u.said("nothing changes", "i keep", "i carry on", "i continue", "at this rate")
    # “I want it by 2032, what would it take?” asks for the amount and gives the date.
    asks = u.said("would it take", "does it take", "will it take")
    by = u.date if asks or words & {"need", "needs", "needed"} else None
    if u.percents or (u.date and not by) or u.within or u.months or len(u.amounts) > 1:
        return None
    # “What if I only need 20 lakh?” is the same plan against another target.
    another = bool(words & {"need", "needed", "wanted"} and u.amounts) and not u.has("monthly")
    if "if" in words and not unchanged and not another:
        return None
    if u.any("order", "test", "largest", "smallest") or p._practising() or p._names_a_holding():
        return None
    talking = p._kind() == "goal"
    aims = u.has("goal") or bool({"reach", "hit", "there"} & words)
    when = u.said("how long", "when will i", "when would i", "when do i", "when can i")
    each = u.has("monthly") and u.said("how much", "what") and words & EACH_MONTH
    helps = (
        talking
        and bool(words & {"should", "fix", "close", "catch", "improve", "rid"})
        and p._only(CLOSING, ASKING, GROUPS["that"], GROUPS["goal"], _words("gap can to rid"))
    )
    helps = helps or u.said("stopping me", "holding me back")
    if not (another or (when and (aims or talking)) or each or helps or (by and (aims or talking))):
        return None
    target = money(u.amounts[0]) if u.amounts else None
    found = p.toolbox.call("reach_goal", target=target, target_date=by)
    saved, amount = found.saved, inr(found.target)
    blocks = []
    if not decimal(saved.shortfall):
        text = f"Your plan already reaches {amount} by {long_date(saved.target_date)}."
        blocks.append(block("computed_result", text))
    else:
        needed = (
            f"{inr(found.needed)} a month would reach {amount} by {long_date(saved.target_date)}. "
            f"Your plan has {inr(saved.monthly)}."
        )
        kept = (
            f"At {inr(saved.monthly)} a month you would reach {amount} around "
            f"{_month(found.reached_on)}."
            if found.reached_on
            else f"At {inr(saved.monthly)} a month you wouldn’t reach {amount} within 50 years."
        )
        blocks += [
            block("computed_result", t)
            for t in ([kept, needed] if when or another else [needed, kept])
        ]
        if helps:
            choice = "A smaller goal or a later date would also close it. That choice is yours."
            blocks.append(block("education", choice))
    growth = decimal(saved.annual_return)
    steady = f"steady growth of {pct(growth)} a year" if growth else "no growth"
    blocks.append(block("scenario_assumption", f"This assumes {steady} and equal monthly amounts."))
    proposed = None
    if target is None and decimal(saved.shortfall):
        proposed = GoalInputs(
            monthly=found.needed, target_date=saved.target_date, annual_return=saved.annual_return
        )
        if p.workspace.route == "scenario":  # the page and the chat share one what-if
            p.toolbox.call("show_scenario", inputs=proposed.model_dump())
    return Reply(
        "reaching",
        blocks,
        routing="local_calculation",
        focus=Focus(kind="goal", route="scenario", element="explore.goal"),
        scenario=proposed or p.scenario,
        suggestions=[chip("Use ₹500 more", "Use 500 more"), chip("Show it in Explore")]
        if proposed
        else [chip("How is my goal going?")],
    )


def unnamed(p: "Planner") -> Reply | None:
    """Why a holding shows a code. A name is only used when it was checked."""
    words = set(p.u.words)
    if not words & _words("name names named code codes identifier isin label unnamed number"):
        return None
    if not p.u.has("holding") and not words & _words("isin instead"):
        return None
    if not words & _words("why no without instead what who which"):
        return None
    rows = [row["instrument"] for row in p.toolbox.state["allocation"] if row["instrument"] != CASH]
    codes = [short_name(item) for item in rows if short_name(item) == item.removeprefix("ISIN:")]
    if not rows or p.u.percents or p.u.amounts:
        return None
    told = (
        f"{listed(codes)} {'is the ISIN' if len(codes) == 1 else 'are ISINs'} in your records, the "
        "code that identifies an investment. I only show a name once it has been checked, so I "
        "don’t guess one."
        if codes
        else "Every investment you have recorded shows a name here."
    )
    return Reply(
        "unnamed",
        [block("observed_fact", told)],
        routing="local_lookup",
        focus=Focus(kind="ranking", instruments=rows),
        scenario=p.scenario,
        suggestions=[chip("Show my holdings"), chip("Which holding is largest?")],
    )


def repeated(p: "Planner") -> Reply | None:
    """Short questions about what was just said: “how much is that?”, “why does it matter?”"""
    words = set(p.u.words)
    if p.focus is None or not p.u.has("that") or len(p.u.words) > 7:
        return None
    if p.focus.kind == "concept" and p.focus.concept and "matter" in words:
        return p.again(f"Why does {p.focus.concept} matter?")
    if p.focus.kind in {"ranking", "holding"} and p.focus.instruments:
        if words & {"much", "worth", "value"} and p._only(
            ASKING, GROUPS["that"], GROUPS["worth"], _words("and so value one")
        ):
            return p._holding(p.focus.instruments[:1])
    return None


def priced(p: "Planner") -> Reply | None:
    """“What price?” after an answer about one holding."""
    if p.focus is None or p.focus.kind != "holding" or not p.focus.instruments:
        return None
    if "price" not in p.u.words or p.u.unexplained(ASKING, _words("price each per unit one")):
        return None
    return p._holding(p.focus.instruments[:1])


def whereabouts(p: "Planner") -> Reply | None:
    """“Where’s my money?”"""
    asks = re.search(
        r"\bwhere(?:s| is| are) (?:all )?(?:of )?(?:my )?(?:money|savings)\b", p.u.text
    )
    return overview(p) if asks and len(p.u.words) <= 6 else None


def topping_up(p: "Planner") -> Reply | None:
    """“Put 5k more into gold” moves recorded cash, since a what-if can’t invent money."""
    u = p.u
    if len(u.amounts) != 1 or u.percents or u.any("goal", "monthly", "test") or p._practising():
        return None
    into = re.search(r"\b(?:into|in|to|on)\b(.*)$", p.question, re.IGNORECASE)
    named = p._named(tuple(re.findall(r"[a-z]+", into[1].lower())), into[1]) if into else []
    placing = _words("put add adding putting invest more extra look went was were moved")
    if len(named) != 1 or not set(u.words) & placing:
        return None
    cash = next(
        (r["value"] for r in p.toolbox.state["allocation"] if r["instrument"] == CASH), None
    )
    if cash is None or decimal(cash) < u.amounts[0]:
        return None
    amount = inr(money(u.amounts[0]))
    reply = p.again(f"What if I moved {amount} from cash into {short_name(named[0])}?")
    if reply:
        told = f"I took the {amount} from your recorded cash."
        reply.blocks.insert(0, block("scenario_assumption", told))
    return reply


def adopting(p: "Planner") -> Reply | None:
    """“Use that amount” keeps the what-if that was just worked out."""
    words = set(p.u.words)
    if p._kind() != "goal" or not isinstance(p.scenario, GoalInputs) or not p.u.has("that"):
        return None
    plain = not (p.u.numbers or p.u.amounts or p.u.percents or p.u.date or p.u.months)
    if plain and p.u.said("set that up", "set it up", "do that", "do it", "go with that"):
        if p._only(_words("set that it up do go with lets yes yeah sure"), GROUPS["goal"]):
            return p._review()
    if p.u.numbers or p.u.amounts or p.u.percents or not words & {"use", "take", "try"}:
        return None
    if not p._only(_words("use take try amount one number plan"), GROUPS["that"]):
        return None
    return p._goal(p.scenario, Focus(kind="goal", route="scenario", element="explore.goal"))


def _month(date: str) -> str:
    return long_date(date).split(" ", 1)[1]
