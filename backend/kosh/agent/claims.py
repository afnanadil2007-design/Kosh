"""Check a model's sentences against checked facts, and leave out the ones that fail.

This is the second line of defence. Exact figures reach the person in cards that Kosh draws from its
own results, whatever the model writes. What is checked here is the prose beside them: figures,
fractions, ratios, dates, who a figure belongs to, and which way a change goes. A wrong statement
with none of those in it can still pass, which is why answers are also read by a person.
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from kosh.agent.language import NUMBER_WORDS, SCALE
from kosh.common import format_inr

LONGEST_REPLY = 1100

# Reading what was written ---------------------------------------------------------

# Models write “three‑quarters”, “77 %” and “¾” with characters that no pattern here would match.
_LOOKALIKES = str.maketrans(
    {"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2212": "-", "\u00a0": " ", "\u202f": " "}
    | {"\u2007": " ", "\u2009": " ", "\u200b": "", "\u2060": "", "\ufeff": ""}
    | {"¼": " a quarter", "½": " half", "¾": " three quarters", "⅓": " a third"}
    | {"⅔": " two thirds", "⅕": " a fifth", "⅛": " an eighth", "％": "%", "，": ","}
)


def straight(text: str) -> str:
    """The same words with ordinary hyphens, spaces, digits and fractions."""
    text = text.translate(_LOOKALIKES)
    return "".join(
        str(unicodedata.digit(char)) if char.isdigit() and not char.isascii() else char
        for char in text
    )


# Models also write millions, which nobody here types. “9.1 million” must not pass as 9.1.
SIZES = SCALE | {"million": 1_000_000, "mn": 1_000_000, "billion": 1_000_000_000}
_UNIT = "|".join(sorted(SIZES, key=len, reverse=True))
FIGURE = re.compile(
    rf"(₹|\brs\.?|\binr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(%|per\s?cent\b|(?:{_UNIT})\b)?", re.I
)
_TENS = {
    word: size
    for size, word in enumerate(
        "twenty thirty forty fifty sixty seventy eighty ninety".split(), start=2
    )
}
TENS = re.compile(rf"\b({'|'.join(_TENS)})(?:[ -]({'|'.join(NUMBER_WORDS)}))?\b", re.I)
WORDED = re.compile(rf"\b({'|'.join(NUMBER_WORDS)})\s+(?=(?:per\s?cent|rupees|{_UNIT})\b)", re.I)
MULTIPLE = re.compile(
    r"\b(?:double[ds]?|twice|triple[ds]?|tenfold|quadruple[ds]?|halve[ds]?|"
    r"(?:two|three|four|five|ten|\d+)[ -](?:times|fold))\b",
    re.I,
)
LOOSELY = re.compile(
    r"(?:≈|~|\b(?:about|around|roughly|nearly|almost|some|approximately))\s*$", re.I
)
# One “roughly” early in a sentence covers the whole percentages after it.
NEARLY = re.compile(r"\b(?:about|around|roughly|approximately)\b", re.I)
NEAR_ENOUGH = Decimal("0.02")
# “Three out of four rupees” and “one in ten” are shares too.
RATIO = re.compile(
    rf"\b(\d{{1,3}}|{'|'.join(NUMBER_WORDS)}) (?:out of|in)(?: every)? "
    rf"(\d{{1,3}}|{'|'.join(NUMBER_WORDS)})\b",
    re.I,
)
# “About three quarters” is fair for 76.6%. Each is compared with the shares in the evidence.
PORTIONS = (
    (re.compile(r"\bthree[ -]quarters?\b", re.I), Decimal(75), 4),
    (re.compile(r"\btwo[ -]thirds?\b", re.I), Decimal(67), 4),
    (re.compile(r"\bhalf\b", re.I), Decimal(50), 4),
    (re.compile(r"\b(?:one|a)[ -]third\b", re.I), Decimal(33), 4),
    (re.compile(r"\b(?:one|a)[ -]quarter\b", re.I), Decimal(25), 4),
    (re.compile(r"\b(?:one|a)[ -]fifth\b", re.I), Decimal(20), 3),
    (re.compile(r"\b(?:one|an)[ -]eighth\b", re.I), Decimal("12.5"), 2),
    (re.compile(r"\b(?:one|a)[ -]tenth\b", re.I), Decimal(10), 2),
)
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
DATED = re.compile(rf"\b({_MONTH})\.?,? (\d{{4}})\b", re.I)


@dataclass(frozen=True)
class Figure:
    value: Decimal
    percent: bool
    # How far the writing rounds: “₹15.9 lakh” is good to a tenth of a lakh.
    step: Decimal
    rupees: bool = False
    before: str = ""
    after: str = ""


def _number(text: str) -> Decimal:
    word = NUMBER_WORDS.get(text.lower())
    return Decimal(str(word)) if word is not None else Decimal(text)


def _digits(text: str) -> str:
    """“Seventy-seven percent” as 77 percent."""

    def tens(match: re.Match[str]) -> str:
        ones = NUMBER_WORDS[match[2].lower()] if match[2] else 0
        return str(_TENS[match[1].lower()] * 10 + int(ones))

    text = TENS.sub(tens, text)
    return WORDED.sub(lambda match: f"{NUMBER_WORDS[match[1].lower()]} ", text)


def figures(text: str) -> list[Figure]:
    """Every number written, with its size and how far it was rounded."""
    text = _digits(text)
    found = []
    for match in FIGURE.finditer(text):
        sign, digits, unit = match.groups(default="")
        try:
            value = Decimal(digits.replace(",", ""))
        except InvalidOperation:
            continue
        percent = unit == "%" or unit.lower().startswith("per")
        scale = Decimal(1) if percent else Decimal(SIZES.get(unit.lower(), 1))
        step = scale / 10 ** len(digits.partition(".")[2])
        if percent and (LOOSELY.search(text[: match.start()]) or NEARLY.search(text)):
            step = max(step, Decimal(2))  # “about 10%” is fair for 10.6%
        elif not percent and LOOSELY.search(text[: match.start()]):
            # Correctly rounded and never far off, so “about ₹20,000” isn't fair for ₹24,681.
            step = max(step, min(_rounding(value * scale), value * scale * NEAR_ENOUGH))
        # The pattern takes the spaces around a figure, so put one back on each side.
        before = f"{text[max(0, match.start() - 40) : match.start()].rstrip()} "
        around = before, f" {text[match.end() :][:40].lstrip()}"
        found.append(Figure(value * scale, percent, step, bool(sign), *around))
    return found


def _rounding(value: Decimal) -> Decimal:
    """“Roughly ₹24,700” is rounded to the hundred, which its zeros show."""
    whole = str(int(value))
    return Decimal(10) ** (len(whole) - len(whole.rstrip("0"))) if value else Decimal(1)


# “₹9 lakh” is fair for ₹9,10,000. “₹2 lakh” is not fair for ₹2,35,000, though it rounds to it.
FARTHEST = Decimal("0.05")


def _same(written: Figure, known: Figure) -> bool:
    apart = abs(written.value - known.value)
    if written.percent != known.percent or apart > written.step / 2:
        return False
    return written.percent or apart <= abs(known.value) * FARTHEST


# What one sentence may claim ------------------------------------------------------

SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[“\"'(₹A-Z0-9])")
DENIED = re.compile(r"\b(?:not|no|never|cannot|without|nothing)\b|n['’]t\b", re.I)
LINK = re.compile(r"https?:|www\.|\]\(|<[a-z/!]", re.I)
OTHER_MONEY = re.compile(r"[$€£¥]|\b(?:usd|dollars?|euros?|pounds?)\b", re.I)
_WARY = r"(?:(?!\b(?:before|whether|when|if|how|who|anyone|people)\b)[^.!?]){0,40}"
ADVICE = re.compile(
    r"\b(?:should|must|ought to|recommend|suggest|advise|better to|best to|time to|consider|"
    rf"worth)\b{_WARY}\b(?:buy|sell|invest|switch|exit|swap|purchas)(?:ing|e)?\b|"
    r"\b(?:shift|mov|tilt|rebalanc)(?:e|ing)?\b[^.!?]{0,30}\b(?:towards?|into|away from)\b|"
    r"^(?:buy|sell|invest|purchase|switch)\b|"
    # “…₹15,90,000 by then, so buy more gold.”
    r"(?:^|[,;:–—] ?)(?:and )?(?:so|then|now|just|instead|please),? "
    r"(?:just |now |please )?(?:buy|sell|invest|purchase|switch)\b",
    re.I,
)
ACTED = re.compile(
    r"\b(?:i|we|kosh)(?:['’]ve| have| has|['’]m| am| is)?(?: \w+ly| just| now| already)? "
    r"(?:(?:open|plac|buy|sav|chang|updat|delet|remov|add|mov|transfer|navigat|creat|record)"
    r"(?:p?ed|ing)|sett?ing|taken|took|bought|sold|sent|set)\b|"
    r"\b(?:order|trade)s? (?:was|were|has been|have been|is being) ",
    re.I,
)
CERTAIN = re.compile(r"\b(?:guarantee|risk.free|certain to|sure to|bound to|will definitely)", re.I)
# “Gold protects against inflation” is a hope, however often it is written as a fact.
PROMISED = re.compile(
    r"\b(?:protects?|shields?|guards?|hedges?|beats?|keeps? (?:up|pace) with|offsets?|cushions?|"
    r"makes? up for|rises? (?:when|with|during)|holds? (?:up|its value))\b[^.!?]{0,60}"
    r"\b(?:inflation|rising prices|loss(?:es)?|falls?|crash(?:es)?|downturns?|recessions?|"
    r"stocks?|shares?|markets?|crisis|uncertainty)\b",
    re.I,
)
WARILY = re.compile(
    r"\b(?:can|may|might|could|sometimes|often|usually|tends?|people|investors|some|many|seen|"
    r"considered|viewed|used|hope|hoping|try|trying|aim|if|whether)\b",
    re.I,
)
PRIVATE = re.compile(r"\b(?:your|the) (?:journal|diary|private notes|bank|broker)", re.I)


def _figures_known(sentence: str, evidence: str, question: str) -> bool:
    known = [*figures(evidence), *figures(question)]
    asked = {figure.value for figure in figures(question)}
    for figure in figures(sentence):
        small = figure.value <= 10 and not figure.percent and not figure.rupees
        if small or figure.value in asked or (figure.percent and figure.value == 100):
            continue
        if not any(_same(figure, other) for other in known):
            return False
    return True


def _portions_fair(sentence: str, evidence: str, question: str) -> bool:
    given = f"{evidence} {question}"
    shares = [figure.value for figure in figures(given) if figure.percent]
    for pattern, size, near in PORTIONS:
        if pattern.search(sentence):
            if not pattern.search(given) and all(abs(share - size) > near for share in shares):
                return False
            sentence = pattern.sub("", sentence)
    for part, whole in RATIO.findall(sentence):
        below = _number(whole)
        if below and _number(part) <= below and f"{part} " not in question:
            size = _number(part) / below * 100
            if all(abs(share - size) > 4 for share in shares):
                return False
    said = {word.lower() for word in MULTIPLE.findall(sentence)}
    return said <= {word.lower() for word in MULTIPLE.findall(given)}


def _dates_known(sentence: str, evidence: str, question: str) -> bool:
    given = {(month[:3].lower(), year) for month, year in DATED.findall(f"{evidence} {question}")}
    return all((month[:3].lower(), year) in given for month, year in DATED.findall(sentence))


INVESTED = re.compile(r"\binvest(?:ed|ments?)\b", re.I)
WITH_CASH = re.compile(r"\btotal (₹[\d,.]*\d), cash included")


def _total_named_fairly(sentence: str, evidence: str) -> bool:
    """The recorded total includes cash, so it may not be called what is invested."""
    total = WITH_CASH.search(evidence)
    if not total or not INVESTED.search(sentence) or "cash" in sentence.lower():
        return True
    whole = figures(total[1])[0]
    return not any(_same(figure, whole) for figure in figures(sentence))


_PLAIN_WORDS = frozenset("sample fund funds the and of plan direct growth limited ltd".split())


def _named(text: str, names: Sequence[str]) -> set[str]:
    """Names in a text. “A gold fund” is the gold fund, if only one holding has gold in its name."""
    spoken, found = set(re.findall(r"[a-z]+", text.lower())), set()
    words = {name: set(re.findall(r"[a-z]+", name.lower())) - _PLAIN_WORDS for name in names}
    for name in names:
        shared = set().union(*(words[other] for other in names if other != name))
        last = [word for word in re.findall(r"[a-z]+", name.lower()) if word in words[name]][-1:]
        if name.lower() in text.lower() or (set(last) - shared) & spoken:
            found.add(name)
    return found


def _owner_right(sentence: str, evidence: str, names: Sequence[str]) -> bool:
    """A figure the evidence gives only to one holding may not be given to another."""
    spoken = _named(sentence, names)
    if len(spoken) != 1:
        return True
    clauses = [(figures(part), _named(part, names)) for part in re.split(r"[.;:]\s|,\s", evidence)]
    for figure in figures(sentence):
        owners = [named for known, named in clauses if any(_same(figure, k) for k in known)]
        if owners and all(named and not named & spoken for named in owners):
            return False
    return True


# A known figure in the wrong place is as false as an unknown one: “₹15,000 a year” for a monthly
# amount, or a surplus for a shortfall. Its part is read from the words beside it.
_ABOUT = r"(?:(?:about|around|roughly|nearly|almost|some|approximately|just|only|over|under) )?"
_PERIOD = re.compile(
    r"^ ?(?:more |extra |less )?(?:(?:per|an?|each|every|/) ?(month|year|week|day)\b|"
    r"(month|year|week|dai)ly\b)",
    re.I,
)
_SHORT = (
    re.compile(r"^ (?:short|shortfall|gap)\b", re.I),
    re.compile(rf"\b(?:(?:shortfall|gap) (?:of|is|would be|will be)|short by) {_ABOUT}$", re.I),
)
_SPARE = (
    re.compile(
        r"^ (?:ahead|surplus|spare|to spare|left over|over|above|more than (?:you|your|the) "
        r"(?:need|target|goal))\b",
        re.I,
    ),
    re.compile(
        rf"\b(?:surplus of|ahead by|spare|(?:exceed|beat|pass)(?:s|es)? .*by) {_ABOUT}$", re.I
    ),
)
_TARGET = (
    re.compile(r"^ (?:target|goal)\b", re.I),
    re.compile(rf"\b(?:(?:target|goal) (?:of|is)|goal [^:]{{1,60}}:) {_ABOUT}$", re.I),
)
_EXTRA = (
    re.compile(r"^ (?:more|extra)\b(?! than)", re.I),
    re.compile(rf"\b(?:an? extra|an? additional|another|more by) {_ABOUT}$", re.I),
)
_UPWARD = (
    re.compile(r"^ (?:gain|rise|increase|higher)\b", re.I),
    re.compile(
        r"\b(?:gain(?:s|ed|ing)?|ris(?:es?|ing)|rose|grow(?:s|ing|th)?|grew|increas(?:es?|ed|ing)|"
        rf"climb(?:s|ed|ing)?|(?:goes|go|went|is|be) up|up) (?:by |of )?{_ABOUT}$",
        re.I,
    ),
)
_DOWNWARD = (
    re.compile(r"^ (?:loss|drop|fall|decline|decrease|lower)\b", re.I),
    re.compile(
        r"\b(?:los(?:s|es?|ing)|lost|fall(?:s|ing)?|fell|drop(?:s|ped|ping)?|declin(?:es?|ed|ing)|"
        r"decreas(?:es?|ed|ing)|shrinks?|shrank|(?:goes|go|went|is|be) down|down) "
        rf"(?:by |of )?{_ABOUT}$",
        re.I,
    ),
)
_WHOLE = re.compile(r"\b(?:total|portfolio|overall|everything|book|altogether|whole)\b", re.I)


def _plays(figure: Figure, part: tuple[re.Pattern[str], re.Pattern[str]]) -> bool:
    after, before = part
    return bool(after.search(figure.after) or before.search(figure.before))


def _period(figure: Figure, last: Figure | None = None) -> str | None:
    """How often it is paid. “₹24,681 a month, ₹9,681 more” says it once for both."""
    if found := _PERIOD.search(figure.after):
        return (found[1] or found[2]).lower()[:3]
    return _period(last) if last and _plays(figure, _EXTRA) else None


def _part_right(sentence: str, evidence: str, question: str, names: Sequence[str]) -> bool:
    """Whether every figure means here what it means in the evidence."""
    known = figures(evidence)
    asked = {figure.value for figure in figures(question)}
    periods = [_period(one, last) for one, last in zip(known, [None, *known], strict=False)]
    shorts = [one for one in known if _plays(one, _SHORT)]
    targets = [one for one in known if _plays(one, _TARGET)]
    rising = [one for one in known if _plays(one, _UPWARD)]
    falling = [one for one in known if _plays(one, _DOWNWARD)]

    def among(figure: Figure, some: Sequence[Figure]) -> bool:
        return any(_same(figure, one) for one in some)

    for figure in figures(sentence):
        same = [one for one in known if _same(figure, one)]
        if not same or figure.value in asked or not (figure.rupees or figure.percent):
            continue
        period = _period(figure)
        paid = {when for one, when in zip(known, periods, strict=True) if _same(figure, one)}
        if period and period not in paid:
            return False
        if _plays(figure, _EXTRA) and period and not any(_plays(one, _EXTRA) for one in same):
            return False
        if figure.rupees and shorts:
            if _plays(figure, _SHORT) and not among(figure, shorts):
                return False
            if _plays(figure, _SPARE) and among(figure, shorts):
                return False
        if figure.rupees and targets and _plays(figure, _TARGET) and not among(figure, targets):
            return False
        for part, these, others in (
            (_UPWARD, rising, falling),
            (_DOWNWARD, falling, rising),
        ):
            if period or not _plays(figure, part) or among(figure, these) or not these + others:
                continue
            return False
    return _whole_right(sentence, evidence, names)


def _whole_right(sentence: str, evidence: str, names: Sequence[str]) -> bool:
    """What happens to the total may not be told as what happens to one holding."""
    if len(_named(sentence, names)) != 1 or _WHOLE.search(sentence):
        return True
    told = [(figures(part), part) for part in SENTENCE.split(evidence)]
    for figure in figures(sentence):
        parts = [part for known, part in told if any(_same(figure, one) for one in known)]
        if parts and all(_WHOLE.search(part) and not _named(part, names) for part in parts):
            return False
    return True


_UP = r"ris\w+|rose|grow\w*|grew|climb\w*|increas\w+|gain\w*|goes up|go up|went up|up"
_DOWN = r"fall\w*|fell|drop\w*|declin\w+|decreas\w+|los\w+|shrink\w*|goes down|go down|down"
MOVED = re.compile(rf"\b(?:(?P<up>{_UP})|(?P<down>{_DOWN}))\b[^.!?]*?\bfrom\b(?P<rest>.*)", re.I)
MORE = re.compile(r"\b(?:more|bigger|larger|higher|greater) than\b", re.I)
LESS = re.compile(r"\b(?:less|smaller|lower|fewer) than\b", re.I)


def _direction_right(sentence: str, evidence: str, names: Sequence[str]) -> bool:
    """“Falls from A to B” needs B below A, and “X is larger than Y” needs X above Y."""
    if (moved := MOVED.search(sentence)) and len(ends := figures(moved["rest"])[:2]) == 2:
        first, second = (end.value for end in ends)
        if ends[0].percent == ends[1].percent and first != second:
            if bool(moved["up"]) != (second > first):
                return False
    for pattern, sign in ((MORE, 1), (LESS, -1)):
        if not (match := pattern.search(sentence)) or DENIED.search(sentence[: match.start()]):
            continue
        before, after = (
            _named(side, names) for side in (sentence[: match.start()], sentence[match.end() :])
        )
        sizes = [_size(evidence, side) for side in (before, after)]
        if None not in sizes and (sizes[0] - sizes[1]) * sign < 0:  # type: ignore[operator]
            return False
    return True


def _size(evidence: str, named: set[str]) -> Decimal | None:
    """The first rupee figure the evidence gives right after one name."""
    if len(named) != 1:
        return None
    found = re.search(re.escape(next(iter(named))) + r"[^₹.]{0,20}(₹[\d,.]*\d)", evidence, re.I)
    return figures(found[1])[0].value if found else None


# Conclusions that the plan's own facts contradict, whatever words surround them.
_CONTRADICTED = (
    # Saving longer does close the gap.
    (
        re.compile(r"\bto close the gap:", re.I),
        re.compile(
            r"\b(?:shortfall|gap)\b[^.!?]{0,30}\b(?:stays?|remains?|is)\b[^.!?]{0,12}"
            r"\b(?:same|unchanged)\b|\bwait\w*\b[^.!?]{0,40}\b(?:won['’]t|doesn['’]t|not)\b"
            r"[^.!?]{0,20}\b(?:help|close|change|narrow)\b",
            re.I,
        ),
    ),
    # The plan adds up what is put in. Nothing in it compounds.
    (
        re.compile(r"\bno growth\b", re.I),
        re.compile(r"\bcompound\w*\b|\bearns? (?:interest|returns?)\b", re.I),
    ),
    (
        re.compile(r"\bshort\b[^.]*\bassuming\b", re.I),
        re.compile(
            r"\b(?:you['’]re|you are|is|are) (?:well |firmly |already )?on (?:track|course)\b", re.I
        ),
    ),
)


def _conclusion_fits(sentence: str, evidence: str) -> bool:
    return not any(
        fact.search(evidence) and claim.search(sentence) and "if " not in sentence.lower()
        for fact, claim in _CONTRADICTED
    )


# Putting a figure right -----------------------------------------------------------

# A share beside its own amount, as every fact gives it: “Cash ₹25,000 (10.64%)”.
SHARE_OF = re.compile(r"(₹\d[\d,]*(?:\.\d+)?) \((\d+(?:\.\d+)?)%\)")
MILLION = re.compile(r"(?:₹ ?)?(\d[\d,]*(?:\.\d+)?) ?(?:million|mn)\b", re.I)
UNSIGNED = re.compile(r"(?<![₹\d.,])(?<!₹ )(\d[\d,]*(?:\.\d+)?) (lakhs?|crores?|thousand)\b", re.I)
WHOLE_SHARE = re.compile(r"(?<![\d.,])(\d{1,2}) ?(?:%|per ?cent\b)", re.I)
TWICE = re.compile(r"(₹\d[\d,]*(?:\.\d+)?) \(\1\)")


def mend(sentence: str, evidence: str) -> tuple[str, tuple[str, ...]]:
    """
    Kosh's figure in place of the same one written badly, and what was changed.

    Only three slips are put right: ten times too large because a lakh was called a million, an
    amount with no ₹, and a share cut to a whole number the wrong way beside its exact amount. Each
    needs exactly one recorded figure to match. The sentence is still checked like any other, so a
    figure that is wrong in any other way is left out as before.
    """
    amounts = {one.value for one in figures(evidence) if one.rupees}
    changed: list[str] = []

    def lakh(match: re.Match[str]) -> str:
        size = Decimal(match[1].replace(",", ""))
        if (really := size * SIZES["million"]) in amounts:  # right, only not how it is said here
            return format_inr(really).removesuffix(".00")
        if size * SCALE["lakh"] not in amounts:
            return match[0]
        changed.append(f"{match[0]} to ₹{match[1]} lakh")
        return f"₹{match[1]} lakh"

    def signed(match: re.Match[str]) -> str:
        value = Decimal(match[1].replace(",", "")) * SCALE[match[2].lower()]
        if value not in amounts:
            return match[0]
        small = value < SCALE["lakh"] and value == value.to_integral_value()
        return f"₹{value:,.0f}" if small else f"₹{match[0]}"

    def share(match: re.Match[str]) -> str:
        said = Decimal(match[1])
        near = {
            exact
            for amount, exact in SHARE_OF.findall(evidence)
            if abs(Decimal(exact) - said) < 1 and _states(sentence, amount)
        }
        if len(near) != 1 or abs(Decimal(exact := near.pop()) - said) <= Decimal("0.5"):
            return match[0]
        changed.append(f"{match[0]} to {exact}%")
        return f"{exact}%"

    sentence = WHOLE_SHARE.sub(share, UNSIGNED.sub(signed, MILLION.sub(lakh, sentence)))
    return TWICE.sub(r"\1", sentence), tuple(changed)


def _states(sentence: str, amount: str) -> bool:
    exact = figures(amount)[0].value
    return any(one.rupees and one.value == exact for one in figures(sentence))


# “…makes up 13% (₹30,000), giving you a hedge against falls” is true up to the comma.
TAIL = re.compile(r",? (?:giving|which|helping|providing|offering|acting|serving|making)\b[^,]*$")


# The whole reply -----------------------------------------------------------------


@dataclass(frozen=True)
class Checked:
    text: str
    left_out: tuple[str, ...] = ()
    # Figures replaced with the recorded ones, and claims cut from the end of a true sentence.
    corrected: tuple[str, ...] = ()
    trimmed: tuple[str, ...] = ()


def fault(sentence: str, *, evidence: str, question: str, names: Sequence[str] = ()) -> str | None:
    """Why a sentence can't be shown, or None."""
    denied = DENIED.search(sentence)
    tests = (
        ("figure", _figures_known(sentence, evidence, question)),
        ("share", _portions_fair(sentence, evidence, question)),
        ("date", _dates_known(sentence, evidence, question)),
        ("owner", _owner_right(sentence, evidence, names)),
        ("part", _part_right(sentence, evidence, question, names)),
        ("total", _total_named_fairly(sentence, evidence)),
        ("direction", _direction_right(sentence, evidence, names)),
        ("conclusion", _conclusion_fits(sentence, evidence)),
        ("currency", not OTHER_MONEY.search(sentence) or bool(OTHER_MONEY.search(question))),
        ("link", not LINK.search(sentence)),
        ("action", not ACTED.search(sentence)),
        ("advice", bool(denied) or not ADVICE.search(sentence)),
        ("certainty", bool(denied) or not CERTAIN.search(sentence)),
        ("promise", bool(denied or WARILY.search(sentence)) or not PROMISED.search(sentence)),
        ("private", bool(denied) or not PRIVATE.search(sentence)),
    )
    return next((name for name, fine in tests if not fine), None)


