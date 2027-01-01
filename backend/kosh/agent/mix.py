"""Questions about splitting the total differently, such as “what if cash was 30%?”.

One rule covers every request: the shares a person names are kept exactly, and everything else
shrinks or grows in its recorded proportions to fill what is left.
"""

import re
from collections.abc import Callable
from decimal import ROUND_FLOOR, Decimal
from typing import Any

from kosh.agent.contracts import Depth, MixCard, MixRow
from kosh.agent.language import GROUPS, Utterance
from kosh.agent.wording import block, inr, pct
from kosh.assistant_runtime import AnswerBlock
from kosh.common import DomainError, decimal, listed
from kosh.instruments import short_name
from kosh.price_moves import CASH

# Fine enough that a balance nobody mentioned keeps its exact value.
STEP = Decimal("0.000001")
CENT = Decimal("0.01")
FULL = Decimal(100)
Shares = dict[str, Decimal]
Names = Callable[[str], list[str]]

PARTS = {
    "three quarters": "75",
    "two thirds": "66.67",
    "half": "50",
    "a third": "33.33",
    "a quarter": "25",
    "a fifth": "20",
    "a tenth": "10",
}
# “Is 10% in cash enough?” asks for an opinion, which a calculation can’t give.
JUDGING = frozenset("enough should too good bad safe risky right wise much ideal best".split())
EVEN = frozenset("evenly equally equal".split())
ASIDE = frozenset("what whats would if how look evenly it that about fifty half".split())
SPREAD = GROUPS["mix"] | EVEN | {"divide", "divided"}
_SHARE = r"(\d{1,3}(?:\.\d{1,2})?)\s*%"
_PLACED = re.compile(rf"{_SHARE}\s*(?:of\s+(?:it|my|the|everything|all)\b.*?)?(?:in|into|to|as)\b")
_RESIZED = re.compile(
    rf"\b(?:increase|raise|reduce|cut|lower|bring|take|set|change)\b.*\bto {_SHARE}"
)
_MOVED = re.compile(
    r"\b(?:move|moved|moving|shift|shifted|switch|switched|transfer)\b\s+(.*?)\s*"
    r"\b(from|of)\b\s+(.*?)\s+\b(?:to|into|in)\b\s+(.*)"
)
_REST = re.compile(r"\b(?:the )?(?:rest|remainder|remaining)\b")


def plain(question: str) -> str:
    """The question with every share written as a percentage."""
    text = re.sub(r"\b(?:50[\s/-]+50|fifty[\s-]+fifty|half and half)\b", "evenly", question.lower())
    all_of_it = r"\b(?:everything|all (?:of )?(?:it|my money)|the lot)(?= (?:in|into|to)\b)"
    text = re.sub(all_of_it, "100%", text)
    text = re.sub(r"\s*(?:per ?cent(?:age points?)?|percentage points?)\b", "%", text)
    text = re.sub(r"\b(half|third|quarter|all)(?= (?:my|the)\b)", r"\1 of", text)
    whole = r"(?: of (?:my |the )?(?:money|portfolio|total|everything|it))?"
    for words, value in PARTS.items():
        text = re.sub(rf"\b{words}\b{whole}(?=\s+(?:in|into)\b|\s*$)", f"{value}%", text)
    return text


def _round(values: Shares, total: Decimal) -> Shares:
    """Six decimals each, adding up to the total exactly. The largest remainders round up."""
    down = {key: value.quantize(STEP, rounding=ROUND_FLOOR) for key, value in values.items()}
    spare = int((total - sum(down.values(), Decimal(0))) / STEP)
    for key in sorted(values, key=lambda key: (down[key] - values[key], key))[:spare]:
        down[key] += STEP
    return down


def recorded(state: dict[str, Any]) -> Shares:
    """What each balance is of the total now. Needs a price for everything, and known cash."""
    rows = state["allocation"]
    if state["portfolio"]["equity"]["value"] is None:
        raise DomainError(
            "A mix compares shares of one total, so every holding needs a price and your cash "
            "needs a recorded balance. Sources shows what is missing."
        )
    total = decimal(state["portfolio"]["equity"]["value"])
    return _round({r["instrument"]: decimal(r["value"]) / total * 100 for r in rows}, FULL)


def refill(named: Shares, base: Shares) -> Shares:
    """The named shares as they are, and the others in proportion to ``base``."""
    used = sum(named.values(), Decimal(0))
    if used > FULL:
        raise DomainError(
            f"Those shares add up to {pct(used)}. Together they can be 100% at the most."
        )
    others = {key: value for key, value in base.items() if key not in named}
    held = sum(others.values(), Decimal(0))
    if used < FULL and not held:
        raise DomainError(f"Those shares add up to {pct(used)}. The rest needs somewhere to go.")
    left = FULL - used
    filled = _round({k: v / held * left for k, v in others.items()}, left) if held else others
    return {key: named.get(key, filled.get(key, Decimal(0))) for key in base}


def about(u: Utterance, question: str, names: Names, *, ongoing: bool) -> bool:
    """Whether a percentage here is a share of the total and not a price move."""
    if (
        u.any("order", "goal", "monthly", "yearly", "rate")
        or JUDGING & set(u.words)
        or len(u.amounts) > 1
    ):
        return False
    text = plain(question)
    if "evenly" in text and u.unexplained(ASIDE) == []:
        return True
    if u.amounts:
        return bool(_MOVED.search(text) and names(text))
    if _RESIZED.search(text) and names(text):
        return True
    if u.any("fall", "rise"):
        return False
    if _MOVED.search(text) and names(text):
        return True
    if (
        re.search(r"\b100% (?:in|into|to)\b", text)
        and len(names(text)) == 1
        and ({"put", "had", "was", "were", "held"} & set(u.words))
    ):
        return True
    if set(u.words) & SPREAD and (u.percents or set(u.words) & EVEN or u.has("mix", "compare")):
        return True
    if not re.search(_SHARE, text):
        return False
    named = names(text)
    return (
        ongoing
        or CASH in named
        or bool(named and (_PLACED.search(text) or re.search(r"\b(?:was|were|made up)\b", text)))
    )


