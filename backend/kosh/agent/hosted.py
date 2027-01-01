"""A short, bounded exchange with a hosted model about one fictional book.

The model does the part that needs language and Kosh does the rest. `briefs` sorts each question
into one of three kinds:

- calculate: the question gives a size, such as “if it lost a tenth”. The model fills in four typed
  fields under a strict schema, so it can't answer in words instead. Kosh words the request, runs
  it, and asks the person if anything is missing.
- general: a question about investing with nothing of the person's in it. No facts, no tool.
- open: everything else. The model answers from the facts it was sent, or calls `kosh` with one
  clear request. The same planner that answers typed questions carries it out, and refuses the same
  things. The result goes back under the call's own identifier when the model asked to explain it.

A question makes at most two requests, together within one minute's allowance. The second explains a
result, or replaces an answer that failed a check in `claims`. Nothing is retried after an error.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal, Protocol

from pydantic import Field, ValidationError

from kosh.agent.briefs import (
    BOOK_FORMS,
    CALCULATE,
    CHANGES,
    EVERYTHING,
    FEWEST_FORMS,
    FORMS,
    GENERAL,
    GOAL_FORMS,
    MORE_GOAL_FORMS,
    OPEN,
    PAGES_TO_OPEN,
    PERSONA,
    PRACTICE_FORMS,
    READER,
    RECORDED,
    REPAIR,
    RULES,
    SIZED,
    SPARE_FORMS,
    STUDIO_FORMS,
    TASK,
    TOOL,
    WHAT_IFS,
    WRITE,
    Fact,
    about,
    asking,
    carries_on,
    change_schema,
    facts,
    holdings_of,
    kind_of,
    leans,
    made_up,
    missing,
    packed,
    size,
)
from kosh.agent.claims import SENTENCE, Checked, check, figures, straight
from kosh.agent.contracts import AgentTurn, Depth, GoalInputs
from kosh.agent.language import Utterance, understand
from kosh.agent.planner import Planner
from kosh.agent.pointing import Subject, subject_of, supposing, which
from kosh.agent.registry import PAGES
from kosh.agent.reply import Reply, chip
from kosh.agent.toolbox import Toolbox
from kosh.agent.wording import block, goal_basis, inr, priced_on
from kosh.api_types import Contract
from kosh.assistant_runtime import IQ_SECOND, AnswerBlock
from kosh.common import DomainError, listed, long_date
from kosh.instruments import short_name
from kosh.price_moves import CASH, percent_text

# One rolling minute admits 4,000 reserved tokens, counted as every byte sent, 256 for framing and
# the longest allowed reply. Both requests of a question have to fit into that.
FRAMING = 256
# These results stay on this computer, so the model can ask for them but never gets to read them.
KEPT_HERE = frozenset({"strategy", "practice", "paper", "journal"})
Effort = Literal["low", "medium"]
WRITTEN_FIGURE = re.compile(r"[₹−-]?\d[\d,.]*\s*%?")


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class Completion:
    """One provider reply: a requested call, or text."""

    call: Call | None
    text: str
    input_tokens: int
    output_tokens: int
    cost: Decimal
    model: str | None


class Model(Protocol):
    async def converse(
        self,
        messages: Sequence[dict[str, str]],
        tools: list[dict[str, Any]],
        max_output: int,
        *,
        schema: dict[str, Any] | None = None,
        effort: Effort = "low",
    ) -> Completion: ...


@dataclass(frozen=True)
class Limits:
    """What one question may reserve, and the longest replies. Reasoning counts as reply."""

    requests: int = 2
    minute: int = 4000
    asking: int = 2540
    writing: int = 1460
    general_reply: int = 900
    change_reply: int = 500
    asking_reply: int = 440
    writing_reply: int = 300
    effort: Effort = "low"


# Reasoning longer leaves less room to explain a result. Kosh's own words stand when it doesn't fit.
LIMITS: dict[Effort, Limits] = {
    "low": Limits(),
    "medium": Limits(
        asking=2700,
        writing=1300,
        general_reply=1300,
        change_reply=800,
        asking_reply=640,
        effort="medium",
    ),
}


class Request(Contract):
    """The only thing the model can ask for."""

    request: str = Field(min_length=2, max_length=160)
    then: Literal["show", "explain"] = "show"


class Change(Contract):
    """A sized change, before Kosh has checked that the size and target are real."""

    change: str
    # What the person called it. Kosh compares this with their question and with the records.
    words: str = Field(default="", max_length=160)
    target: str = Field(max_length=120)
    size: str = Field(max_length=40)
    explain: bool


# The exchange --------------------------------------------------------------------


@dataclass
class Result:
    """What came of it. ``reply`` is Kosh's own answer when the model asked for one."""

    blocks: list[AnswerBlock]
    reply: Reply | None = None
    # The model's words are shown, not only its reading of the question.
    written: bool = False
    # The request the model read the question as.
    read_as: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal = Decimal(0)
    model: str | None = None
    failure: str | None = None
    # It answered, but nothing in the answer could be shown.
    unconfirmed: bool = False
    # Two plans that were set side by side, so “do the second” has something to refer to.
    ways: list[GoalInputs] = field(default_factory=list)


