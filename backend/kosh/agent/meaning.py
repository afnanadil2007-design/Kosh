"""Turn a sentence into numbers so that similar meanings land close together.

A fixed table gives each word piece 128 numbers. A sentence is a weighted average of its words, and
two sentences are compared by the angle between them. This is a lookup and some multiplication:
there is no model running, nothing is learned here and nothing leaves the computer. The table comes
from minishlab/potion-base-4M (MIT); ``scripts/word_vectors.py`` rebuilds it.
"""

import math
from array import array
from collections.abc import Callable, Iterable
from functools import cache
from pathlib import Path

SIZE = 128
Vector = tuple[float, ...]


@cache
def _table() -> tuple[dict[str, int], array[float], memoryview]:
    here = Path(__file__).parent
    pieces = {p: i for i, p in enumerate((here / "words.txt").read_text().splitlines())}
    raw = (here / "words.bin").read_bytes()
    scales = array("f", raw[: 4 * len(pieces)])
    return pieces, scales, memoryview(raw)[4 * len(pieces) :].cast("b")


def _pieces(word: str) -> list[int]:
    """The longest known pieces that make up a word, or nothing when one is unknown."""
    known, found, start = _table()[0], [], 0
    while start < len(word):
        for end in range(len(word), start, -1):
            piece = ("##" if start else "") + word[start:end]
            if piece in known:
                found.append(known[piece])
                start = end
                break
        else:
            return []
    return found


def unit(values: Iterable[float]) -> Vector:
    row = tuple(values)
    length = math.sqrt(sum(value * value for value in row))
    return tuple(value / length for value in row) if length else row


@cache
def word(text: str) -> Vector:
    """The direction of one word. An unknown word points nowhere: all zeros."""
    _, scales, numbers = _table()
    total = [0.0] * SIZE
    for row in _pieces(text):
        for i, value in enumerate(numbers[row * SIZE : (row + 1) * SIZE]):
            total[i] += value * scales[row]
    return unit(total)


def meaning(words: Iterable[str], weight: Callable[[str], float]) -> Vector:
    """The weighted average of the words, before it is scaled to length one."""
    total = [0.0] * SIZE
    for text in words:
        share = weight(text)
        for i, value in enumerate(word(text)):
            total[i] += value * share
    return unit(total)


def _middle(words: str) -> Vector:
    return unit(map(sum, zip(*(word(one) for one in words.split()), strict=True)))


@cache
def _ways() -> tuple[Vector, Vector]:
    return (
        _middle("rise increase gain climb grow raise up"),
        _middle("fall drop decrease decline lose shrink reduce down"),
    )


@cache
def heading(verb: str) -> int:
    """1 for a word like “soared”, -1 for one like “shrank”, and 0 when it says neither."""
    up, down = (closeness(word(verb), way) for way in _ways())
    return 0 if max(up, down) < 0.14 or abs(up - down) < 0.14 else (1 if up > down else -1)


def closeness(left: Vector, right: Vector) -> float:
    return math.sumprod(left, right)