# A sentence that opens by pointing back makes no sense once the one before it has gone.
POINTS_BACK = re.compile(r"^(?:that|this|these|those|it|they|so|which|such|also|then)\b", re.I)


def check(text: str, *, evidence: str, question: str, names: Sequence[str] = ()) -> Checked:
    """Keep the sentences that make no unsupported claim."""
    evidence, question = straight(evidence), straight(question)
    plain = re.sub(r"[*_`#|]+|^\s*(?:[-•]|\d{1,2}[.)])\s+", "", straight(text), flags=re.M)
    plain = re.sub(r"\s+", " ", plain).strip()
    kept: list[str] = []
    dropped: list[str] = []
    corrected: list[str] = []
    trimmed: list[str] = []
    gap = False
    for sentence in filter(None, SENTENCE.split(plain)):
        given = sentence
        sentence, changes = mend(given, evidence)
        why = fault(sentence, evidence=evidence, question=question, names=names)
        if why == "promise" and (tail := TAIL.search(sentence)):
            shorter = f"{sentence[: tail.start()]}."
            if not fault(shorter, evidence=evidence, question=question, names=names):
                trimmed.append(f"{why}: {tail[0].strip(' ,')}")
                sentence, why = shorter, None
        if why is None and gap and POINTS_BACK.match(sentence):
            why = "follows a sentence that was left out"
        if why is None and len(" ".join([*kept, sentence])) > LONGEST_REPLY:
            why = "length"
        gap = why is not None
        if why is None:
            kept.append(sentence)
            corrected.extend(changes)
        else:
            dropped.append(f"{why}: {given}")
    return Checked(" ".join(kept), tuple(dropped), tuple(corrected), tuple(trimmed))