@dataclass
class Exchange:
    question: str
    said: Utterance
    toolbox: Toolbox
    model: Model
    # Carries out a clear request in this conversation, as if the person had typed it.
    ask: Callable[[str], Reply | None]
    earlier: AgentTurn | None = None
    # The last question, only if it was shared before, and the last reply.
    before: tuple[str, str] | None = None
    limits: Limits = field(default_factory=Limits)
    depth: Depth = "standard"
    # The same question as the local planner reads it, which settles what a name points at.
    reader: Planner | None = None

    # A general question that carries on from the last one, such as “compared to FDs?”.
    follows: bool = False

    def __post_init__(self) -> None:
        self.subject = subject_of(self.reader) if self.reader else None
        self.spent = Result([])
        self.left = self.limits.writing
        self.shares = holdings_of(self.toolbox)
        self.kind = kind_of(self.question, self.said, list(self.shares))
        if self.kind == "open" and carries_on(self.question, self.said, (self.before or ("",))[0]):
            self.kind = "general"
            self.follows = True
        self.facts = [] if self.kind == "general" else self._facts()
        self.sent_facts: list[Fact] = []
        if not leans(self.question, self.said):
            self.before = None  # a new subject doesn't inherit the last one

    def _facts(self) -> list[Fact]:
        follows = self.earlier and self.earlier.focus and leans(self.question, self.said)
        focus = self.earlier.focus if follows else None  # type: ignore[union-attr]
        # A page opened since then doesn't change which holding “it” is.
        topic = "holding" if focus and focus.instruments else focus.kind if focus else None
        return facts(
            self.toolbox, self.question, self.said, topic, detailed=self.depth == "detailed"
        )

    async def run(self) -> Result:
        try:
            if self.kind == "calculate":
                return await self._calculate()
            if self.kind == "general":
                return await self._general()
            return await self._open()
        except DomainError as error:
            self.spent.failure = str(error)
        return self.spent

    # A question with a size in it ----------------------------------------------

    async def _calculate(self) -> Result:
        schema = change_schema(list(self.shares))
        content = self._content([]) | {
            "holdings": [f"{name} {percent_text(p)}%" for name, p in self.shares.items()]
        }
        messages = asking(PERSONA + CALCULATE, content)
        reply = await self._send(messages, [], self.limits.change_reply, schema=schema)
        change = self._read_change(reply.text)
        if change and (unsettled := self._supposed(change)):
            return unsettled
        wanted = self._change(change) if change else None
        answer = self.ask(wanted.request) if wanted else None
        if wanted is None or answer is None or answer.clarifying:
            return self._which_change()
        return await self._carried_out(wanted, answer, None)

    def _read_change(self, text: str) -> Change | None:
        try:
            return Change.model_validate_json(straight(text))
        except ValidationError:
            return None

    # Which holdings a change is about ------------------------------------------

    def _instruments(self, target: str) -> tuple[str, ...]:
        """A target the model picked, as holdings in this book."""
        rows = [r["instrument"] for r in self.toolbox.state["allocation"] if r["value"] is not None]
        if target == EVERYTHING:
            return tuple(row for row in rows if row != CASH)
        return tuple(row for row in rows if row != CASH and short_name(row) == target)

    def _is_settled(self, picked: Sequence[str]) -> bool:
        """Whether the question, or what it follows on from, names these holdings itself."""
        assert self.reader is not None
        if self.subject:
            return self.subject.settled and set(self.subject.instruments) == set(picked)
        pointed = self.reader._choose(self.said.words, self.question)
        return set(pointed) == set(picked)

    def _supposed(self, change: Change) -> Result | None:
        """A fall or rise in something the person only described. Kosh shows it as a guess."""
        if self.reader is None or change.change not in {"fall", "rise"}:
            return None
        picked, subject = self._instruments(change.target), self.subject
        if self._is_settled(picked) and picked:
            return None
        sizes = [abs(percent) for percent in self.said.percents if percent]
        if subject and subject.portion in sizes and len(sizes) > 1:
            sizes.remove(subject.portion)
        if not sizes:
            return None
        percents = [-size if change.change == "fall" else size for size in sizes[:1]]
        if subject and subject.settled:  # the words are clear, so they beat the model's pick
            names = listed([short_name(item) for item in subject.instruments])
            verb = "fell" if change.change == "fall" else "rose"
            read = f"What if {names} {verb} by {percent_text(sizes[0])}%?"
            answer = self.ask(read)
            return self._kept(answer, read) if answer else None
        phrase = self._their_words(change.words) or (subject.phrase if subject else "")
        portion = subject.portion if subject else None
        whole = change.target == EVERYTHING and portion is not None
        if (subject and subject.missing) or whole or not picked:
            unknown = subject or Subject("unknown", phrase=phrase)
            if not picked and unknown.instruments:
                return self._kept(supposing(self.reader, unknown, percents), None)
            return self._kept(which(self.reader, unknown, percents), None)
        guess = Subject("described", picked, phrase, portion)
        read = CHANGES[change.change] or ""
        read = read.format(target=change.target, size=f"{percent_text(sizes[0])}%")
        return self._kept(supposing(self.reader, guess, percents), read)

    def _their_words(self, words: str) -> str:
        """Only words the question really has. A model can't put any in the person's mouth."""
        said = " ".join(straight(words).lower().split()).strip(" .,?!\"'")
        asked = " ".join(straight(self.question).lower().split())
        return said if 2 < len(said) <= 60 and said in asked else ""

    def _kept(self, answer: Reply, read_as: str | None) -> Result:
        """Kosh's own answer, as it is. A guess isn't handed back to be told as a fact."""
        self.spent.reply, self.spent.read_as = answer, read_as
        self.spent.blocks = answer.blocks
        return self.spent

    def _change(self, change: Change) -> Request | None:
        """Kosh's own wording of the change, once its target and size are known to be real."""
        form = CHANGES.get(change.change)
        if form is None or ("{target}" in form and change.target not in (*self.shares, EVERYTHING)):
            return None
        request = form.format(target=change.target, size=change.size.strip())
        given = self._mentioned() | {abs(p) for p in self.said.percents}
        read = understand(change.size)
        sizes = [*(abs(p) for p in read.percents), *read.amounts]
        if change.change == "skip_payments":
            count = int(read.numbers[0]) if read.numbers else read.lasting
            asked = {self.said.lasting, *(int(number) for number in self.said.numbers)}
            if not count or count not in asked:
                return None
            request = form.format(target="", size=str(count))
            return Request(request=request, then="explain" if change.explain else "show")
        dated = read.date is not None and change.change == "goal_date"
        if not dated and (not sizes or any(one not in given for one in sizes)):
            return None
        return Request(request=request, then="explain" if change.explain else "show")

    def _which_change(self) -> Result:
        """The size is known but not what it applies to. Ask, with the likeliest ones to press."""
        percent = next((percent_text(abs(p)) for p in self.said.percents), None)
        amount = next(iter(self.said.amounts), None)
        offers: list[str] = []
        if percent:
            targets = [*list(self.shares)[:2], EVERYTHING]
            offers = [f"What if {target} fell by {percent}%?" for target in targets]
        elif amount:
            offers = [f"What if I add {inr(str(amount))} a month?"]
        self.spent.reply = Reply(
            "which_change",
            [block("education", "I can work that out. Tell me what changes, and by how much.")],
            clarifying=True,
            suggestions=[chip(offer) for offer in offers],
        )
        self.spent.blocks = self.spent.reply.blocks
        return self.spent

    # A question about investing in general ---------------------------------------

    async def _general(self) -> Result:
        content: dict[str, Any] = {"task": TASK, "question": self.question}
        if self.depth != "standard":
            content["wants"] = READER[self.depth]
        if self.follows and self.before:
            content["follows"] = self.before[0]
        messages = asking(PERSONA + GENERAL, content)
        reply = await self._send(messages, [], self.limits.general_reply)
        return self._written(self._checked(reply.text, ""))

    # Everything else --------------------------------------------------------------

    async def _open(self) -> Result:
        messages = self._asking()
        reply = await self._send(messages, [TOOL], self.limits.asking_reply)
        if reply.call is None:
            return await self._direct(reply.text)
        wanted = self._read(reply.call)
        answer = self._carry_out(wanted) if wanted else None
        if wanted is None or answer is None:
            problem = {"error": "Kosh can’t do that. Answer from what you know, or say so."}
            last = await self._continue(reply.call, problem)
            return self._written(self._checked(last.text, self._evidence()))
        if guess := self._guessed(answer):
            return self._kept(guess, wanted.request)
        return await self._carried_out(wanted, answer, reply.call)

    def _guessed(self, answer: Reply) -> Reply | None:
        """The model asked for a holding the person only described, so say that it is a guess."""
        subject, moved = self.subject, answer.scenario
        if self.reader is None or subject is None or subject.settled or subject.missing:
            return None
        if answer.frame != "price" or moved is None or moved.kind != "price":
            return None
        percents = [Decimal(one) for one in dict.fromkeys(moved.moves.values())]
        if len(percents) != 1 or len(moved.moves) >= len(self.shares) > 1:
            return None
        self.toolbox.cards.clear()
        guess = Subject("described", tuple(moved.moves), subject.phrase, subject.portion)
        return supposing(self.reader, guess, percents)

    async def _carried_out(self, wanted: Request, answer: Reply, call: Call | None) -> Result:
        self.spent.reply, self.spent.read_as = answer, wanted.request
        self.spent.blocks = [*self._assumed(wanted.request), *answer.blocks]
        shown = bool(self.toolbox.cards)  # a refusal or a move has nothing to reason about
        if wanted.then == "show" or not shown or answer.frame in KEPT_HERE:
            return self.spent
        results = {"asked": wanted.request, "facts": _words(answer.blocks)}
        try:
            last = await self._continue(call, results)
        except NoRoom:
            return self.spent  # Kosh's own answer is already there
        except DomainError as error:
            self.spent.failure = str(error)
            return self.spent
        return self._written(self._checked(last.text, f"{results['facts']} {self._evidence()}"))

    async def _direct(self, text: str) -> Result:
        """The model's own answer. If part of it fails, the other request goes to a cleaner one."""
        first = self._checked(text, self._evidence())
        if not first.left_out or not self.sent_facts:
            return self._written(first)
        repair = {"facts": self._evidence()}
        if first.text:
            # What it said, without the figure. One that was wrong once tends to come back.
            removed = WRITTEN_FIGURE.sub("…", " ".join(first.left_out))
            repair |= {"draft": first.text, "removed": removed}
        try:
            reply = await self._continue(None, repair)
        except NoRoom:
            return self._written(first)
        except DomainError as error:
            result = self._written(first)
            result.failure = str(error)
            return result
        second = self._checked(reply.text, self._evidence())
        better = second.text and len(second.left_out) <= len(first.left_out)
        return self._written(second if better else first)

    def _read(self, call: Call) -> Request | None:
        try:
            arguments = straight(call.arguments)
            return Request.model_validate_json(arguments) if call.name == TOOL["name"] else None
        except ValidationError:
            return None

    def _carry_out(self, wanted: Request) -> Reply | None:
        """The planner's answer, unless the request carries an amount nobody mentioned."""
        read = understand(wanted.request)
        if any(amount not in self._mentioned() for amount in read.amounts):
            return None
        return self.ask(wanted.request)

    def _evidence(self) -> str:
        return " ".join(fact.text for fact in self.sent_facts)

    def _mentioned(self) -> set[Decimal]:
        given = " ".join([self.question, *(self.before or ()), self._evidence()])
        return {figure.value for figure in figures(straight(given))} | set(self.said.numbers)

    def _assumed(self, request: str) -> list[AnswerBlock]:
        """Say so when the size of a what-if is the model's choice and not the person's."""
        if SIZED.search(self.question):
            return []
        known = {abs(value) for value in (*self._mentioned(), *self.said.percents)}
        chosen = [abs(p) for p in understand(request).percents if abs(p) not in known]
        if not chosen:
            return []
        sizes = " and ".join(f"{percent_text(p)}%" for p in chosen)
        return [
            block("education", f"You didn’t give a size, so this uses {sizes}. You can change it.")
        ]

    # What is shown ------------------------------------------------------------

    def _checked(self, text: str, evidence: str) -> Checked:
        if self.before:
            evidence += " " + self.before[1]
        names = [short_name(row["instrument"]) for row in self.toolbox.state["allocation"]]
        return check(text, evidence=evidence, question=self.question, names=names)

    def _written(self, checked: Checked) -> Result:
        if not checked.text:
            self.spent.unconfirmed = bool(checked.left_out)
            self.spent.failure = (
                "The AI’s answer included something Kosh couldn’t confirm, so it isn’t shown."
                if checked.left_out
                else "The AI didn’t finish an answer."
            )
            return self.spent
        self.spent.written = True
        instead = self._instead(checked)
        if self.spent.reply is None:
            self._show_evidence(f"{checked.text} {instead}")
        used = self.spent.reply or self.toolbox.reads
        assumed = self._assumed(self.spent.read_as) if self.spent.read_as else []
        self.spent.blocks = [
            *assumed,
            *self._took(checked.text),
            *([block("computed_result", instead)] if instead else []),
            block("computed_result" if used else "education", checked.text),
            *self._assumptions(checked.text),
        ]
        if checked.corrected:
            told = "Kosh put a figure in the AI’s reply right, to match your records."
            self.spent.blocks.append(block("limitation", told))
        if checked.left_out or checked.trimmed:
            self.spent.blocks.append(left_out(bool(instead)))
        return self.spent

    def _instead(self, checked: Checked) -> str:
        """Kosh's own sentence for the main fact, when the one the model wrote was wrong."""
        if not checked.left_out or self.spent.reply or not self.sent_facts:
            return ""
        main, cut = self.sent_facts[0], " ".join(checked.left_out)
        return main.told if main.told and missing(main, checked.text, cut) else ""

    def _show_evidence(self, text: str) -> None:
        """Put the records behind a written figure on screen, and in the saved trace."""
        used = {(f.value, f.percent) for f in figures(text) if f.value > 10}
        for fact in self.sent_facts:
            if used & {(f.value, f.percent) for f in figures(fact.text)}:
                if fact.source == "reach_goal":
                    self._both_ways()
                else:
                    self.toolbox.call(fact.source)

    def _both_ways(self) -> None:
        """Saving more and waiting longer, each as a complete plan on one card."""
        self.toolbox.call("reach_goal", both=True)
        card = self.toolbox.cards[-1]
        assert card.kind == "goal_change"
        # The plan alone is on this card too.
        self.toolbox.cards[:] = [
            one for one in self.toolbox.cards if one is card or one.kind != "goal_change"
        ]
        self.spent.ways = [
            GoalInputs(
                monthly=way.monthly, target_date=way.target_date, annual_return=way.annual_return
            )
            for way in (card.proposed, card.beside)
            if way
        ]

    def _took(self, text: str) -> list[AnswerBlock]:
        """Name the holding an answer used for the person's own description of it."""
        subject = self.subject
        if subject is None or subject.settled or not subject.phrase or self.spent.reply:
            return []
        named = [name for name in self.shares if name.lower() in text.lower()]
        if len(named) != 1 or "if by" in text.lower():
            return []
        told = f"I took “{subject.phrase}” as {named[0]}. Say so if you meant something else."
        return [block("scenario_assumption", told)]

    def _assumptions(self, text: str) -> list[AnswerBlock]:
        """What the figures rest on, unless the answer says it. Never left for the model to add."""
        if self.spent.reply:
            basis = [
                item for item in self.spent.reply.blocks if item.category == "scenario_assumption"
            ]
        else:
            plans = [card for card in self.toolbox.cards if card.kind == "goal_change"]
            if not plans:
                return self._recorded(text)
            basis = [goal_basis(plans[-1])]
        return [item for item in basis if not _says(text, item.text)][-1:]

    def _recorded(self, text: str) -> list[AnswerBlock]:
        """
        How old the prices behind a total are, and the units for a reader who asked for detail.
        The model is given both, and in the Core session it passed on neither.
        """
        card = next((card for card in self.toolbox.cards if card.kind == "summary"), None)
        if card is None:
            return []
        told: list[AnswerBlock] = []
        if self.depth == "detailed":
            units = made_up(self.toolbox.state["portfolio"]["holdings"], text)
            told += [block("observed_fact", units)] if units else []
        if card.priced_to and long_date(card.priced_to) not in text:
            told.append(block("observed_fact", priced_on(card)))
        return told

    # Requests ----------------------------------------------------------------

    async def _send(
        self,
        messages: Sequence[dict[str, str]],
        tools: list[dict[str, Any]],
        longest: int,
        *,
        schema: dict[str, Any] | None = None,
    ) -> Completion:
        reserved = size(messages, tools, schema) + FRAMING + longest
        if reserved > self.limits.asking:
            raise DomainError("That question is too long for the AI allowance. Try a shorter one.")
        # A short first request leaves more of the minute for the second.
        self.left = self.limits.minute - reserved
        IQ_SECOND.set(self.left)
        return await self._spend(messages, tools, longest, schema)

    async def _spend(
        self,
        messages: Sequence[dict[str, str]],
        tools: list[dict[str, Any]],
        longest: int,
        schema: dict[str, Any] | None = None,
    ) -> Completion:
        reply = await self.model.converse(
            messages, tools, longest, schema=schema, effort=self.limits.effort
        )
        self.spent.input_tokens += reply.input_tokens
        self.spent.output_tokens += reply.output_tokens
        self.spent.cost += reply.cost
        self.spent.model = reply.model
        return reply

    async def _continue(self, call: Call | None, results: dict[str, str]) -> Completion:
        """The second request. A tool's result goes back under the identifier of its call."""
        room = self.left - FRAMING - self.limits.writing_reply
        sentences = SENTENCE.split(results.get("facts", ""))
        while True:
            shown = results | ({"facts": " ".join(sentences)} if "facts" in results else {})
            if call:
                messages: list[dict[str, str]] = [
                    *asking(WRITE, {"task": TASK, "question": self.question}),
                    {
                        "type": "function_call",
                        "call_id": call.id,
                        "name": call.name,
                        "arguments": call.arguments,
                    },
                    {
                        "type": "function_call_output",
                        "call_id": call.id,
                        "output": packed(
                            {key: value for key, value in shown.items() if key != "asked"}
                        ),
                    },
                ]
            else:
                content = {"task": TASK, "question": self.question, "results": shown}
                messages = asking((REPAIR if "draft" in shown else "") + WRITE, content)
            if size(messages, []) <= room:
                return await self._spend(messages, [], self.limits.writing_reply)
            if len(sentences) < 2:
                raise NoRoom("That answer needs more room than the AI allowance has.")
            sentences.pop()

    def _forms(self) -> list[str]:
        workspace = self.toolbox.workspace
        subject = self.earlier.focus.kind if self.earlier and self.earlier.focus else None
        forms = [f"Open {', '.join(PAGES_TO_OPEN[:-1])} or {PAGES_TO_OPEN[-1]}", *FORMS]
        if workspace.route == "lab" or subject == "strategy" or self.said.any("test"):
            forms += STUDIO_FORMS
        if workspace.route == "paper" or subject == "practice" or "practice" in self.said.words:
            forms += PRACTICE_FORMS
        # The least useful come last, because those are dropped first when space is short.
        planning = any(fact.source == "reach_goal" for fact in self.facts)
        what_ifs = GOAL_FORMS if planning else WHAT_IFS
        recorded = () if self.facts else RECORDED
        return [*forms, *what_ifs, *BOOK_FORMS, *recorded, *MORE_GOAL_FORMS]

    def _asking(self) -> list[dict[str, str]]:
        """Everything useful that fits. The question and what it follows on from go last."""
        room = self.limits.asking - FRAMING - self.limits.asking_reply
        forms, chosen = self._forms(), list(self.facts)
        manner = f"{PERSONA}{OPEN}{RULES}\nRequests: "
        while True:
            messages = asking(manner + " | ".join(forms), self._content(chosen))
            if size(messages, [TOOL]) <= room:
                self.sent_facts = chosen
                return messages
            if forms[-1] in SPARE_FORMS:
                forms.pop()
            elif self.before and len(forms) > 1:
                forms.pop()  # a follow-up needs what it follows more than it needs examples
            elif self.before and len(self.before[1]) > SHORTEST:
                self.before = (self.before[0], shorter(self.before[1]))
            elif len(chosen) > 1:
                chosen.pop()
            elif len(forms) > FEWEST_FORMS:
                forms.pop()
            elif chosen:
                chosen.pop()
            elif self.before:
                self.before = None
            else:
                raise DomainError(
                    "That question is too long for the AI allowance. Try a shorter one."
                )

    def _content(self, chosen: Sequence[Fact]) -> dict[str, Any]:
        page = PAGES[self.toolbox.workspace.route]
        content: dict[str, Any] = {"task": TASK, "question": self.question, "page": page.title}
        if self.depth != "standard":
            content["wants"] = READER[self.depth]
        if picked := self.toolbox.workspace.instrument:
            content["selected_on_page"] = short_name(picked)
        if chosen:
            content["facts"] = [fact.text for fact in chosen]
        elif self.kind == "open":
            content["about_page"] = page.purpose
        if self.toolbox.empty:
            content["book"] = "empty"
        elif not {"get_portfolio_summary", "reach_goal"} & {fact.source for fact in chosen}:
            # The split names them already, and a question about the plan doesn't need them.
            content["holdings"] = list(self.shares)
        if self.earlier and leans(self.question, self.said):
            if subject := about(self.earlier.focus):
                content["talking_about"] = subject
        if self.before:
            content["earlier"] = [part for part in self.before if part]
        return content


