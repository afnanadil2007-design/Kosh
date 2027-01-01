"""Match unfamiliar wording to a question Kosh is known to answer.

The planner's frames read grammar and quantities. This is the fallback for what they miss. The
question is compared by meaning with the phrases in ``phrases.toml``, and its own amounts, dates
and holdings are carried over. A clear match is answered, and the reply says how the question was
read. A weaker one is only offered. Nothing here calculates anything or opens a page by itself.
"""

import math
import re
import tomllib
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Literal, TypedDict

from kosh.agent.meaning import Vector, closeness, meaning, unit

Kind = Literal["percent", "amount", "date", "holding"]
SLOT = re.compile(r"\{(percent|amount|date|holding)\}")
# What a value is called while sentences are compared, so only its kind matters.
STAND_IN: dict[Kind, str] = {
    "percent": "percent",
    "amount": "rupees",
    "date": "december",
    "holding": "investment",
}
# Set by leaving each phrase out and matching it to the rest: 47% were answered, 79% of those as
# the right question, and the right one was among the best three 86% of the time.
# A lower bar answers more of those phrases as accurately, but it also claims questions that have
# nothing to do with Kosh: “should I take a home loan” opened Overview.
ACCEPT, LEAD, OFFER = 0.40, 0.06, 0.25


class Known(TypedDict):
    ask: str
    like: list[str]
    when: str


@dataclass(frozen=True)
class Phrase:
    ask: str
    when: str
    slots: frozenset[str]
    vector: Vector


@dataclass(frozen=True)
class Asked:
    """A question split into its plain words and the values it names."""

    words: tuple[str, ...]
    slots: dict[Kind, str]
    going: bool = False
    placing: bool = False
    following: bool = False
    rising: bool = False


@dataclass(frozen=True)
class Closest:
    asked: str | None  # clear enough to answer
    offers: tuple[str, ...]


def _phrase_words(text: str) -> tuple[str, ...]:
    plain = SLOT.sub(lambda m: STAND_IN[m[1]], text.lower())  # type: ignore[index]
    return tuple(re.findall(r"[a-z]+", plain.replace("{moved}", "fell")))


@cache
def known() -> tuple[Known, ...]:
    rows = tomllib.loads(Path(__file__).with_name("phrases.toml").read_text())["known"]
    return tuple(Known(ask=r["ask"], like=r["like"], when=r.get("when", "")) for r in rows)


class Bank:
    """Every known phrase as a direction, measured from the middle of them all."""

    def __init__(self) -> None:
        rows = [
            (row, text)
            for row in known()
            for text in ([row["ask"]] if row["ask"] else []) + row["like"]
        ]
        spoken = [_phrase_words(text) for _, text in rows]
        self.seen = Counter(word for words in spoken for word in set(words))
        self.count = len(rows)
        raw = [meaning(words, self.rarity) for words in spoken]
        self.middle: Vector = tuple(sum(column) / len(raw) for column in zip(*raw, strict=True))
        self.phrases = [
            Phrase(row["ask"], row["when"], frozenset(SLOT.findall(text)), self._centred(vector))
            for (row, text), vector in zip(rows, raw, strict=True)
        ]

    def rarity(self, word: str) -> float:
        """Rare words say more about a question than “what” or “my”."""
        return math.log(1 + self.count / max(self.seen[word], 1))

    def _centred(self, vector: Vector) -> Vector:
        return unit(a - b for a, b in zip(vector, self.middle, strict=True))

    def place(self, words: Iterable[str]) -> Vector | None:
        vector = meaning(words, self.rarity)
        return self._centred(vector) if any(vector) else None


@cache
def bank() -> Bank:
    return Bank()


def _fits(phrase: Phrase, asked: Asked) -> bool:
    allowed = {"": True, "go": asked.going, "after": asked.following}
    if not (allowed | {"where": asked.placing and asked.following})[phrase.when]:
        return False
    needed = set(SLOT.findall(phrase.ask))
    values = set(asked.slots) - {"holding"}
    # Every value must be used, or the answer would quietly ignore part of the question.
    return needed <= set(asked.slots) and values <= needed


def _filled(ask: str, asked: Asked) -> str:
    text = SLOT.sub(lambda m: asked.slots[m[1]], ask)  # type: ignore[index]
    return text.replace("{moved}", "rose" if asked.rising else "fell")


def closest(asked: Asked) -> Closest:
    vector = bank().place(asked.words)
    if vector is None:
        return Closest(None, ())
    near: dict[str, list[float]] = {}
    for phrase in bank().phrases:
        if _fits(phrase, asked):
            near.setdefault(phrase.ask, []).append(closeness(vector, phrase.vector))
    # Three phrases agreeing is better evidence than one lucky match.
    score = {ask: sum(sorted(found)[-3:]) / 3 for ask, found in near.items()}
    ranked = sorted(score, key=lambda ask: -score[ask])
    if not ranked or not ranked[0]:
        return Closest(None, ())
    lead = score[ranked[0]] - (score[ranked[1]] if len(ranked) > 1 else 0)
    clear = score[ranked[0]] >= ACCEPT and lead >= LEAD
    offers = [_filled(ask, asked) for ask in ranked[:3] if ask and score[ask] >= OFFER]
    return Closest(_filled(ranked[0], asked) if clear else None, tuple(offers))
