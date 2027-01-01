"""Which of the person's holdings a phrase means, and how sure that is.

“Gold” names a holding. “My two smallest” and “everything except gold” can be worked out from the
records. “The shaky half” can't: it is the person's own idea, so the best Kosh can do is say which
holding would fit, show what follows if that is right, and ask. This module keeps those apart, for
the local planner and for a hosted model's reading alike. A model's pick is never more than a guess
here, however sure it sounds.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from functools import cache
from typing import TYPE_CHECKING, Any, Literal

from kosh.agent.contracts import Focus
from kosh.agent.kinds import KIND_NAMES, KINDS
from kosh.agent.language import FILLER, GROUPS, NUMBER_WORDS, UNITS, plainly_moved, understand
from kosh.agent.meaning import Vector, closeness, unit, word
from kosh.agent.reply import Reply, chip
from kosh.agent.wording import block, inr, pct
from kosh.common import decimal, listed, long_date
from kosh.instruments import short_name, verified_names
from kosh.price_moves import CASH, percent_text

if TYPE_CHECKING:
    from kosh.agent.planner import Planner

# How the holdings were found. Everything but “described” rests on a name, a record or a figure.
Basis = Literal["named", "kind", "size", "rest", "every", "earlier", "described", "unknown"]


@dataclass(frozen=True)
class Subject:
    """What a phrase points at."""

    basis: Basis
    instruments: tuple[str, ...] = ()
    # The person's own words, to say back to them.
    phrase: str = ""
    # “Half”, as a percentage of the total, when they gave the size of the part they mean.
    portion: Decimal | None = None
    # Something they named that isn't in the records.
    missing: str | None = None
    why: str = ""

    @property
    def settled(self) -> bool:
        return self.basis not in {"described", "unknown"}


# Reading the phrase ---------------------------------------------------------------

_MOVES = GROUPS["fall"] | GROUPS["rise"]
_MOVED = "|".join(sorted(_MOVES - {"up", "down"}, key=len, reverse=True))
_STARTS = r"(?:if|suppose|supposing|imagine|say|assume|assuming|when|and|but|only|just|about)"
# “If the shaky half lost a tenth” and “a 10% drop in the shaky half”.
BEFORE_MOVE = re.compile(
    rf"\b{_STARTS}\s+((?:(?!\b{_STARTS}\b)[^,.;?!])+?)\s+(?:were to |was to |would |to |all |both |"
    rf"suddenly |just |only |went |goes |go |each )*(?:{_MOVED}|up|down)\b"
)
AFTER_MOVE = re.compile(rf"\b(?:{_MOVED})\s+(?:in|on|for|of|hits?|to)\s+([^,.;?!]+)")
_SHARES = {
    "half": Decimal(50),
    "third": Decimal("33.33"),
    "quarter": Decimal(25),
    "fifth": Decimal(20),
    "tenth": Decimal(10),
}
PORTION = re.compile(
    rf"\b(?:(?P<percent>\d{{1,2}}(?:\.\d+)?)\s*(?:%|percent)|"
    rf"(?:a |one )?(?P<part>{'|'.join(_SHARES)}))(?= of\b| my\b| the\b)"
    r"(?!\s+(?:of\s+)?(?:its|their|the|that)\s+(?:own\s+)?(?:price|value|worth)\b)|"
    r"\b(?:the|my|only|other|that)\s+(?:(?!(?:a|one|by|in)\b)[a-z-]+\s+){0,3}?"
    r"(?P<noun>half|third|quarter)\b"
    r"(?!\s+(?:of a|year|ago|percent))"
)
EXCEPT = re.compile(
    r"\b(?:except(?: for)?|other than|apart from|aside from|besides|but not|excluding|not counting|"
    r"leaving out|without (?:touching|counting)|(?:all|everything|anything) but)\s+([^,.;?!]+)"
)
_COUNT = "|".join([*UNITS, r"\d"])
_ORDER = "|".join(GROUPS["largest"] | GROUPS["smallest"])
COUNTED = re.compile(
    rf"\b(?:(?P<a>{_COUNT}) (?P<b>{_ORDER})|(?P<c>{_ORDER}) (?P<d>{_COUNT}))\b(?!\s*(?:%|percent))"
)
# Words that only say “some of it”, whatever they are called.
_PART = frozenset(
    "part parts bit bits side sides half third quarter stuff thing things one ones portion piece "
    "pieces chunk end section slice of money savings pot lot type kind sort bunch pile".split()
)
# Describes when or how much, or who it belongs to, and never which.
_ASIDE = frozenset(
    "whole entire only just really very more most quite pretty rather super kind suddenly tomorrow "
    "today next last week year month bad good happened happens price prices value values market "
    "whats what which that this these those it they them all both each every were would current "
    "currently overall total recorded own hold held have got actual same other rest "
    "else others first second".split()
)
_ENOUGH = 0.2  # how close a description has to be to risk or to safety
_APART = 0.05  # and how much closer to one of them
_ALIKE = 0.36  # how close a noun has to be to a kind of investment


def _mean(words: str) -> Vector:
    return unit(map(sum, zip(*(word(one) for one in words.split()), strict=True)))


@cache
def _poles() -> tuple[Vector, Vector]:
    return _mean("risky volatile unstable dangerous"), _mean("safe stable steady secure")


def _base(one: str) -> str:
    """“Steadier” and “safest” as the plain adjective."""
    for ending in ("iest", "ier"):
        if one.endswith(ending) and len(one) > len(ending) + 2:
            return one.removesuffix(ending) + "y"
    for ending in ("est", "er"):
        if one.endswith(ending) and any(word(stem := one.removesuffix(ending) + "e")):
            return stem
    return one


def _leaning(words: Sequence[str]) -> Literal["risky", "safe"] | None:
    """Whether a description is about risk. Any adjective is compared by meaning, none is listed."""
    risky, safe = _poles()
    words = [_base(one) for one in words]
    best = max(
        ((closeness(word(one), risky), closeness(word(one), safe)) for one in words),
        key=lambda pair: abs(pair[0] - pair[1]) if max(pair) >= _ENOUGH else 0,
        default=(0.0, 0.0),
    )
    if max(best) < _ENOUGH or abs(best[0] - best[1]) < _APART:
        return None
    return "risky" if best[0] > best[1] else "safe"


# What each holding is ---------------------------------------------------------------

_ISSUED = "single shares"


def kind_of(instrument: str) -> str | None:
    """The kind of investment a verified name says it is."""
    name = short_name(instrument).lower()
    if re.search(r"\d", name) or instrument == CASH:
        return None
    if not name.startswith("sample"):
        return _ISSUED
    words = set(name.split())
    for kind in KINDS.values():
        if words & {one for one in kind.names if " " not in one}:
            return kind.name
    return "mutual funds" if {"equity", "fund"} <= words else None


def _kind_named(words: Sequence[str]) -> str | None:
    """A kind of investment named outright, held or not."""
    spoken = f" {' '.join(words)} "
    for parts, name in sorted(KIND_NAMES.items(), key=lambda item: -len(item[0])):
        if f" {' '.join(parts)} " in spoken:
            return name
    return None


def _kind_like(words: Sequence[str]) -> set[str]:
    """Kinds a noun comes close to in meaning, such as “metal” for gold and silver."""
    found: dict[str, float] = {}
    for one in words:
        for kind in KINDS.values():
            nouns = [name for name in kind.names if " " not in name]
            near = max((closeness(word(one), word(noun)) for noun in nouns), default=0.0)
            found[kind.name] = max(found.get(kind.name, 0.0), near)
    return {name for name, near in found.items() if near >= _ALIKE}


SHARES = frozenset("share shares stock stocks".split())
_SHARED_KINDS = {"mutual funds", _ISSUED}  # “the shares part” of a book is any of these


def _of_kinds(rows: Sequence[str], kinds: set[str]) -> list[str]:
    if kinds & _SHARED_KINDS:
        kinds = kinds | _SHARED_KINDS
    return [item for item in rows if kind_of(item) in kinds]


# Finding the holdings ----------------------------------------------------------------


@dataclass
class _Book:
    rows: list[dict[str, Any]]
    names: list[str] = field(init=False)

    def __post_init__(self) -> None:
        self.rows = [row for row in self.rows if row["value"] is not None]
        self.names = [row["instrument"] for row in self.rows]

    def ordered(self, largest: bool) -> list[str]:
        ranked = sorted(self.rows, key=lambda row: decimal(row["value"]), reverse=largest)
        return [row["instrument"] for row in ranked]


def _plain(question: str) -> str:
    text = re.sub(r"[’‘'`]", "", question.lower())
    # “The big one” is about size, the same way the question itself is read.
    text = re.sub(r"\b(?:big|main) (?=(?:one|fund|holding|investment)s?\b)", "largest ", text)
    text = re.sub(
        r"\b(?:small|little|tiny) (?=(?:one|fund|holding|investment)s?\b)", "smallest ", text
    )
    return re.sub(r"\s+", " ", plainly_moved(text))


# “A 15% drop in that looks like in Explore” ends at “that”.
SHOWN_AS = re.compile(
    r"\s+(?:looks? like|do(?:es)?|means?|would|will|"
    r"(?:in|on) (?:explore|(?:the|a) (?:page|chart)))\b.*$"
)


def _phrase(question: str) -> str:
    """The words for what moves, without the ones that only introduce it."""
    text = _plain(question)
    found = BEFORE_MOVE.search(text) or AFTER_MOVE.search(text)
    if not found:
        return ""
    phrase = re.sub(rf"^(?:{_STARTS}|maybe|like|then|so)\s+", "", found[1].strip())
    phrase = re.sub(r"\s+(?:all|both|had|has|have|was|were|just|only|suddenly|it)$", "", phrase)
    phrase = SHOWN_AS.sub("", phrase)
    # What part, not of what: “the shaky half of my holdings” is “the shaky half”.
    whole = r"\s+(?:of|in|from)\s+(?:all\s+)?(?:my|the|what)\s+(?:own\s+)?[a-z ]*$"
    shorter = re.sub(whole, "", phrase)
    return shorter if set(shorter.split()) - FILLER - _ASIDE else phrase


def _portion(text: str) -> Decimal | None:
    found = PORTION.search(text)
    if not found:
        return None
    if found["percent"]:
        return Decimal(found["percent"])
    return _SHARES[found["part"] or found["noun"]]


def _counted(text: str, book: _Book) -> list[str]:
    """“My two smallest” and “the top 3”."""
    for match in COUNTED.finditer(text):
        count, order = (match["a"], match["b"]) if match["a"] else (match["d"], match["c"])
        largest = order in GROUPS["largest"]
        if largest or order in GROUPS["smallest"]:
            number = int(count) if count.isdigit() else int(NUMBER_WORDS[count])
            if 1 < number <= len(book.names):
                return book.ordered(largest)[:number]
    return []


def _held(p: "Planner", words: Sequence[str], raw: str, book: _Book) -> tuple[Basis, list[str]]:
    """Holdings that a name, a kind or a size settles."""
    # One without a price is still the one they mean, and the sum itself says why it can't be done.
    if named := list(p._named(tuple(words), raw)):
        return "named", named
    if (kind := _kind_named(words)) and (of_kind := _of_kinds(book.names, {kind})):
        return "kind", of_kind
    if counted := _counted(" ".join(words) if not raw else _plain(raw), book):
        return "size", counted
    return "unknown", []


def _absent(words: Sequence[str], recorded: Sequence[str]) -> str | None:
    """
    Something with a known name that isn't in this book, such as silver or Infosys. A holding
    without a price is recorded, so it isn't missing.
    """
    spoken = set(words)
    if spoken & {one for item in recorded for one in short_name(item).lower().split()}:
        return None
    for name in verified_names().values():
        first = name.lower().split()[0]
        if not name.lower().startswith("sample") and len(first) > 3 and first in spoken:
            return name
    kind = _kind_named(words)
    return kind if kind and not set(kind.split()) & {"funds", "shares"} else None


def subject_of(p: "Planner", question: str | None = None) -> Subject | None:
    """What a question's change applies to. ``None`` when the words leave it to the conversation."""
    if p.toolbox.empty:
        return None
    raw = question or p.question
    text, book = _plain(raw), _Book(p._investments())
    if not book.names:
        return None
    if left_out := EXCEPT.search(text):
        words = re.findall(r"[a-z]+", left_out[1])
        _, spared = _held(p, words, left_out[1], book)
        rest = [item for item in book.names if item not in spared]
        if spared and rest:
            return Subject("rest", tuple(rest), left_out[0])
        if CASH.lower() in words and len(words) <= 3:
            return Subject("every", tuple(book.names), left_out[0])
        return Subject("unknown", phrase=left_out[0].strip())
    phrase, portion = _phrase(raw), _portion(text)
    said = p.u.words if question is None else understand(raw).words
    basis, found = _held(p, said, raw, book)
    if found:
        return Subject(basis, tuple(found), phrase, portion)
    spoken = [one for one in re.findall(r"[a-z]+", phrase) if one not in FILLER | _ASIDE]
    telling = [
        one
        for one in spoken
        if one not in _PART | _MOVES | GROUPS["holding"] | GROUPS["every"] | GROUPS["cash"]
        and one not in GROUPS["largest"] | GROUPS["smallest"] | GROUPS["that"]
        and one not in NUMBER_WORDS
    ]
    if missing := _absent(said, [row["instrument"] for row in p._investments()]):
        return Subject("unknown", phrase=phrase, missing=missing)
    ranked = set(spoken) & (GROUPS["largest"] | GROUPS["smallest"])
    if portion is not None and not telling:
        if ranked:
            largest = bool(ranked & GROUPS["largest"])
            return Subject("size", (book.ordered(largest)[0],), phrase, portion)
        return Subject("unknown", phrase=phrase or text, portion=portion)
    if ranked:
        return None
    if not telling:
        if {"price", "prices"} & set(phrase.split()):
            return Subject("every", tuple(book.names), phrase)
        shares = _of_kinds(book.names, {_ISSUED}) if set(spoken) & SHARES else []
        # “The shares part” is a kind. “My shares” is everything they hold.
        if shares and set(spoken) & _PART and len(shares) < len(book.names):
            return Subject("kind", tuple(shares), phrase, portion)
        return None
    return _described(telling, phrase, portion, book)