# What an answer has to mention before Kosh leaves its own line about it out.
BASES = (
    (
        re.compile(r"\bno growth\b", re.I),
        re.compile(r"\b(?:no|zero|0%|without)\b.{0,12}\bgrow", re.I),
    ),
    (re.compile(r"\bsteady growth\b", re.I), re.compile(r"\bgrow(?:th|s|ing)?\b", re.I)),
    (
        re.compile(r"\bdated\b", re.I),
        re.compile(r"\b(?:older|old|stale) price|\bprices? (?:from|dated)\b", re.I),
    ),
    (re.compile(r"\bforecast\b", re.I), re.compile(r"\bforecast\b|\bprices? from\b", re.I)),
)


def _says(text: str, basis: str) -> bool:
    return all(said.search(text) for needed, said in BASES if needed.search(basis))


class NoRoom(DomainError):
    """The second request would not fit in what is left of the minute."""


def left_out(replaced: bool = False) -> AnswerBlock:
    told = "Part of the AI’s reply is left out, because Kosh couldn’t confirm it."
    if replaced:
        told = "Part of the AI’s reply didn’t match your records, so the first line is Kosh’s."
    return block("limitation", told)


SHORTEST = 90


def shorter(text: str) -> str:
    """One sentence fewer, or a cut at a word when only one is left."""
    sentences = SENTENCE.split(text)
    return " ".join(sentences[:-1]) if len(sentences) > 1 else text[:SHORTEST].rsplit(" ", 1)[0]


def _words(blocks: Sequence[AnswerBlock]) -> str:
    return " ".join(item.text for item in blocks)