def _shifted(
    match: re.Match[str], now: Shares, names: Names, rupees: Decimal | None
) -> Shares | None:
    """“Move 10% from cash into gold” in points of the total, or “half of” one holding.

    ``rupees`` is an amount to move, already as a share of the total.
    """
    size, word, source, target = match.groups()
    taken, given = names(source), names(target)
    if len(taken) != 1 or len(given) != 1 or taken == given:
        return None
    have = now[taken[0]]
    share = re.search(_SHARE, size)
    if rupees is not None:
        points = rupees.quantize(STEP)
    elif re.search(r"\bhalf\b", size):
        points = (have / 2).quantize(STEP, rounding=ROUND_FLOOR)
    elif share:
        points = Decimal(share[1])
        if word == "of":
            points = (have * points / 100).quantize(STEP, rounding=ROUND_FLOOR)
    elif re.search(r"\b(?:all|everything)\b", size) or not size:
        points = have
    else:
        return None
    if points > have:
        raise DomainError(
            f"{short_name(taken[0])} is {pct(have.quantize(CENT))} of your total, so "
            f"{pct(points.quantize(CENT))} can’t come "
            "out of it."
        )
    return now | {taken[0]: have - points, given[0]: now[given[0]] + points}


def read(
    question: str,
    now: Shares,
    names: Names,
    *,
    earlier: Shares,
    pointed: list[str],
    rupees: Decimal | None,
) -> tuple[Shares, list[str]] | None:
    """The mix a person describes and the holdings they named, or None without enough to go on.

    ``earlier`` holds shares fixed by the question before. ``pointed`` is what “it” means.
    """
    text = plain(question)
    if moved := _MOVED.search(text):
        found = _shifted(moved, now, names, rupees)
        return (found, [key for key in now if found[key] != now[key]]) if found else None
    if EVEN & set(re.findall(r"[a-z]+", text)) and not re.search(_SHARE, text):
        invested = [key for key in now if key != CASH]
        left = sum((now[key] for key in invested), Decimal(0))
        return now | _round({key: left / len(invested) for key in invested}, left), invested
    named: Shares = {}
    rest: list[str] = []
    # “60% in equity 40% gold” has no word between its parts, but each starts with its share.
    joined = r",|;|\band\b|\bwith\b|\bwhile\b"
    if len(re.findall(_SHARE, text)) > 1 and re.search(rf"{_SHARE}(?: \w+){{1,4}} {_SHARE}", text):
        joined += r"|(?=\b\d{1,3}(?:\.\d{1,2})?\s*%)"
    for part in re.split(joined, text):
        shares, holding = re.findall(_SHARE, part), names(part)
        if _REST.search(part):
            rest = holding
        elif len(shares) == 1 and len(holding) == 1:
            named[holding[0]] = Decimal(shares[0])
    if not named:
        shares, holding = re.findall(_SHARE, text), names(text) or pointed
        if len(shares) != 1 or len(holding) != 1:
            return None
        named[holding[0]] = Decimal(shares[0])
    if len(rest) == 1 and rest[0] not in named:
        used = sum(named.values(), Decimal(0))
        named[rest[0]] = max(Decimal(0), FULL - used)
        now = {key: Decimal(0) for key in now}
    kept = {key: value for key, value in earlier.items() if key not in named}
    return refill(kept | named, now), list(kept | named)


def mix_blocks(card: MixCard, named: list[str], depth: Depth) -> list[AnswerBlock]:
    changed = [row for row in card.rows if row.change != "0.00"]
    if not changed:
        return [block("computed_result", "That is the mix you have now.")]
    chosen = [row for row in changed if row.instrument in named] or changed
    if depth == "simple":
        first = chosen[0]
        text = (
            f"You would have {inr(first.after)} in {_said(first.name)}. Now you have "
            f"{inr(first.before)}."
        )
    else:
        text = _sentence(listed([_change(row) for row in chosen[:4]]) + ".")
        rest = [row for row in changed if row not in chosen]
        if len(rest) == 1:
            text += " " + _sentence(f"{_change(rest[0])}, because it takes the rest.")
        elif rest:
            shown = listed([f"{_said(row.name)} {inr(row.after)}" for row in rest[:4]])
            more = " and so on" if len(rest) > 4 else ""
            text += f" The rest keeps its proportions: {shown}{more}."
    return [
        block("computed_result", text),
        block(
            "scenario_assumption",
            f"Your total stays at {inr(card.total)}. Really changing the mix would cost something, "
            "and perhaps tax, which isn’t counted here.",
        ),
    ]


def _sentence(text: str) -> str:
    return text[0].upper() + text[1:]


def _said(name: str) -> str:
    return "cash" if name == CASH else name


def _change(row: MixRow) -> str:
    return f"{_said(row.name)} would go from {inr(row.before)} to {inr(row.after)}"


def working(card: MixCard, named: list[str]) -> str:
    row = next((r for r in card.rows if r.instrument in named), card.rows[0])
    return (
        f"{pct(row.after_pct)} of {inr(card.total)} is {inr(row.after)}. It is "
        f"{pct(row.before_pct)} now, which is {inr(row.before)}. Whatever you didn’t name shares "
        "what is left, in the same proportions as today."
    )