def _described(
    telling: Sequence[str], phrase: str, portion: Decimal | None, book: _Book
) -> Subject:
    """A holding that would fit someone's own description. This is always a guess."""
    likely = _of_kinds(book.names, _kind_like(telling))
    if likely and len(likely) < max(len(book.names), 2):
        return Subject("described", tuple(likely), phrase, portion)
    leaning = _leaning(telling)
    swings = {item: KINDS[kind].swing for item in book.names if (kind := kind_of(item))}
    if leaning and len(set(swings.values())) > 1:
        edge = (max if leaning == "risky" else min)(swings.values())
        fits = [item for item, swing in swings.items() if swing == edge]
        why = f"prices of its kind usually move {'most' if leaning == 'risky' else 'least'}"
        return Subject("described", tuple(fits), phrase, portion, why=why)
    return Subject("unknown", phrase=phrase, portion=portion)


AGREEING = frozenset("yes yeah yep yup correct exactly right sure that one it is thats".split())


# Saying it ------------------------------------------------------------------------------


def _shares(p: "Planner", instruments: Sequence[str]) -> tuple[Decimal, Decimal]:
    """Their part of the recorded total, and of the investments alone."""
    rows = p._investments()
    worth = {row["instrument"]: decimal(row["value"] or "0") for row in rows}
    chosen = sum((worth.get(item, Decimal(0)) for item in instruments), Decimal(0))
    total = decimal(p.toolbox.state["portfolio"]["equity"]["value"] or "0")
    invested = sum(worth.values(), Decimal(0))
    return (
        chosen / total * 100 if total else Decimal(0),
        chosen / invested * 100 if invested else Decimal(0),
    )


