"""Questions about a strategy test: what is being asked, and the answer in plain words.

``read`` only decides what a question is about. Every figure in an answer comes from the test's own
record, through ``StrategyFacts``.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal

from kosh.agent.contracts import Aspect, Depth, DraftTest, Suggestion
from kosh.agent.language import FILLER, GROUPS, MONTHS, Utterance
from kosh.agent.wording import block, inr, pct, whole
from kosh.assistant_runtime import AnswerBlock
from kosh.common import decimal, listed, long_date
from kosh.strategy_dsl import READY, StrategyDefinition, builtins
from kosh.strategy_report import (
    LineId,
    LineReport,
    Moment,
    StrategyDay,
    StrategyFacts,
    StrategyReport,
)

SLOWER = frozenset("slower slow slowest longer".split())
QUICKER = frozenset("quicker quick quickest faster fast fastest shorter".split())
NEW = frozenset("another different other new".split())
TRYING = frozenset("try test run use change set switch redo rerun repeat backtest replay".split())
TRADED = frozenset("trades trade traded trading bought sold buy sell".split())
FALLING = GROUPS["fall"] | frozenset("drawdown drawdowns worst deepest bottom risk risky".split())
ENDED = frozenset(
    "result results outcome summary summarise summarize perform performed performance make made "
    "earn earned profit profits gain gained return returns end ended finish finished".split()
)
NAMES_A_TEST = GROUPS["test"] - {"trades", "traded"}
BETTER = frozenset(
    "better best beat beats beaten win wins winning won ahead outperform outperformed".split()
)
WORSE = frozenset("worse worst behind lose loses lost underperform underperformed".split())
# Words that point at a strategy test even when the conversation was about something else.
SPECIFIC = (
    GROUPS["test"]
    | GROUPS["cost"]
    | {"trade", "trading", "baseline", "benchmark", "rebalance", "rebalancing", "drawdown"}
)
OTHER_SUBJECT = (
    GROUPS["holding"]
    | GROUPS["goal"]
    | GROUPS["cash"]
    | frozenset("portfolio journal statement statements news contribution contributions".split())
)
KNOWN = (
    FILLER.union(
        *(
            GROUPS[name]
            for name in (
                "ask see where explain simple fall rise largest smallest result that why test cost "
                "doubt compare performance total first second other go back instead more less"
            ).split()
        )
    )
    | SLOWER
    | QUICKER
    | NEW
    | TRYING
    | BETTER
    | WORSE
    | TRADED
    | FALLING
    | ENDED
    | frozenset(MONTHS)
    | frozenset(
        "line lines chart graph curve account pretend rebalance rebalancing rebalanced quarterly "
        "quarter baseline benchmark happen happened happens happening goes went turn turned walk "
        "through along way time times day days date dates point moment long short amount pay paid "
        "took taken than rather simply only plain same thing things stuff one ones actually even "
        "still signal signals check held final hold holds validation unseen trend average averages "
        "work works worked working much many often lot lots little bit very such bad good well "
        "between part most last latest recent previous earlier before after next today tomorrow "
        "life year price prices gap market sat sit stay stayed percent has have had its their they "
        "looking about settings split costs start starting begin money by if each per how come old "
        "were far keep reason never ever not dont didnt doesnt isnt wasnt cant couldnt im ive its "
        "thats adjust edit".split()
    )
)
# “Holding” is the comparison line here, but a portfolio holding everywhere else.
HOLDING = re.compile(
    r"\bbuy(?:ing)?(?: and)? hold(?:ing)?\b|"
    r"(?P<before>\b(?:than|just|only|simply|plain|with|to|did|beat|beats|versus|vs|against) )"
    r"holding\b"
)


@dataclass(frozen=True)
class Asked:
    aspect: Aspect
    line: LineId | None = None
    # A ready-made rule named in the question, for a test other than the one on screen.
    rule: str | None = None
    date: str | None = None
    moment: Moment | None = None
    here: bool = False
    show: bool = False
    explicit: bool = False
    simple: bool = False
    # True for “did it beat holding?” and False for “did it do worse?”.
    better: bool | None = None
    # True when only the conversation or the page can say what “this” or “it” means.
    vague: bool = False
    # True for “explain this” or “what about rebalancing”, which keep the part being discussed.
    general: bool = False
    draft: dict[str, str] = field(default_factory=dict)


def _date_in(question: str) -> str | None:
    """“12 March” without a year, as MM-DD."""
    months = "|".join(sorted(MONTHS, key=len, reverse=True))
    found = re.search(
        rf"\b(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? ({months})\b|"
        rf"\b({months}) (\d{{1,2}})(?:st|nd|rd|th)?\b(?! ?\d)",
        question.lower(),
    )
    if not found:
        return None
    number, name = (found[1], found[2]) if found[1] else (found[4], found[3])
    return f"{MONTHS[name]:02}-{int(number):02}" if 1 <= int(number) <= 31 else None


def _drafted(u: Utterance, words: set[str], length: int) -> dict[str, str] | None:
    """The settings a request for a new test changes. An empty result opens the form as it is."""
    trying = words & TRYING or {"what", "if"} <= words or {"about"} & words or length <= 4
    costs = words & GROUPS["cost"] or {"price", "gap"} <= words
    if costs and u.percents:
        gap = "slippage" in words or "gap" in words
        return {"gap_pct" if gap else "fee_pct": format(abs(u.percents[0]), "f")}
    if trying and words & (SLOWER | QUICKER) and not words & ENDED:
        chosen = {"rule": "sma_50_200" if words & SLOWER else "sma_cross"}
        return chosen | ({"money": format(u.amounts[0], "f")} if u.amounts else {})
    if trying and "quarterly" in words or {"every", "quarter"} <= words:
        return {"cadence": "quarterly"}
    money = u.amounts[0] if u.amounts else None
    if money and words & {
        "start",
        "starting",
        "with",
        "pretend",
        "instead",
        "begin",
        "actually",
        "make",
    }:
        return {"money": format(money, "f")}
    if words & NEW and words & NAMES_A_TEST and trying:
        return {"rule": "other"} if words & {"rule", "strategy"} else {}
    if words & {"compare"} and words & {"rules", "strategies"}:
        return {}
    told = ENDED | TRADED | GROUPS["cost"] | GROUPS["compare"] | GROUPS["doubt"] | {"did", "does"}
    if words & {"test", "try", "backtest", "replay", "run"} and not words & (told - TRYING):
        if words & {"rule", "rules", "strategy", "strategies", "trend"}:
            return {}
    changing = words & {"change", "edit", "adjust", "again", "redo", "rerun", "repeat"}
    if changing and words & (NAMES_A_TEST | {"run", "dates", "costs", "settings", "split"}):
        return {}
    return None


def _aspect(words: set[str], text: str) -> Aspect | None:
    def said(*phrases: str) -> bool:
        return any(f" {phrase} " in f" {text} " for phrase in phrases)

    costs = bool(words & GROUPS["cost"]) or said("price gap")
    if words & GROUPS["doubt"] or said("real life", "work again", "keep working", "next year"):
        return "trust"
    if words & {"why", "reason"} or said("how come"):
        falls = words & FALLING and not words & GROUPS["compare"]
        return "costs" if costs else "falls" if falls else "why"
    if costs:
        return "costs"
    if said("final check", "held up", "hold up", "holds up") or words & {"validation", "unseen"}:
        return "check"
    if words & FALLING:
        return "falls"
    if said("does it buy", "does it sell", "does it trade", "does the rule"):
        return "rule"
    if words & {"how"} and words & {"work", "works"}:
        return "rule"
    if words & TRADED and not words & NAMES_A_TEST:
        return "trades"
    describing = words & {"what", "whats", "how", "explain", "describe", "show", "remind"}
    if words & {"rule", "rules", "strategy", "signal", "signals"} and describing:
        if not words & (ENDED | GROUPS["compare"]) and not said("how did", "did the", "did my"):
            return "rule"
    if words & (ENDED | GROUPS["compare"]) or said(
        "how did", "did it", "did this", "did that", "walk me", "what happened", "tell me more"
    ):
        return "result"
    if words & NAMES_A_TEST and words & {"show", "open", "see", "last", "latest", "my"}:
        return "result"
    return None


def read(u: Utterance, question: str) -> Asked | None:
    """What a question wants to know about a test, or None when it is about something else."""
    text = HOLDING.sub(lambda found: (found["before"] or "") + "baseline", u.text)
    spoken = text.split()
    words = set(spoken)
    if u.any("example", "undo") or words & {"save", "apply", "approve", "confirm"} or not words:
        return None
    line: LineId | None = None
    if words & {"rebalance", "rebalancing", "rebalanced"}:
        line = "rebalance"
        words -= {"monthly"}
    about_it = words & (GROUPS["that"] | GROUPS["compare"] | {"rule", "strategy"})
    if words & {"baseline", "benchmark"} and not about_it and line is None:
        line = "baseline"
    if words & OTHER_SUBJECT or "monthly" in words:
        return None
    if f" {text} ".startswith((" what is a ", " what is an ", " whats a ", " whats an ")):
        return None
    if words & {"mean", "means", "meaning"} and not words & (GROUPS["that"] | {"here", "result"}):
        return None
    if [word for word in spoken if word not in KNOWN and word != "monthly"]:
        return None
    named = bool(words & NAMES_A_TEST) or line is not None
    seen = u.any("see", "go") or "chart" in words
    if spoken[-1] in {"go", "gone"}:  # “How did my test go?”
        seen = u.has("see")
    draft = _drafted(u, words, len(spoken))
    if draft is not None:
        return Asked("change", explicit=named, vague=not words & SPECIFIC, draft=draft)
    if u.percents or u.amounts:
        return None
    better = None
    if spoken[0] in {"did", "does", "is", "was", "has"} and bool(words & BETTER) != bool(
        words & WORSE
    ):
        better = bool(words & BETTER)
    earlier = words & {"previous", "earlier", "last", "before", "both", "tests", "first", "other"}
    if earlier and words & (GROUPS["compare"] | {"than"}) and not words & TRADED:
        return Asked("compare", explicit=named, vague=not named, show=seen, better=better)
    rule = "sma_50_200" if words & SLOWER else "sma_cross" if words & QUICKER else None
    pointing = bool(words & {"point", "day", "date", "moment"}) or seen
    here = bool(words & {"point", "day", "date"} and words & {"this", "that"})
    here = here or "happened here" in text
    dated = u.date or _date_in(question)
    simple = bool(words & (GROUPS["simple"] - {"simply"})) or any(
        phrase in text for phrase in ("dont understand", "dont get", "didnt understand", "im lost")
    )
    # “Make that simpler” is about the wording, but “how much did it make” is about the result.
    aspect = _aspect(words - {"make"} if simple else words, text)
    moment: Moment | None = None
    if words & TRADED and words & {"first", "last", "latest"}:
        aspect, moment = "day", "last_trade" if words & {"last", "latest"} else "first_trade"
    elif pointing and not here and words & {"lowest", "worst", "deepest", "bottom"}:
        aspect, moment = "falls", "lowest"
    elif pointing and words & {"highest", "peak", "top", "best"} and not words & NAMES_A_TEST:
        aspect, moment = "day", "highest"
    elif dated:
        aspect = "day"
    elif here and aspect in {None, "result"}:
        aspect = "day"
    vague = not words & SPECIFIC and not dated and moment is None
    general = aspect is None
    if aspect is None:
        pointing_words = GROUPS["that"] | GROUPS["explain"] | GROUPS["simple"]
        lost = u.any("explain", "simple", "see") or words <= FILLER | {"what", "whats", "this"}
        bare = seen and words <= FILLER | GROUPS["see"] | GROUPS["go"]
        if line is None and not bare and not (lost and words & pointing_words):
            return None
        aspect, vague = "result", line is None
    return Asked(
        aspect,
        line=line,
        rule=rule,
        date=dated,
        moment=moment,
        here=here,
        show=seen,
        explicit=named and aspect not in {"day", "trust"},
        simple=simple,
        better=better,
        vague=vague,
        general=general,
    )


# Wording ----------------------------------------------------------------------


def near(value: str) -> str:
    return pct(decimal(value).quantize(Decimal("0.01")))


def _upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def rule_name(rule_id: str | None, name: str) -> str:
    if rule_id in READY:
        return f"the {name[:1].lower()}{name[1:]}"
    if name == "Your rule":
        return "your rule"
    return f"your rule “{name}”" if rule_id else "the trend rule"


def _named(line: LineReport, report: StrategyReport) -> str:
    if line.line == "baseline":
        return "simply holding"
    if line.line == "rebalance":
        return line.name[:1].lower() + line.name[1:]
    if line is not report.lines[0]:
        return "the 5 and 20 day trend rule"
    return rule_name(report.rule_id, report.rule)


def _line(facts: StrategyFacts) -> LineReport:
    return next(item for item in facts.report.lines if item.line == facts.line)


def _gap(ours: LineReport, holding: LineReport) -> Decimal:
    return decimal(ours.final) - decimal(holding.final)


def _apart(gap: Decimal, what: str = "it") -> str:
    if not gap:
        return f"level with {what}"
    return f"{whole(abs(gap))} {'ahead of' if gap > 0 else 'behind'} {what}"


def _verdict(gap: Decimal, better: bool | None) -> str:
    """A yes-or-no question gets its yes or no first."""
    if better is None or not gap:
        return ""
    return "Yes. " if (gap > 0) == better else "No. "


def _caution(report: StrategyReport) -> AnswerBlock:
    return block(
        "limitation",
        "These prices are made up. They move in a steady wave that suits a trend rule, so this "
        "says nothing about real markets."
        if report.synthetic
        else "These are past prices. They can’t show what the rule would do next.",
    )


def _result(facts: StrategyFacts, depth: Depth, better: bool | None) -> list[AnswerBlock]:
    report, ours, holding = facts.report, _line(facts), facts.report.lines[-1]
    name = _upper(_named(ours, report))
    turned = f"{name} turned {inr(report.initial)} of pretend money into {whole(ours.final)}"
    if ours is holding:
        return [
            block(
                "computed_result",
                f"{turned}. It bought at the start, kept everything and paid "
                f"{whole(holding.costs)} in costs.",
            ),
            _caution(report),
        ]
    gap = _gap(ours, holding)
    verdict = _verdict(gap, better)
    if not ours.trades:
        text = (
            f"{verdict}{name} never bought anything on these dates, so the pretend "
            f"{inr(report.initial)} stayed in cash. Simply holding reached {whole(holding.final)}."
        )
        return [block("computed_result", text), _caution(report)]
    if depth == "simple":
        text = f"{verdict}{turned}. Just holding would have made it {whole(holding.final)}."
        return [block("computed_result", text), _caution(report)]
    text = (
        f"{verdict}{turned}. Simply holding reached {whole(holding.final)} over the same dates, "
        f"so this ended {_apart(gap)}. Trading costs are already taken off."
    )
    deeper = decimal(ours.fall.pct) > decimal(holding.fall.pct)
    falls = (
        f"It {'fell further' if deeper else 'fell less'} on the way: {near(ours.fall.pct)} from "
        f"its highest point at worst, against {near(holding.fall.pct)}."
    )
    return [block("computed_result", text), block("computed_result", falls), _caution(report)]


def _why(facts: StrategyFacts, depth: Depth) -> list[AnswerBlock]:
    report, ours, holding = facts.report, _line(facts), facts.report.lines[-1]
    if ours is holding:
        return [
            block(
                "education",
                "Simply holding is what the other lines are compared with. It owns the chosen mix "
                "from the first day, so it takes every rise and every fall.",
            )
        ]
    gap, out = _gap(ours, holding), facts.sat_out
    if not ours.trades:
        text = (
            "The rule’s signal to buy never came, so the money stayed in cash. Simply holding "
            f"{'gained' if gap < 0 else 'lost'} {whole(abs(gap))} in that time."
        )
        return [block("computed_result", text)]
    extra = decimal(ours.costs) - decimal(holding.costs)
    costs = f"It also paid {whole(abs(extra))} {'more' if extra > 0 else 'less'} in trading costs."
    if ours.line == "rebalance":
        text = (
            f"It never left the market. Each {'quarter' if 'Quarter' in ours.name else 'month'} it "
            "sold some of what had grown and bought what had lagged, to get back to the chosen "
            f"split. Compared with holding, it ended {_apart(gap)}."
        )
        return [block("computed_result", text), block("computed_result", costs)]
    if out is None or not out.days:
        text = f"It was invested the whole time. Compared with holding, it ended {_apart(gap)}."
        return [block("computed_result", text), block("computed_result", costs)]
    missed = decimal(out.holding_change)
    agrees = missed and (missed < 0) == (gap > 0)
    lead = (
        f"It {'sat out some falls' if missed < 0 else 'missed some rises'}. "
        if agrees
        else "No single thing decided it. "
    )
    text = (
        f"{lead}On {out.days} of {out.of_days} days the rule was out of at least one investment. "
        f"What it was out of {'lost' if missed < 0 else 'gained'} {whole(abs(missed))} for someone "
        "simply holding."
    )
    if depth == "simple":
        text = (
            f"The rule was out of the market when prices {'fell' if missed < 0 else 'rose'}. "
            f"Holding {'lost' if missed < 0 else 'gained'} {whole(abs(missed))} in that time."
        )
        return [block("computed_result", text)]
    return [block("computed_result", text), block("computed_result", costs), _caution(report)]


def _costs(facts: StrategyFacts, depth: Depth) -> list[AnswerBlock]:
    report, ours, holding = facts.report, _line(facts), facts.report.lines[-1]
    fees = (
        f"Each trade costs a {pct(report.fee_pct)} fee, and goes through at a price "
        f"{pct(report.gap_pct)} worse than quoted."
    )
    if ours is holding:
        text = f"Simply holding paid {whole(holding.costs)} for {holding.trades} trades."
        return [block("computed_result", text), block("scenario_assumption", fees)]
    text = (
        f"Trading cost {whole(ours.costs)} for {_named(ours, report)} and {whole(holding.costs)} "
        f"for simply holding. The rule made {ours.trades} trades and holding made "
        f"{holding.trades}. Both are already taken off the results."
    )
    if ours.line == "rebalance":
        text = text.replace("The rule made", "It made")
    if depth == "simple":
        text = f"The rule paid {whole(ours.costs)} to trade. Holding paid {whole(holding.costs)}."
        return [block("computed_result", text)]
    blocks = [block("computed_result", text), block("scenario_assumption", fees)]
    if ours.costlier_final and report.costlier_fee_pct and report.costlier_gap_pct:
        blocks.append(
            block(
                "computed_result",
                f"With a {pct(report.costlier_fee_pct)} fee and a {pct(report.costlier_gap_pct)} "
                f"price gap it would have ended at {whole(ours.costlier_final)}.",
            )
        )
    return blocks


def _falls(facts: StrategyFacts, depth: Depth, here: bool) -> list[AnswerBlock]:
    report, ours, holding = facts.report, _line(facts), facts.report.lines[-1]
    blocks = []
    if here and facts.day and facts.day.below_high_pct is not None:
        below = decimal(facts.day.below_high_pct)
        where = (
            f"{near(facts.day.below_high_pct)} below its highest point so far"
            if below
            else "at its highest point so far"
        )
        blocks.append(block("computed_result", f"On {long_date(facts.day.date)} it was {where}."))
    if not decimal(ours.fall.pct):
        text = f"{_upper(_named(ours, report))} never closed below an earlier high."
    else:
        text = f"At worst, {_named(ours, report)} was {near(ours.fall.pct)} below its highest point"
        if ours.fall.high and ours.fall.low:
            text += (
                f". It peaked on {long_date(ours.fall.high)} and was lowest on "
                f"{long_date(ours.fall.low)}"
            )
        text += "."
    if ours is not holding and depth != "simple":
        text += f" Simply holding fell {near(holding.fall.pct)} at worst."
    return [*blocks, block("computed_result", text)]


def _trades(facts: StrategyFacts) -> list[AnswerBlock]:
    report, ours = facts.report, _line(facts)
    if not ours.trades or facts.first_trade is None or facts.last_trade is None:
        return [block("computed_result", f"{_upper(_named(ours, report))} never traded.")]
    if ours.line == "baseline":
        text = (
            f"Simply holding made {ours.trades} trades on {long_date(facts.first_trade)} and never "
            "traded again."
        )
        return [block("computed_result", text)]
    text = (
        f"{_upper(_named(ours, report))} traded {ours.trades} times between "
        f"{long_date(facts.first_trade)} and {long_date(facts.last_trade)}. It bought "
        f"{facts.bought} times and sold {facts.sold}."
    )
    if facts.average_invested_pct:
        text += f" On an average day {near(facts.average_invested_pct)} of the money was invested."
    return [block("computed_result", text)]


def _rule(facts: StrategyFacts, depth: Depth) -> list[AnswerBlock]:
    ours = _line(facts)
    if ours.line == "baseline":
        text = "Buy the chosen mix on the first day, then keep it. That is all it does."
        return [block("education", text)]
    if ours.line == "rebalance":
        often = "quarter" if "Quarter" in ours.name else "month"
        text = f"Keep the chosen split. Each {often}, sell what grew too big and buy what shrank."
        return [block("education", text)]
    blocks = [block("education", facts.report.plain)]
    if depth != "simple":
        blocks.append(
            block(
                "education",
                "Kosh checks this after each day’s close and trades at the next day’s open, so it "
                "never acts on a price it couldn’t have known.",
            )
        )
    return blocks


def _check(facts: StrategyFacts) -> list[AnswerBlock]:
    report, ours, holding = facts.report, _line(facts), facts.report.lines[-1]
    if not report.check_from or ours.check_return_pct is None or holding.check_return_pct is None:
        return [
            block(
                "unknown",
                "No days were kept apart in this test, so there is no final check to read. You can "
                "add one under “Dates, split and costs”.",
            )
        ]

    def moved(line: LineReport) -> str:
        value = decimal(line.check_return_pct or "0")
        return f"{'gained' if value >= 0 else 'lost'} {near(str(value))}"

    text = f"The days from {long_date(report.check_from)} were kept apart as a final check. "
    text += (
        f"In them {_named(ours, report)} {moved(ours)}."
        if ours is holding
        else f"In them {_named(ours, report)} {moved(ours)} and simply holding {moved(holding)}."
    )
    return [block("computed_result", text), _caution(report)]


def _trust(facts: StrategyFacts) -> list[AnswerBlock]:
    first = "This isn’t a reason to use the rule. It is one replay of one set of prices"
    if facts.report.synthetic:
        first += ", and those prices are made up to move in a steady wave that suits it"
    return [
        block("limitation", f"{first}."),
        block(
            "limitation",
            "It also leaves out tax and the effect of your own orders. I can’t tell you what to "
            "buy or sell.",
        ),
    ]


def _day(facts: StrategyFacts) -> list[AnswerBlock]:
    found: StrategyDay | None = facts.day
    assert found is not None
    blocks = []
    if found.asked:
        blocks.append(
            block(
                "limitation",
                f"There were no prices on {long_date(found.asked)}, so this is the day before it "
                "that had some.",
            )
        )
    text = f"On {long_date(found.date)} the pretend account closed at {inr(found.value)}"
    if found.below_high_pct is not None:
        below = decimal(found.below_high_pct)
        text += (
            f", {near(found.below_high_pct)} below its highest point."
            if below
            else ", its highest point so far."
        )
    else:
        text += "."
    done = [
        f"{trade.side} {decimal(trade.units).normalize():f} units of {trade.name} at "
        f"{inr(decimal(trade.price).quantize(Decimal('0.01')))}"
        for trade in found.trades
    ]
    text += f" It {listed(done)}." if done else " It didn’t trade."
    wants = [
        f"sell all of {name}" if not decimal(units) else f"hold {units} units of {name}"
        for name, units in found.next_orders.items()
    ]
    if wants:
        text += f" At the close, the rule said to {listed(wants)} the next day."
    return [*blocks, block("computed_result", text)]


def _said(
    facts: StrategyFacts, aspect: Aspect, depth: Depth, here: bool, better: bool | None
) -> list[AnswerBlock]:
    match aspect:
        case "why":
            return _why(facts, depth)
        case "costs":
            return _costs(facts, depth)
        case "falls":
            return _falls(facts, depth, here)
        case "trades":
            return _trades(facts)
        case "rule":
            return _rule(facts, depth)
        case "check":
            return _check(facts)
        case "trust":
            return _trust(facts)
        case "day":
            return _day(facts)
        case _:
            return _result(facts, depth, better)


def answer(
    facts: StrategyFacts,
    asked: Asked,
    depth: Depth,
    *,
    warned: bool,
) -> list[AnswerBlock]:
    """``warned`` is true when the last answer already said what these prices can’t show."""
    blocks = _said(facts, asked.aspect, depth, asked.here, asked.better)
    caution = _caution(facts.report)
    return [item for item in blocks if not (warned and item == caution)]


def drafted(draft: DraftTest, has_test: bool) -> str:
    """Names what to review. Whether the form is open is for the page to say."""
    changes = [
        *([rule_name(draft.rule, READY[draft.rule])] if draft.rule in READY else []),
        *([f"a {pct(draft.fee_pct)} fee"] if draft.fee_pct else []),
        *([f"a {pct(draft.gap_pct)} price gap"] if draft.gap_pct else []),
        *([f"{inr(draft.money)} of pretend money"] if draft.money else []),
        *([f"{draft.cadence} rebalancing"] if draft.cadence else []),
    ]
    if not changes and has_test:
        return (
            "The same settings as this test. Change what you like, then press Run the comparison."
        )
    if not changes:
        return (
            "Pick a rule, then press Run the comparison. Kosh replays it on past prices beside "
            "simply holding and takes off trading costs. It never places an order."
        )
    first = _upper(listed(changes))
    if not has_test:
        first += ", with the usual dates and costs."
    elif draft.rule in READY:
        # Unless the person chose their own dates, a test starts once its rule can work.
        needs = StrategyDefinition.from_dict(builtins()[draft.rule]).warmup
        first += (
            ", with the same money and costs. The dates may move to fit, because this rule needs "
            f"{needs} earlier days of prices."
        )
    else:
        first += ", with everything else as it was in this test."
    return f"{first} Look it over. Nothing runs until you press Run the comparison."


def _lead(report: StrategyReport) -> Decimal:
    """Percentage points ahead of simply holding, which compares tests with different money."""
    return decimal(report.lines[0].return_pct) - decimal(report.lines[-1].return_pct)


def versus(
    reports: list[StrategyReport], differences: list[str], better: bool | None
) -> list[AnswerBlock]:
    """Two tests, newest first, each measured against simply holding on its own dates."""
    names = [rule_name(report.rule_id, report.rule) for report in reports]
    if names[0] == names[1]:
        names = ["this test", "the earlier one"]
    told = []
    for report, name, what in zip(reports, names, ("simply holding", "it"), strict=True):
        line = report.lines[0]
        idle = "" if line.trades else ", because it never bought anything"
        told.append(f"{_upper(name)} ended {_apart(_gap(line, report.lines[-1]), what)}{idle}.")
    new, old = reports
    verdict = _verdict(_lead(new) - _lead(old), better)
    blocks = [block("computed_result", f"{verdict}{' '.join(told)}")]
    if differences:
        blocks.append(
            block(
                "limitation",
                f"Their {listed(differences)} differ too, so compare each test with simply holding "
                "on its own dates, not with the other test’s final amount.",
            )
        )
    blocks.append(_caution(new if new.synthetic else old))
    return blocks


def suggestions(facts: StrategyFacts, aspect: Aspect, *, shown: bool) -> list[Suggestion]:
    ours, holding = _line(facts), facts.report.lines[-1]
    gap = _gap(ours, holding)
    offers: list[tuple[Aspect, str, str]] = []
    if ours is not holding and gap:
        better = gap > 0
        offers.append(
            (
                "why",
                "Why did it do better?" if better else "Why did it fall behind?",
                f"Why did it end {'ahead of' if better else 'behind'} simply holding?",
            )
        )
    offers += [
        ("costs", "What did trading cost?", "What did trading cost?"),
        ("falls", "What was the worst fall?", "What was the worst fall?"),
        ("rule", "What is the rule?", "What is the rule?"),
    ]
    chosen = [Suggestion(label=label, ask=ask) for kind, label, ask in offers if kind != aspect][:2]
    if aspect == "falls" and ours.fall.low and not shown:
        chosen = [Suggestion(label="Show the lowest point", ask="Show me the lowest point")]
    slower = facts.report.rule_id != "sma_50_200"
    label = f"Try the {'slower' if slower else 'quicker'} rule"
    return [*chosen, Suggestion(label=label, ask=label)]
