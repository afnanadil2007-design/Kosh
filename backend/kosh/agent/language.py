"""Read one short request: correct typos, then take out percentages, dates and amounts.

This is a closed vocabulary, not a list of sentences. Words it does not know stay as they are, and
nothing is inferred that the person did not write.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from functools import cached_property, lru_cache
from pathlib import Path

from kosh.agent.meaning import heading
from kosh.agent.registry import WORDS
from kosh.common import DomainError, add_months, day

GROUPS: dict[str, frozenset[str]] = {
    name: frozenset(words.split())
    for name, words in {
        "ask": "what whats which how when who",
        "go": "take bring go goto open switch navigate jump head visit launch return",
        "see": "show see view display look",
        "back": "back previous",
        "where": "where highlight point locate",
        "explain": "explain explaining describe understand understood mean means meaning confused "
        "confusing unclear define definition",
        "example": "example examples illustrate illustration instance",
        "simple": "simpler simple simply easier easy clearer plain plainly basic shorter",
        "both": "both",
        "fall": "fall falls fell falling fallen drop drops dropped dropping lose loses losing lost "
        "decline declines declined crash crashes crashed dip dips dipped sink sinks plunge plunges "
        "plunged down decrease decreases decreased slump halve halves halved tank tanks tanked "
        "tanking "
        "slide slides slid shed sheds collapse collapses collapsed vanish vanishes vanished "
        "evaporate evaporates evaporated",
        "rise": "rise rises rose rising risen gain gains gained climb climbs climbed increase "
        "increases increased up grow grows grew rally double doubles doubled",
        "largest": "largest biggest highest most top greatest larger bigger higher",
        "smallest": "smallest least lowest smaller lesser fewest tiniest",
        "holding": "holding holdings investment investments position positions stock stocks share "
        "shares fund funds asset assets",
        "every": "everything all whole entire market portfolio",
        "cash": "cash",
        "undo": "undo reset clear remove discard revert dismiss",
        "result": "result results preview scenario simulation comparison calculation",
        "that": "that it this these those them",
        "why": "why how",
        "order": "buy buying sell selling sold purchase trade trading order execute liquidate",
        "read": "read summarise summarize summary access scan analyse analyze search tell know "
        "wrote written write writing say says contents entries pull points main recap takeaways "
        "themes",
        "monthly": "monthly month contribution contributions sip",
        "more": "more extra additional another add adds adding added",
        "less": "less fewer reduce cut",
        "instead": "instead",
        "date": "date deadline later earlier sooner",
        "rate": "return returns rate growth interest",
        "goal": "goal goals target plan",
        "yearly": "year yearly annual annually",
        "gaps": "missing incomplete complete gap gaps stale outdated accurate unpriced",
        "performance": "performed performing performance return returns returned "
        "profit profits gain gains "
        "made earned earning loss losses",
        "total": "total balance money cash net altogether overall invested",
        "worth": "worth value valued price quantity units own hold",
        "first": "first",
        "second": "second",
        "other": "other",
        "mix": "mix split weight weights weighting allocation allocate allocated spread",
        "save": "save apply keep approve confirm",
        "test": "strategy strategies test tests tested testing backtest backtests rule rules "
        "trades traded simulated replay replayed studio",
        "cost": "cost costs costing fee fees charge charges charged commission commissions "
        "expensive slippage",
        "doubt": "trust trustworthy reliable believe prove proves proof proven guarantee "
        "guaranteed future predict prediction real really realistic lucky luck should recommend "
        "confident",
        "compare": "compare compared comparison versus beat beats beaten better best worse ahead "
        "behind win wins winning won outperform outperformed difference different differ",
    }.items()
}
FILLER = frozenset(
    "a an the my me i we you your please can could would will kosh to into in on at of for from "
    "over and then now just want need like id let lets page screen section tab view area here "
    "hmm nah nope nvm fine actually really maybe basically well anyway um uh lol bro yo dude cuz "
    "pls plz "
    "there again so is are was be do does did am im with hey hi ok okay right directly straight "
    "quickly quick by go get us our able help even kinda sorta like".split()
)
# Real English words close to the vocabulary, written by scripts/real_words.py. Correcting one of
# them would change what the person said.
REAL_WORDS = frozenset(Path(__file__).with_name("real_words.txt").read_text().split())
UNITS = dict(zip("one two three four five six seven eight nine".split(), range(1, 10), strict=True))
TENS = dict(
    zip(
        "twenty thirty forty fifty sixty seventy eighty ninety".split(),
        range(20, 100, 10),
        strict=True,
    )
)
NUMBER_WORDS = {**UNITS, "ten": 10, "twelve": 12, "fifteen": 15, **TENS, "hundred": 100}
MONTHS = {
    name: number
    for number, names in enumerate(
        (
            "january jan",
            "february feb",
            "march mar",
            "april apr",
            "may",
            "june jun",
            "july jul",
            "august aug",
            "september sept sep",
            "october oct",
            "november nov",
            "december dec",
        ),
        1,
    )
    for name in names.split()
}
SCALE = {
    "k": 1_000,
    "thousand": 1_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "lac": 100_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
    "cr": 10_000_000,
}
# “Down a quarter” is a size. “Last quarter” and “every quarter” are dates.
FRACTIONS = {
    "tenth": Decimal(10),
    "fifth": Decimal(20),
    "quarter": Decimal(25),
    "third": Decimal("33.33"),
}
FRACTION = re.compile(
    rf"(?<!once )\b(?P<left>to )?(?:by )?(?:a|one) (?P<part>{'|'.join(FRACTIONS)})\b"
    # “A tenth of its value” is a size. “A tenth of my portfolio” is which part of it.
    r"(?: of (?:its|their|the) (?:value|price|worth)\b|(?! (?:of|year|ago)\b))"
)
_NUMBER = r"\d+(?:,\d+)*(?:\.\d+)?"
_ONE = "(one|holding|investment|fund|position)"
_WAITING = (
    r"(?:wait|delay|postpone|push(?:ed|ing)? it|hold(?:ing)? off|"
    r"(?:put|push|move)(?:ing|ed)? (?:it|that|this|(?:my |the )?(?:goal|date|target|deadline)) "
    r"(?:off|back|out))(?:ed|ing|s)?"
)
_MONTH = "|".join(sorted(MONTHS, key=len, reverse=True))


def edits(left: str, right: str) -> int:
    """Edit distance where swapping two neighbouring letters counts once."""
    rows = [list(range(len(right) + 1))]
    for i, a in enumerate(left, 1):
        row = [i]
        for j, b in enumerate(right, 1):
            best = min(rows[-1][j] + 1, row[-1] + 1, rows[-1][j - 1] + (a != b))
            if i > 1 and j > 1 and a == right[j - 2] and left[i - 2] == b:
                best = min(best, rows[-2][j - 2] + 1)
            row.append(best)
        rows.append(row)
    return rows[-1][-1]


@lru_cache(maxsize=4096)
def correct(word: str, vocabulary: frozenset[str]) -> str:
    """
    The one vocabulary word this is a typo of, or the word itself. It is remembered, because one
    long question is read in many pieces and the same words come up in each.
    """
    if len(word) < 3 or word in vocabulary or word in REAL_WORDS or word in FILLER:
        return word
    if word.endswith("s") and word[:-1] in vocabulary:
        return word
    near: dict[int, list[str]] = {}
    for candidate in vocabulary:
        # Two slips are only believable in a long word that starts correctly.
        allowed = 2 if min(len(word), len(candidate)) >= 8 and candidate[0] == word[0] else 1
        if len(candidate) > 3 and abs(len(candidate) - len(word)) <= allowed:
            distance = edits(word, candidate)
            # Three letters are only enough to spot one that was left out.
            dropped = len(word) > 3 or (len(candidate) == 4 and candidate[0] == word[0])
            if distance <= allowed and dropped:
                near.setdefault(distance, []).append(candidate)
    if not near:
        return word
    closest = near[min(near)]
    if len(closest) > 1:
        closest = [c for c in closest if c[0] == word[0] and c[-1] == word[-1]]
    return closest[0] if len(closest) == 1 else word


_SPELL = r"(?:day|week|month|quarter|year|patch|run|time)"
_HAD = r"\b(?:ha[ds]|have|having) an? (?:really |very )?"
BAD_SPELL = re.compile(rf"{_HAD}(?:bad|rough|terrible|awful|poor) {_SPELL}\b")
GOOD_SPELL = re.compile(rf"{_HAD}(?:good|great|strong) {_SPELL}\b")
# “Knock 20% off it” and “worth 12% less” say which way without a word for falling. The size has
# been read out of the text by now.
TAKEN_OFF = re.compile(
    r"\b(?:knock|take|shave|chop|cut|wipe|lop|strip|slice)(?:s|ed|ped|d|n)?\s+(?:off|from)\b"
)
WORTH = re.compile(r"\b(?:worth|valued at)\s+(?:about |around |another )?(less|more)\b")
GONE = re.compile(r"\b(?:gone|wiped (?:out|off)|disappear(?:s|ed)?)\b")


def plainly_moved(text: str) -> str:
    """“Had a bad month” and “gone” as falling, for a question that gives a size."""
    text = TAKEN_OFF.sub("fell", text)
    text = WORTH.sub(lambda m: "fell" if m[1] == "less" else "rose", text)
    return GONE.sub("fell", GOOD_SPELL.sub("rose", BAD_SPELL.sub("fell", text)))


IMAGINED = frozenset("if say suppose supposing imagine pretend assume assuming when".split())


def _direction(text: str, known: frozenset[str]) -> str:
    """
    “Gold soared 20%” names no word for rising that Kosh lists, so the unknown words are compared by
    meaning. Only for an imagined change with a size, and the answer always says which way it went.
    """
    said = re.findall(r"[a-z]+", text)
    if not IMAGINED & set(said) or (GROUPS["fall"] | GROUPS["rise"]) & set(said):
        return text
    if {"was", "were", "had", "have", "be", "is", "in", "held", "kept"} & set(said):
        return text  # “cash was 30%” and “60% in gold” give a share and not a move
    ways = {heading(one) for one in said if one == "cut" or (len(one) > 3 and one not in known)}
    ways -= {0}
    return f"{text} {'rose' if ways == {1} else 'fell'}" if len(ways) == 1 else text


@dataclass(frozen=True)
class Utterance:
    text: str
    words: tuple[str, ...]
    percents: tuple[Decimal, ...] = ()
    amounts: tuple[Decimal, ...] = ()
    numbers: tuple[Decimal, ...] = ()
    date: str | None = None
    months: int | None = None
    # How long from now, as in “in 3 years”.
    within: int | None = None
    # A length of time with nothing said about where it starts, as in “what about 3 months”.
    lasting: int | None = None
    corrected: dict[str, str] = field(default_factory=dict)

    @cached_property
    def groups(self) -> frozenset[str]:
        present = set(self.words)
        return frozenset(name for name, words in GROUPS.items() if words & present)

    def has(self, *groups: str) -> bool:
        return all(group in self.groups for group in groups)

    def any(self, *groups: str) -> bool:
        return any(group in self.groups for group in groups)

    def said(self, *phrases: str) -> bool:
        """True when a whole phrase appears, on word boundaries."""
        spoken = f" {' '.join(self.words)} "
        return any(f" {phrase} " in spoken for phrase in phrases)

    def unexplained(self, *known: frozenset[str]) -> list[str]:
        """Words that are neither filler nor in the given sets."""
        allowed = FILLER.union(*known)
        return [word for word in self.words if word not in allowed]


@lru_cache(maxsize=16)
def _known(vocabulary: frozenset[str]) -> frozenset[str]:
    return WORDS.union(*GROUPS.values(), vocabulary)


def understand(question: str, vocabulary: frozenset[str] = frozenset()) -> Utterance:
    """Parse one question. ``vocabulary`` adds words for this book, such as holding names."""
    text = unicodedata.normalize("NFKC", question).lower()
    text = re.sub(r"\b(?:https?://|www\.)\S+", " ", text)
    text = re.sub(r"[’‘'`]", "", text).replace("₹", " inr ").replace("−", "-")
    text = re.sub(r"\brs\.?(?=\s*\d)|\brupees?\b", " inr ", text)
    text = re.sub(
        rf"\b({'|'.join(TENS)})[\s-]+({'|'.join(UNITS)})\b",
        lambda m: str(TENS[m[1]] + UNITS[m[2]]),
        text,
    )
    text = re.sub(
        rf"\b({'|'.join(NUMBER_WORDS)})(?=\s+(?:(?:more|extra|another|additional)\s+)?"
        r"(?:percent|per cent|years?|months?|payments?|instal?lments?|thousand|lakhs?|crores?)\b)",
        lambda m: str(NUMBER_WORDS[m[1]]),
        text,
    )
    text = re.sub(r"\ba (?=(?:year|month) (?:later|earlier|sooner|longer)\b)", "1 ", text)
    text = re.sub(r"\ba couple(?: of)? (?=(?:more )?(?:year|month)s?\b)", "2 ", text)
    text = re.sub(r"\b(?:a )?half (?:a )?year\b", "6 months", text)
    text = re.sub(r"\b(and|for|wait|waiting|about|if) a (?=(?:year|month)\b)", r"\1 1 ", text)
    text = re.sub(r"\bu (?=(?:see|do|know|tell|show|have|just|think)\b)", "you ", text)
    text = re.sub(r"\bper cent\b", "percent", text)
    # Said around a question, and never part of it.
    text = re.sub(
        r"\b(?:btw|by the way|tho|fyi|jk|lmao|l(?:ol)+|(?:ha){2,}h?|he(?:he)+)\b", " ", text
    )
    text = re.sub(r"\blike (?:im|i am) (?:five|5|a (?:child|kid|beginner))\b", "simply", text)
    # Worth nothing is a fall of everything.
    text = re.sub(
        r"\b(?:went|goes?|falls?|fell|drops?|dropped|crash(?:es|ed)?) to (?:zero|nothing|0)\b",
        "fell 100%",
        text,
    )
    # “The big one” and “the main fund” point at a size, not at a name.
    text = re.sub(rf"\b(?:big|main) {_ONE}\b", r"largest \1", text)
    text = re.sub(rf"\b(?:small|little|tiny) {_ONE}\b", r"smallest \1", text)
    percents: list[Decimal] = []
    amounts: list[Decimal] = []
    date: str | None = None
    months: int | None = None

    def take_percent(match: re.Match[str]) -> str:
        value = Decimal(match[2].replace(",", ""))
        percents.append(-value if match[1] == "-" else value)
        return " up " if match[1] == "+" else " "

    text = re.sub(
        rf"(?<!\w)([+-])?({_NUMBER})\s*(?:%|percent(?:age points?)?\b|pc\b)", take_percent, text
    )
    if not percents:
        lost = rf"\b(?:{'|'.join(GROUPS['fall'])}) (?:by |about |like |around )*half\b"
        if re.search(
            rf"\b(?:halves?|halved|by half|in half|(?:it|with) (?:at )?half$)\b|{lost}", text
        ):
            percents.append(Decimal(50))
        elif re.search(r"\bdoubl(?:e|es|ed)\b", text):
            percents.append(Decimal(100))
        elif part := FRACTION.search(text):
            size = FRACTIONS[part["part"]]
            percents.append(100 - size if part["left"] else size)  # “fell to a tenth”
            text = text[: part.start()] + " " + text[part.end() :]
    if percents:
        # “Had a bad month, say a tenth gone” is a fall. The month in it isn't a payment.
        text = plainly_moved(text)
        text = _direction(text, FILLER | WORDS.union(*GROUPS.values(), vocabulary))
    absolute = re.search(
        rf"\b(\d{{4}})-(\d{{2}})-(\d{{2}})\b|\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH})\s+(\d{{4}})\b|"
        rf"\b({_MONTH})\s+(\d{{4}})\b|\b(?:by|in|until|till|til|before|year)\s+(20\d{{2}})\b|"
        # “Move that to 2032” is a year. “Change it to 2050 a month” is money.
        r"\bto\s+(20[2-6]\d)\b(?!\s*(?:inr|a month|per month|each|every|monthly|[%,.]\d?))",
        text,
    )
    if absolute:
        try:
            if absolute[1]:
                date = day(absolute[0]).isoformat()
            elif absolute[4]:
                date = day(
                    f"{absolute[6]}-{MONTHS[absolute[5]]:02}-{int(absolute[4]):02}"
                ).isoformat()
            elif absolute[7]:
                first = f"{absolute[8]}-{MONTHS[absolute[7]]:02}-01"
                date = (day(add_months(first, 1)) - timedelta(days=1)).isoformat()
            else:
                date = f"{absolute[9] or absolute[10]}-12-31"
        except DomainError:
            date = None
        text = text[: absolute.start()] + " " + text[absolute.end() :]
    relative = re.search(
        r"\b(\d{1,2})\s+(year|month)s?\s+(later|longer|more|earlier|sooner)\b", text
    )
    if relative:
        months = int(relative[1]) * (12 if relative[2] == "year" else 1)
        months *= -1 if relative[3] in {"earlier", "sooner"} else 1
        text = text[: relative.start()] + " date " + text[relative.end() :]
    elif waited := re.search(
        r"\b(\d{1,2})\s+(?:more|extra|additional|further|another)\s+(year|month)s?\b|"
        rf"\b{_WAITING}\s+(?:for\s+|by\s+|it\s+|about\s+)*(?:another\s+)?(\d{{1,2}})\s+(year|month)s?\b",
        text,
    ):
        relative = waited
        months = int(waited[1] or waited[3]) * (12 if (waited[2] or waited[4]) == "year" else 1)
        text = text[: waited.start()] + " date " + text[waited.end() :]
    within: int | None = None
    span = re.search(
        r"\b(?:in|within|over|after)\s+(?:the\s+)?(?:next\s+)?(\d{1,2})\s+(year|month)s?\b", text
    )
    if span and not relative:
        within = int(span[1]) * (12 if span[2] == "year" else 1)
        text = text[: span.start()] + " date " + text[span.end() :]

    lasting: int | None = None
    if length := re.search(r"\b(\d{1,3})\s+(year|month)s?\b", text):
        # Never an amount of money: “three months” isn’t ₹3.
        lasting = int(length[1]) * (12 if length[2] == "year" else 1)
        text = text[: length.start(1)] + text[length.end(1) :]

    scales = "|".join(sorted(SCALE, key=len, reverse=True))

    def take_amount(match: re.Match[str]) -> str:
        parts = match.groupdict()
        number = parts.get("a") or parts.get("b") or parts.get("c") or "0"
        scale = parts.get("sa") or parts.get("sb")
        amounts.append(Decimal(number.replace(",", "")) * SCALE.get(scale or "", 1))
        return " "

    text = re.sub(
        rf"\binr\s*(?P<a>{_NUMBER})(?:\s*(?P<sa>{scales}))?\b|"
        rf"\b(?P<b>{_NUMBER})\s*(?P<sb>{scales})\b(?:\s+inr\b)?|\b(?P<c>{_NUMBER})\s+inr\b",
        take_amount,
        text,
    )
    text = re.sub(r"\b(?:in )?inr\b", " ", text)  # “in rupees”, with no amount beside it
    numbers = tuple(
        Decimal(n.replace(",", "")) for n in re.findall(rf"(?<![\w.]){_NUMBER}\b", text)
    )
    known = _known(vocabulary)
    corrected: dict[str, str] = {}
    words: list[str] = []
    for raw in re.findall(r"[a-z]+", text):
        word = correct(raw, known)
        if word != raw:
            corrected[raw] = word
        words.append(word)
    return Utterance(
        text=" ".join(words),
        words=tuple(words),
        percents=tuple(percents),
        amounts=tuple(amounts),
        numbers=numbers,
        date=date,
        months=months,
        within=within or None,
        lasting=lasting or None,
        corrected=corrected,
    )