_CALLED = {Decimal(50): "half", Decimal("33.33"): "a third", Decimal(25): "a quarter"}
_CALLED |= {Decimal(20): "a fifth", Decimal(10): "a tenth"}
_NEAR = 8


def called(portion: Decimal) -> str:
    return _CALLED.get(portion, pct(portion))


def mismatch(p: "Planner", subject: Subject) -> str | None:
    """“It is 76.6% of your total, though, not half.” Said when the records disagree."""
    if subject.portion is None or not subject.instruments:
        return None
    of_total, of_invested = _shares(p, subject.instruments)
    if min(abs(of_total - subject.portion), abs(of_invested - subject.portion)) <= _NEAR:
        return None
    one = len(subject.instruments) == 1
    return (
        f"{'That' if one else 'Together those'} {'is' if one else 'are'} "
        f"{pct(of_total.quantize(Decimal('0.01')))} of your total, though, not "
        f"{called(subject.portion)}."
    )


def _a(size: str) -> str:
    return f"{'an' if re.match(r'8|1[18](?!\d)', size) else 'a'} {size}"


def confirmed(p: "Planner") -> Reply | None:
    """“Yes” to “did you mean that?” settles the guess."""
    focus, scenario = p.focus, p.scenario
    if focus is None or focus.awaiting != "holding" or scenario is None or scenario.kind != "price":
        return None
    if list(scenario.moves) != focus.instruments or not p.u.words:
        return None  # it asked which one, so “yes” names nothing
    if not p.u.unexplained(AGREEING) and set(p.u.words) & AGREEING:
        cases = [dict.fromkeys(focus.instruments, Decimal(one)) for one in focus.percents]
        return p._price(cases)
    return None


def _names(instruments: Sequence[str]) -> str:
    return listed([short_name(item) for item in instruments])


def _others(p: "Planner", percents: Sequence[Decimal], taken: Sequence[str]) -> list[Any]:
    """The same change for each other reading, ready to press."""
    fall = percents[0] < 0
    size, verb = percent_text(abs(percents[0])), "fell" if fall else "rose"
    names = _Book(p._investments()).names
    single = [item for item in names if [item] != list(taken)][:3]
    chips = [
        chip(short_name(item), f"What if {short_name(item)} {verb} by {size}%?") for item in single
    ]
    if len(names) > 1 and set(taken) != set(names):
        chips.append(chip("All of them", f"What if all my investments {verb} by {size}%?"))
    return chips[:4]


def supposing(p: "Planner", subject: Subject, percents: Sequence[Decimal]) -> Reply:
    """The result if the guess is right, said as a guess, with the question that settles it."""
    cases = [dict.fromkeys(subject.instruments, percent) for percent in percents[:2]]
    reply = p._price(cases)
    card = p.toolbox.cards[-1]
    assert card.kind == "price_move"
    names, phrase = _names(subject.instruments), subject.phrase or "that"
    ends = " or ".join(inr(case.total_after) for case in card.cases)
    first = card.cases[0]
    moved = " or ".join(f"{pct(abs(percent))}" for percent in percents[:2])
    fell = percents[0] < 0
    told = (
        f"If by “{phrase}” you mean {names}, {_a(moved)} {'fall' if fell else 'rise'} would bring "
        f"your total to {ends}"
    )
    change = decimal(first.change_pct or "0")
    told += f", {'down' if change < 0 else 'up'} {pct(abs(change))}." if len(cases) == 1 else "."
    reason = f" I picked it because {subject.why}." if subject.why else ""
    conflict = mismatch(p, subject)
    ask = "Did you mean that, or something else?"
    reply.blocks = [
        block("computed_result", told),
        block("unknown", " ".join(part for part in (conflict, ask + reason) if part)),
        *[item for item in reply.blocks if "isn’t a forecast" in item.text],
    ]
    if not any("isn’t a forecast" in item.text for item in reply.blocks):
        dates = [row.as_of for row in first.rows if row.instrument != CASH and row.as_of]
        if dates:
            basis = f"This uses prices from {long_date(max(dates))} and isn’t a forecast."
            reply.blocks.append(block("scenario_assumption", basis))
    assert reply.focus is not None
    reply.focus = reply.focus.model_copy(
        update={"awaiting": "holding", "percents": [percent_text(one) for one in percents[:2]]}
    )
    return replace(reply, guessed=True, suggestions=_others(p, percents, subject.instruments))


def which(p: "Planner", subject: Subject, percents: Sequence[Decimal]) -> Reply:
    """Ask, saying what couldn't be matched and what there is to choose from."""
    rows = _Book(p._investments())
    held = [
        f"{short_name(row['instrument'])} ({pct(decimal(row['share_pct']))})"
        for row in rows.rows
        if row["share_pct"] is not None
    ][:4]
    if subject.missing:
        kind = "any " if subject.missing in KINDS else ""
        told = f"You haven’t recorded {kind}{subject.missing}. Which of yours should move?"
    elif subject.portion is not None:
        told = f"Which {called(subject.portion).removeprefix('a ')} do you mean?"
        if held:
            told += f" By share of your total you have {listed(held)}."
    else:
        told = f"I’m not sure what you mean by “{subject.phrase}”."
        if held:
            told += f" You have {listed(held)}."
    return Reply(
        "price",
        [block("unknown", told)],
        clarifying=True,
        focus=Focus(
            kind="price",
            instruments=rows.names[:20],
            percents=[percent_text(one) for one in percents[:2]],
            awaiting="holding",
        ),
        suggestions=_others(p, percents, ()),
    )
