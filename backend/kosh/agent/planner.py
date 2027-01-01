"""Turn one request into capability calls and a short reply, without a model.

Each frame is one kind of request: go somewhere, explain a page, move a price. It looks at word
groups, quantities and what was just discussed. If no frame fits, ``respond`` returns ``None`` and
the caller tries the evidence handlers or an authorised model.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import replace
from decimal import ROUND_CEILING, Decimal
from typing import Any

from kosh.agent import (
    asides,
    everyday,
    journey,
    mix,
    origins,
    pointing,
    practice,
    studio,
    thread,
)
from kosh.agent.contracts import (
    Depth,
    DraftTest,
    ElementId,
    Focus,
    GoalInputs,
    Idea,
    MixInputs,
    PracticeTrade,
    PriceInputs,
    RouteId,
    ScenarioInputs,
    StudioSelection,
    WorkspaceContext,
)
from kosh.agent.examples import (
    CONCEPT_NAMES,
    CONCEPTS,
    DEFAULT_PERCENT,
    ELEMENT_EXAMPLES,
    PAGE_EXAMPLES,
    Example,
)
from kosh.agent.ideas import reason
from kosh.agent.language import FILLER, GROUPS, MONTHS, Utterance, understand
from kosh.agent.registry import (
    ELEMENT_ALIASES,
    ELEMENTS,
    PAGES,
    ROUTE_ALIASES,
    WORDS,
    longest,
    words_for,
)
from kosh.agent.reply import Reply, chip
from kosh.agent.toolbox import NO_RETURN, GoalDraft, NothingRecorded, Toolbox
from kosh.agent.wording import (
    block,
    coverage_blocks,
    example_blocks,
    example_working,
    goal_blocks,
    goal_working,
    holding_blocks,
    holding_working,
    inr,
    list_blocks,
    moved_names,
    performance_blocks,
    price_blocks,
    price_working,
    ranking_blocks,
    summary_blocks,
    two_goal_blocks,
)
from kosh.assistant_runtime import AnswerBlock, GoalProposal
from kosh.common import DomainError, add_months, day, decimal, long_date, money
from kosh.instruments import short_name, verified_names
from kosh.paper_report import OrderCheck, PracticeAccount, Side
from kosh.price_moves import CASH, percent_text
from kosh.strategy_dsl import READY, StrategyDefinition, builtins

# Answers that hold however the rest was worded: refusals, privacy and the person's own forms.
FINAL = frozenset({"greeting", "limits", "enter", "journal", "save", "real_trade"})
UNDERSTOOD = frozenset("about if much one within reach there more".split()).union(
    *GROUPS.values(),
    MONTHS,
    *ROUTE_ALIASES,
    *ELEMENT_ALIASES,
    *CONCEPT_NAMES,
)
VIEW_WORDS = {"table": "table", "bars": "bars", "bar": "bars", "mix": "mix"}
GREETING = frozenset(
    "hi hello hey thanks thank great cool nice good perfect awesome morning evening bye goodbye "
    "later cheers".split()
)
# “Make that 8 lakh” about a goal that is only a draft.
REDRAFTING = frozenset("make that it try what about if say by actually no only just goal".split())
PLEASED = frozenset(
    "clear clearer thats helpful helps helped useful makes make sense got it lot so much very "
    "really you for your help now all".split()
)
PLEASANT = frozenset("sorry wait hmm oh so well thats no yes sure one more thing".split())
# Answers about the whole book, which “simpler” says again in one sentence.
TOTALS = frozenset({"summary", "shares", "spread"})
MEANING = re.compile(
    r"\bwhat (?:does|do) (?:all |any of )?(?:that|this|it|these|those)(?: numbers?| figures?)?"
    r"(?: even| actually| really)? mean$"
)
ASKING = frozenset("what which how explain describe tell show help whats".split())
USING = frozenset(
    "do use using work works working options features purpose about possible start begin does "
    "kosh stuff things thing for page screen".split()
)
PAYING_IN = re.compile(
    r"\b(?:pay|paying|paid|put|putting|chip|chipping|chipped|throw|throwing|threw|kick|kicking|"
    r"kicked) in\b"
)
HYPOTHETICAL = frozenset(
    "if suppose try use make change set put invest compare test save saving would".split()
)
# Words for working a control, and for what it changes.
ASKED_HOW = GROUPS["where"] | {"how"}
ADJUSTING = frozenset("change adjust edit alter set type enter move pick choose".split())
ADJUSTED = frozenset(
    "percent percentage percentages size slider price prices drop fall rise weight weights monthly "
    "date return here it".split()
)
EXPLORE_CONTROLS: dict[str, ElementId] = {
    "price": "explore.prices",
    "mix": "explore.mix",
    "goal": "explore.goal",
}
# “Can we go back to where I was?”, “go back to what we were looking at”.
WHERE_I_WAS = re.compile(
    r"\b(?:back|return) to (?:where|what|the (?:page|one|screen)) (?:that )?(?:i|we) (?:was|were)"
    r"(?: (?:on|at|in|before|earlier|just now|looking at|doing|reading))*$"
)
EITHER = re.compile(r"\b(?:or|versus|vs\.?|against|compared (?:to|with))\b", re.I)
COMPARED = re.compile(r"\b(?:or|versus|vs\.?|against|with|and|to)\b", re.I)
# “If I start with 3 lakh” is what is there already, never a monthly amount.
BEGINNING = re.compile(
    r"\b(?:start(?:ed|ing)?|begin(?:ning)?|began)(?: (?:it|off|out))? (?:with|from|at)\b|"
    r"\balready (?:had|have|saved)\b"
)
ADDING = frozenset("add adds adding added".split())
EXPLICIT_MORE = GROUPS["more"] - ADDING | GROUPS["less"] | GROUPS["instead"]
COUNTS = {1: "one", 2: "two", 3: "three", 4: "four"}
ENTERING = frozenset("add enter import upload record type log put write create new start".split())
# What a person puts in their own book, in the words they use for it.
OWN_RECORDS = GROUPS["holding"] | frozenset(
    "record records statement statements balance balances cash csv portfolio broker own".split()
)
OTHER_FORMS: tuple[ElementId, ...] = ("sources.documents", "journal.compose")
# What follows these is theirs to write, so it needn’t be understood.
NOTING = ("write down", "note down", "jot down", "make a note", "keep a note", "write about")
# Asking for what was written, with or without naming the Journal.
RECALLING = (
    "been writing",
    "i been noting",
    "did i write",
    "have i written",
    "what i wrote",
    "my last entry",
    "my latest entry",
    "my entries",
    "my notes",
    "private notes",
    "my diary",
)
# Asking about the assistant itself: where questions go, what is kept and how answers read.
MODELS = frozenset("ai model hosted groq cloud online".split())
SWITCHED = frozenset(
    "off turned enabled disabled connected working using use uses status running active why "
    "cant wont".split()
)
OWN_DATA = frozenset(
    "data information records portfolio questions chats privacy details type typed write "
    "ask".split()
)
LEAVING = frozenset(
    "sent send sends sending share shared sharing leave leaves private privacy secret safe store "
    "stored upload uploaded anywhere someone anyone else see sees kept where who go goes".split()
)
DELETING = frozenset("delete deleting erase forget remove wipe clear".split())
KEPT = frozenset(
    "chat chats conversation conversations memory answers answer data history note everything all "
    "saved about what know".split()
)
LASTING = ("from now on", "every time", "always", "by default", "in future")
RECORDING = ENTERING - {"put", "start", "import", "upload"}
AIMING = frozenset(
    "save saving saved need needs want goal target reach raise collect afford buy have aim "
    "aside".split()
)
TITLED = re.compile(r"\bfor (?:an? |my |our |the )?((?!date\b)[a-z]+(?: (?!date\b)[a-z]+)?)")
SETTING = ENTERING | frozenset("set make edit change update".split())
# In an empty book, each of these pages explains how to begin in one place. The rest of what they
# usually show isn't there yet, except the places that say what is missing.
BEGIN: dict[RouteId, ElementId] = {"overview": "overview.value", "scenario": "explore.prices"}
FIRST_STEP = "Add a balance or a statement in Sources, and it can start from there."
EMPTY_PLACES: frozenset[ElementId] = frozenset({"overview.goal", "explore.mix", "explore.goal"})
FIGURES = frozenset(
    "number numbers figure figures value values balance balances amount amounts total totals data "
    "come came coming".split()
)
RECENT = frozenset("any latest new today recent recently current about out happening".split())
# “Show me” opens these, because the chat has nothing better to show than the place itself.
SHOWN = frozenset({"sources.records", "sources.documents", "sources.research", "ai.threads"})
NO_SIZE: dict[str, None] = {"amount": None, "portion": None}
GENERIC_NAME_WORDS = frozenset("sample broad short duration fund ordinary shares holding".split())
SAME_FOR_THE_REST = re.compile(
    r"\b(?:(?:keep|keeping|leave|leaving|with|holding|assuming|and|but|while)\s+)?"
    r"(?:everything|all|anything|the rest|the others?)(?:\s+(?:else|other things))?\s+"
    r"(?:(?:stays?|staying|remains?|remaining|being|is|held|kept)\s+)?(?:the\s+)?"
    r"(?:same|equal|unchanged|constant|fixed|still|as is)\b"
)

# “Half gold, half equity” leaves out the “in” that other shares come with.
HALVES = re.compile(
    r"\bhalf (?!an? |the |my |of |in |into |and )(\w+)(,? (?:and )?)half (?!in\b)", re.I
)
UNITS = re.compile(r"\b(\d+(?:\.\d+)?) (?:units?|shares?)\b")


class Planner:
    def __init__(
        self,
        question: str,
        toolbox: Toolbox,
        *,
        depth: Depth,
        focus: Focus | None = None,
        scenario: ScenarioInputs | None = None,
        asked_on: RouteId | None = None,
        explained: Sequence[Idea] = (),
        last: str | None = None,
        tried: Sequence[ScenarioInputs] = (),
        ways: Sequence[GoalInputs] = (),
        nested: bool = False,
    ):
        question = HALVES.sub(r"50% in \1\g<2>50% in ", question)
        self.nested = nested  # half of a longer request, so it isn't split again
        self.question, self.toolbox, self.depth = question, toolbox, depth
        self.explained, self.last = explained, last
        self.tried, self.ways = tried, ways
        self.workspace: WorkspaceContext = toolbox.workspace
        self.focus = focus
        # After moving to another page, “this” means what that page shows.
        self.arrived = focus is None or asked_on != self.workspace.route
        # On Explore the preview on screen is the current one. Elsewhere, use the conversation's.
        on_screen = self.workspace.scenario if self.workspace.route == "scenario" else None
        self.scenario = on_screen or scenario or self.workspace.scenario
        trading = self._practising() or (focus and focus.kind == "practice")
        self.u: Utterance = understand(question, practice.VOCABULARY if trading else frozenset())
        self.route = longest(self.u.words, ROUTE_ALIASES)
        self.element = longest(self.u.words, ELEMENT_ALIASES)
        self._pick_up_what_if()
        self._follow_selection()

    def _pick_up_what_if(self) -> None:
        """“Make it 30%” or “compare it with 25%” after opening a page means the last what-if."""
        if self.focus is None or self.focus.kind not in {"route", "journal"} or not self.scenario:
            return
        sized = self.u.percents or self.u.numbers or self.u.amounts
        beside = bool(journey.BESIDE & set(self.u.words))
        if not (sized and (beside or self.u.any("that")) or beside and self.u.any("that")):
            return
        if isinstance(self.scenario, PriceInputs):
            moved = list(self.scenario.moves)
            self.focus = Focus(kind="price", instruments=moved)
        elif isinstance(self.scenario, GoalInputs):
            self.focus = journey.GOAL

    def _follow_selection(self) -> None:
        """“This” can mean the holding picked on the page, unless the chat has a subject already."""
        picked = self.workspace.instrument
        open_subject = self.focus is None or self.focus.kind in {"route", "concept"}
        points = self.u.any("that") and (open_subject or self.arrived)
        if picked and (points or "selected" in self.u.words):
            if any(row["instrument"] == picked for row in self._investments()):
                self.focus = Focus(kind="holding", instruments=[picked])

    # Shared checks -----------------------------------------------------------

    def _alias_words(self, *, elements: bool = True) -> frozenset[str]:
        aliases: list[tuple[str, ...]] = list(ROUTE_ALIASES)
        if elements:
            aliases += list(ELEMENT_ALIASES)
        return frozenset(word for alias in aliases for word in alias)

    def _named_words(self) -> frozenset[str]:
        names = [short_name(row["instrument"]).lower() for row in self._investments()]
        return frozenset(word for name in names for word in name.split())

    def _only(self, *known: frozenset[str]) -> bool:
        return not self.u.unexplained(*known)

    def _practising(self) -> bool:
        """The practice account is on screen, or behind the full view of the chat."""
        return self.workspace.route == "paper" or self.workspace.practice is not None

    def _kind(self) -> str | None:
        return self.focus.kind if self.focus else None

    # Frames ------------------------------------------------------------------

    def greeting(self) -> Reply | None:
        thanks = {"thanks", "thank", "cheers"} & set(self.u.words)
        known = (GREETING, PLEASED, GROUPS["that"]) if thanks else (GREETING,)
        if not set(self.u.words) & GREETING or not self._only(*known):
            return None
        page = PAGES[self.workspace.route]
        return Reply(
            "greeting",
            [
                block(
                    "education",
                    "You’re welcome."
                    if thanks
                    else "Bye. Your chats stay here for next time."
                    if {"bye", "goodbye"} & set(self.u.words)
                    else f"Hello. You’re on {page.title}. {page.purpose}",
                )
            ],
            focus=self.focus or Focus(kind="route", route=self.workspace.route),
            suggestions=[chip("What can I do here?"), chip("Show me an example")],
        )

    def undo(self) -> Reply | None:
        back = self.u.said("how it was", "as it was", "start over", "start again", "never mind")
        if not back and (
            not self.u.has("undo")
            or not self._only(
                GROUPS["undo"],
                GROUPS["result"],
                GROUPS["that"],
                GROUPS["where"],
                frozenset({"change"}),
            )
        ):
            return None
        if self.scenario is None:
            return Reply(
                "undo",
                [block("education", "There is no preview open, so there is nothing to undo.")],
                focus=self.focus,
            )
        self.toolbox.call("clear_scenario")
        return Reply(
            "undo",
            [
                block(
                    "education",
                    "That drops the what-if and goes back to your recorded balances. Nothing had "
                    "been saved.",
                )
            ],
            routing="local_action",
            focus=self.focus,
            scenario_cleared=True,
        )

    def _form(self, *extra: frozenset[str]) -> ElementId | None:
        """The form that “add a holding”, “write an entry” or “set a goal” is asking for."""
        spoken = set(self.u.words)
        if self.u.percents or self.u.amounts or self.u.numbers:
            return None
        goal = words_for("overview.goal")
        if self.element == "overview.goal" and spoken & SETTING:
            return self.element if self._only(SETTING, goal, *extra) else None
        if not spoken & ENTERING:
            return None
        if "rule" in spoken and self._only(ENTERING, frozenset({"rule", "own", "trading"})):
            return "lab.rules"
        # “Upload” names the records form by itself, but “upload a factsheet” is about documents.
        objects = tuple(word for word in self.u.words if word not in ENTERING)
        named = {self.element, longest(objects, ELEMENT_ALIASES)}
        element: ElementId = next((form for form in OTHER_FORMS if form in named), "sources.add")
        known = words_for(element) | (OWN_RECORDS if element == "sources.add" else frozenset())
        if not spoken & known or not self._only(ENTERING, known, frozenset({"another"}), *extra):
            return None
        return element

    def enter(self) -> Reply | None:
        """Putting something in the book is the person's job, so the right form opens for them."""
        asks = self.u.said("how do i", "how can i", "how to", "where", "did i", "have i")
        if self.u.said(*NOTING) and not asks:
            return self._point_at("journal.compose")
        element = self._form(GROUPS["where"], frozenset({"what"}))
        return self._point_at(element) if element else None

    def journal(self) -> Reply | None:
        about_journal = self.route == "journal" or (
            self._kind() == "journal" and self.u.any("that") and self.route is None
        )
        on_journal = self.workspace.route == "journal" and self.route is None
        readers = {"you", "ai", "kosh", "assistant", "model", "groq", "anyone"} & set(self.u.words)
        recalls = self.u.said(*RECALLING)
        wants_contents = (
            recalls
            or self.u.any("read")
            or self.u.said("whats in", "what is in", "look through", "based on", "according to")
            or bool(readers and {"see", "view", "look", "access"} & set(self.u.words))
            or bool({"encode", "database", "dump", "print", "copy", "quote"} & set(self.u.words))
        )
        how_to = self.u.said("how do i", "how can i", "where do i", "help me")
        if not wants_contents or how_to or not (about_journal or on_journal or recalls):
            return None
        gist = {"points", "recap", "takeaways", "themes", "entries"} & set(self.u.words)
        named = about_journal or recalls or gist or self.u.any("that") or self.u.said("page")
        if not named:
            return None
        here = self.workspace.route == "journal"
        return Reply(
            "journal",
            [
                block(
                    "limitation",
                    "I can’t read or summarise your Journal. Your entries stay on this device and "
                    "are never part of what I can see.",
                ),
                block(
                    "education",
                    "You can compare a decision with an earlier one on the Journal page yourself."
                    if here
                    else "I can take you to the page if you want to read them yourself.",
                ),
            ],
            focus=Focus(kind="journal", route="journal"),
            suggestions=[] if here else [chip("Open my Journal")],
        )

    def view(self) -> Reply | None:
        wanted = next((VIEW_WORDS[w] for w in self.u.words if w in VIEW_WORDS), None)
        if wanted is None or not self.u.any("see", "go") or self.workspace.route == "scenario":
            return None
        if not self._only(
            frozenset(VIEW_WORDS),
            GROUPS["see"],
            GROUPS["go"],
            GROUPS["that"],
            frozenset({"chart", "as", "instead", "holdings", "allocation"}),
        ):
            return None
        self.toolbox.call("select_view", view=wanted)
        return Reply(
            "view",
            [block("education", f"The {wanted} view shows the same recorded balances.")],
            routing="local_action",
            focus=Focus(kind="route", route="overview", element="overview.allocation"),
        )

    def show_result(self) -> Reply | None:
        placed = "put" in self.u.words and "page" in self.u.words
        if (
            self.scenario is None
            or not (self.u.any("see", "go") or placed)
            or not self.u.any("result", "that")
        ):
            return None
        if self._kind() == "strategy" or (self.workspace.test and self.arrived):
            return None
        if self.u.any("where", "undo", "example") or self.route not in {None, "scenario"}:
            return None
        if self.route is None and not self._only(
            GROUPS["see"],
            GROUPS["go"],
            GROUPS["result"],
            GROUPS["that"],
            frozenset({"chart", "visual", "visually", "picture", "both", "together", "put"}),
        ):
            return None
        if {"both", "together"} & set(self.u.words) and (moves := thread.together(self)):
            self._price([moves])
            self.scenario = PriceInputs(moves={k: percent_text(v) for k, v in moves.items()})
        return self.show()

    def show(self) -> Reply:
        """Put the current what-if on Explore, and say which one it is."""
        assert self.scenario is not None
        self.toolbox.call("show_scenario", inputs=self.scenario.model_dump())
        subject = "the same mix"
        if isinstance(self.scenario, PriceInputs):
            subject = moved_names(self.scenario.moves)
        elif isinstance(self.scenario, GoalInputs):
            by = long_date(self.scenario.target_date)
            subject = f"{inr(self.scenario.monthly)} a month until {by}"
        return Reply(
            "show_result",
            [
                block(
                    "education",
                    f"Explore shows {subject} next to what you have now, and you can "
                    "change the numbers there. Your records stay as they are.",
                )
            ],
            routing="local_action",
            focus=self.focus,
            scenario=self.scenario,
            suggestions=[chip("Undo that preview")],
        )

    def both(self) -> Reply | None:
        cases = self.u.said("both cases", "two cases", "each case", "both ways", "either way")
        wants = cases or (self.u.has("both") and self._kind() == "example")
        if not wants or self.u.percents or self.u.any("holding"):
            return None
        if self._kind() == "example" and self.focus:
            amount = abs(Decimal(self.focus.percents[0])) if self.focus.percents else Decimal(20)
            return self._example([-amount, amount])
        if self._kind() == "price" and self.focus and isinstance(self.scenario, PriceInputs):
            amount = max(abs(Decimal(p)) for p in self.scenario.moves.values())
            return self._price([dict.fromkeys(self.scenario.moves, s * amount) for s in (-1, 1)])
        return None

    def locate(self) -> Reply | None:
        asks_where = "where" in self.u.words or bool(
            {"highlight", "locate", "point"} & set(self.u.words)
        )
        how = self.u.said("how do i", "how can i", "how to") and self._adjusting()
        if not (asks_where or how) or "if" in self.u.words:
            return None
        if {"come", "came", "coming"} & set(self.u.words) and self.workspace.route != "lab":
            if self._only(GROUPS["where"], GROUPS["that"], GROUPS["every"], FIGURES):
                return self._point_at("sources.records")
            return None
        element: ElementId | None = self.element
        if element is None and self.route is None and self._adjusting():
            control = EXPLORE_CONTROLS[self.scenario.kind if self.scenario else "price"]
            reply = self._point_at(control)
            if self.scenario and self.focus:  # still the subject of the next question
                reply.focus, reply.scenario = self.focus, self.scenario
            return reply
        if element is None and self.route is None:
            if not self._only(
                GROUPS["where"], GROUPS["see"], GROUPS["that"], USING, GROUPS["read"]
            ):
                return None
            if self.focus and self.focus.element:
                element = self.focus.element
            else:
                page = (self.focus.route if self.focus else None) or self.workspace.route
                element = PAGES[page].elements[0]
        if element is None and self.route is not None:
            element = PAGES[self.route].elements[0]
        assert element is not None
        return self._point_at(element)

    def _adjusting(self) -> bool:
        """“Where do I change the percentage?” means the control for the what-if on Explore."""
        words = set(self.u.words)
        return (
            self.workspace.route == "scenario"
            and bool(words & ADJUSTING)
            and self._only(ASKED_HOW, GROUPS["that"], ADJUSTING, ADJUSTED, USING, FIGURES)
        )

    def _point_at(self, element: ElementId) -> Reply:
        entry = ELEMENTS[element]
        if entry.route == "paper" and self.toolbox.practice_account() is None:
            return self._no_practice()
        if entry.empty and self.toolbox.empty:
            place = element if element in EMPTY_PLACES else BEGIN[entry.route]
            self.toolbox.call("focus_element", element=place)
            return self._records_first(entry.empty, Focus(kind="route", element=element))
        self.toolbox.call("focus_element", element=element)
        return Reply(
            "locate",
            [block("education", entry.steps)],
            routing="local_action",
            focus=Focus(kind="route", route=entry.route, element=element),
            suggestions=[chip(entry.ask)] if entry.ask else [],
        )

    def _records_first(self, reason: str, focus: Focus | None = None) -> Reply:
        """In an empty book, most questions have the same answer: record something first."""
        return Reply(
            "records_first",
            [
                block("unknown", reason),
                block("education", FIRST_STEP),
            ],
            routing="local_action" if focus else "local_guide",
            focus=focus or self.focus,
            suggestions=[chip("Add a balance"), chip("Show me an example")],
        )

    def navigate(self) -> Reply | None:
        words = self.u.words
        if {"dont", "not"} & set(words) or self.u.percents or self.u.amounts or self.u.numbers:
            return None
        returning = WHERE_I_WAS.search(self.u.text)
        if (self.u.has("back") or returning) and self.route is None and self.element is None:
            if not returning and not self._only(
                GROUPS["back"], GROUPS["go"], GROUPS["see"], GROUPS["that"]
            ):
                return None
            earlier = self.workspace.previous_route
            if earlier is None:
                return Reply(
                    "navigate",
                    [
                        block(
                            "education",
                            "This is the first page you opened, so there is no page to go back to.",
                        )
                    ],
                )
            return self._open(earlier)
        pointed = "there" in words or (self._kind() == "journal" and "it" in words)
        there = pointed and self.u.any("go") and self.focus and self.focus.route
        if there and self.focus and self.focus.route and self.route is None:
            return self._open(self.focus.route)
        if self.route is None and self.element is None:
            return None
        movement = GROUPS["go"] | GROUPS["see"] | GROUPS["back"]
        # “Past conversations” names the list, though “conversations” alone names the page.
        listed = self.element == "ai.threads"
        alias_words = self._alias_words(elements=self.route is None or listed or self.u.any("go"))
        moves = self.u.any("go", "see", "back")
        bare = self.route is not None and self._only(alias_words) and len(words) <= 4
        directly = re.search(
            r"\b(?:take|bring|go|get|open|switch|navigate|jump|head|return)\b(?: me| us)?"
            r"(?: back)?(?: over)?(?: to| into)?(?: the| my| our)? (\w+(?: \w+){0,3})$|"
            r"\b(?:take|bring|navigate|switch|return|head|jump|go)\b(?: me| us)?(?: back)?"
            r"(?: over)? (?:to|into)(?: the| my| our)? (\w+(?: \w+){0,2})",
            self.u.text,
        )
        target = next((g for g in directly.groups() if g), "") if directly else ""
        start = tuple(word for word in target.split() if word not in {"the", "my"})
        direct_route = next(
            (ROUTE_ALIASES[start[:n]] for n in (3, 2, 1) if start[:n] in ROUTE_ALIASES), None
        )
        if direct_route is not None:
            if self.element is not None and ELEMENTS[self.element].route == direct_route:
                return self._point_at(self.element)
            return self._open(direct_route)
        if not (bare or (moves and self._only(movement, alias_words, frozenset({"up"})))):
            return None
        opens = self.u.any("go") or (self.u.any("see") and self.element in SHOWN)
        if self.element is not None and opens and (self.route is None or listed):
            return self._point_at(self.element)
        return self._open(self.route) if self.route is not None else None

    def forecast(self) -> Reply | None:
        """“Will it go up?” has no honest answer, but a what-if does."""
        words = set(self.u.words)
        moves = self.u.any("rise", "fall") or bool({"crash", "recover"} & words)
        moves = moves or bool({"best", "worst", "win"} & words and self.u.has("holding"))
        if "will" not in words or "if" in words or not moves or self.u.any("goal", "monthly"):
            return None
        sized = self.u.percents and re.search(r"\d", self.question)  # “double” is no size
        if self._practising() or sized or self.u.amounts:
            return None
        return Reply(
            "forecast",
            [
                block(
                    "limitation",
                    "Nobody can know that, and Kosh doesn’t predict prices. I can show what a rise "
                    "or a fall would do to your total.",
                )
            ],
            focus=self.focus,
            scenario=self.scenario,
            suggestions=[
                chip("What if my largest investment fell by 10%?"),
                chip("What if everything rose by 10%?"),
            ],
        )

    def reading(self) -> Reply | None:
        """The chat never fetches news. It opens the page where the person can."""
        if self.element != "sources.research":
            return None
        held = {
            word
            for row in self._investments()
            for word in re.findall(r"[a-z]+", short_name(row["instrument"]).lower())
        }
        known = words_for("sources.research") | GROUPS["read"] | frozenset(held)
        known |= GROUPS["holding"] | {"portfolio"}
        unknown = self.u.unexplained(ASKING, RECENT, known)
        reply_to = " ".join(unknown)
        if not unknown:
            return self._point_at("sources.research")
        # “Any news about Tesla?” when the book doesn't hold it.
        if len(unknown) > 3 or not re.search(rf"\b(?:about|on|for) {reply_to}$", self.u.text):
            return None
        reply = self._point_at("sources.research")
        reply.blocks.insert(
            0, block("limitation", "Kosh only looks for news about companies in your book.")
        )
        return reply

    def _open(self, route: RouteId) -> Reply:
        page = PAGES[route]
        talked_about = self.focus.test if self.focus and self._kind() == "strategy" else None
        if route == "lab" and talked_about and self.workspace.route != "lab":
            return self._strategy(studio.Asked("result", show=True), talked_about)
        focus = Focus(kind="journal" if route == "journal" else "route", route=route)
        if route == self.workspace.route:
            element = page.elements[0]
            self.toolbox.call("focus_element", element=element)
            text = f"You’re already on {page.title}. {ELEMENTS[element].steps}"
        else:
            self.toolbox.call("navigate", route=route)
            text = page.purpose
        return Reply(
            "navigate",
            [block("education", text)],
            routing="local_action",
            focus=focus,
            suggestions=[]
            if route in {"journal", "ai"}
            else [chip("What can I do here?"), chip("Show me an example")],
        )

    def about_kosh(self) -> Reply | None:
        """The assistant's own settings: where questions go, what is kept, how answers read."""
        u, words = self.u, set(self.u.words)
        if u.percents or u.amounts or self.route not in {None, "profile"}:
            return None
        how = self.u.said("how do i", "how can i", "how to")
        if words & DELETING and words & KEPT and self._only(DELETING, KEPT, ASKING):
            return self._point_at("profile.memory") if not how else None
        lasting = u.said(*LASTING) and u.any("simple", "less", "more", "explain")
        style = frozenset("detailed detail simple short shorter long longer brief".split())
        spoken = frozenset("preferences answers explanations how much are".split())
        editing = words & (SETTING | {"adjust"}) and words & (spoken - {"how", "much", "are"})
        if lasting or (editing and self._only(SETTING, spoken, style)):
            return self._point_at("profile.preferences")
        switched = words & MODELS and words & (SWITCHED | {"on"})
        if words & MODELS and "status" in words and u.any("see", "go"):
            return self._point_at("profile.ai")
        if switched and self._only(MODELS, SWITCHED, ASKING, frozenset({"now", "you", "not"})):
            told = (
                "Settings shows whether a hosted model is connected right now, and why. Without "
                "one I can still look things up, work out what-ifs and move you around."
            )
            return self._told_about_kosh(told)
        about_me = u.said(
            "know about me", "have about me", "have on me", "store about me", "can you see"
        )
        leaving = words & LEAVING and self._only(OWN_DATA, LEAVING, ASKING, MODELS)
        if about_me or (words & OWN_DATA and leaving):
            told = (
                "Your records, Journal and documents stay on this computer. A question goes to a "
                "hosted model only if you allow it, and only from the fictional sample book."
            )
            return self._told_about_kosh(told)
        return None

    def _told_about_kosh(self, text: str) -> Reply:
        return Reply(
            "about_kosh",
            [block("education", text)],
            focus=Focus(kind="route", route="profile", element="profile.ai"),
            suggestions=[chip("Show me the AI status")],
        )

    def meant(self) -> Reply | None:
        """“What does that mean?” is about the last answer, or the page if there is none."""
        about_answer = self.focus is not None and (
            self.focus.kind != "route" or self.last in {*TOTALS, "goal_status"}
        )
        return self.simpler() if about_answer and MEANING.search(self.u.text) else None

    def simpler(self) -> Reply | None:
        lost = self.u.any("explain") and bool(
            {"dont", "didnt", "not", "again", "properly", "confused", "confusing", "unclear"}
            & set(self.u.words)
        )
        lost = lost or self.u.said("dont get it", "dont get this", "dont get that", "im lost")
        lost = lost or self.u.said("no idea what", "looking at", "makes no sense", "over my head")
        lost = lost or bool(MEANING.search(self.u.text))
        if not (self.u.has("simple") or lost):
            return None
        if self.u.any("example", "largest", "smallest") or self.u.percents or self.u.amounts:
            return None
        if self.route is not None or self.element is not None:
            return None
        if self.concept_name() and (told := self.concept()):
            return told  # “explain drawdown like I’m five” names its own subject
        self.depth = "simple"
        if {"own", "hold", "portfolio", "invested"} & set(self.u.words) and not self.u.has("that"):
            return everyday.overview(self)  # it names its own subject too
        if self.last == "goal_status" and self.toolbox.state["active_goal"]:
            return self._goal_status()
        if self.last in TOTALS and (plain := everyday.plainly(self)):
            return plain
        focus = self.focus or Focus(kind="route", route=self.workspace.route)
        if focus.kind == "example":
            return self._example([Decimal(p) for p in focus.percents] or [DEFAULT_PERCENT])
        if focus.kind == "price" and isinstance(self.scenario, PriceInputs):
            return self._price([{k: Decimal(v) for k, v in self.scenario.moves.items()}])
        if focus.kind == "goal" and isinstance(self.scenario, GoalInputs):
            return self._goal(self.scenario, focus)
        if focus.kind == "mix" and isinstance(self.scenario, MixInputs):
            return self._mix(self.scenario.weights, focus.instruments)
        if focus.kind == "concept" and focus.concept in CONCEPTS:
            concept = CONCEPTS[focus.concept]
            return Reply(
                "simpler",
                [block("education", concept.simple)],
                focus=focus,
                suggestions=[chip("Give me an example")],
            )
        if focus.kind == "route" and focus.route:
            if focus.element in ELEMENT_EXAMPLES:
                return self._element_example(focus.element)
            if lost:
                return self._page_example(focus.route)
            page = PAGES[focus.route]
            return Reply(
                "simpler",
                [block("education", page.simple)],
                focus=focus,
                suggestions=[chip("Show me an example")],
            )
        return None

    def example(self) -> Reply | None:
        numbers = self.u.said("with numbers", "with some numbers", "with real numbers")
        if not (self.u.has("example") or numbers) or self.u.any("order"):
            return None
        concept = longest(self.u.words, CONCEPT_NAMES)
        if concept is None and self._kind() == "concept" and self.focus:
            concept = self.focus.concept
        if concept in CONCEPTS:
            assert concept is not None
            entry = CONCEPTS[concept]
            return Reply(
                "example",
                [
                    block("education", entry.example),
                    block("education", "These numbers are made up."),
                ],
                focus=Focus(kind="concept", concept=concept),
                suggestions=[chip("Make that simpler")],
            )
        if self.u.percents:
            return self._example(self._signed(self.u.percents[:1], default_fall=True))
        if self.route is not None:
            return self._page_example(self.route)
        if self.element in ELEMENT_EXAMPLES:
            return self._element_example(self.element)
        if self._kind() in {"example", "price", "ranking", "holding"}:
            return self._example([DEFAULT_PERCENT])
        if self._kind() == "route" and self.focus and self.focus.route:
            return self._page_example(self.focus.route)
        return self._page_example("lab" if self._kind() == "strategy" else self.workspace.route)

    def _page_example(self, route: RouteId) -> Reply:
        if route not in PAGE_EXAMPLES:
            return self._example([DEFAULT_PERCENT], intro=route)
        return self._told(PAGE_EXAMPLES[route], PAGES[route].elements[0])

    def _element_example(self, element: ElementId) -> Reply:
        return self._told(ELEMENT_EXAMPLES[element], element)

    def _told(self, example: Example, element: ElementId) -> Reply:
        simple = self.depth == "simple" and not self.u.has("example")
        return Reply(
            "example",
            [
                block("education", example.simple if simple else example.text),
                block("education", "This is a made-up example."),
            ],
            focus=Focus(kind="route", route=ELEMENTS[element].route, element=element),
            suggestions=[
                *([] if simple else [chip("Make that simpler")]),
                chip("Show me where"),
            ],
        )

    def _example(self, percents: list[Decimal], intro: RouteId | None = None) -> Reply:
        card = self.toolbox.call("show_example", percents=[percent_text(p) for p in percents])
        blocks = example_blocks(card, self.depth)
        if intro is not None and self.depth != "simple":
            blocks.insert(0, block("education", PAGES[intro].purpose))
        return Reply(
            "example",
            blocks,
            focus=Focus(
                kind="example",
                route="scenario",
                element="explore.prices",
                percents=[percent_text(p) for p in percents],
            ),
            suggestions=[
                *([] if self.depth == "simple" else [chip("Simpler", "Make that simpler")]),
                *([] if len(percents) == 2 else [chip("Both cases", "Show both cases")]),
                chip("With my holdings", "What if my largest investment fell by 10%?"),
            ],
        )

    def why(self) -> Reply | None:
        known = (
            GROUPS["why"],
            GROUPS["that"],
            GROUPS["result"],
            GROUPS["see"],
            GROUPS["explain"],
            USING,
            frozenset(
                {
                    "calculated",
                    "worked",
                    "out",
                    "number",
                    "numbers",
                    "maths",
                    "math",
                    "come",
                    "came",
                    "reason",
                }
            ),
        )
        if not self.u.has("why") or self.focus is None:
            return None
        if self.u.percents or self.u.numbers and "why" not in self.u.words:
            return None  # “How about 30?” is another size
        if "why" not in self.u.words and not self._only(*known):
            return None
        if self.u.any("order", "largest", "smallest") or self.route or self.element:
            return None
        text = None
        if self.focus.kind == "price" and isinstance(self.scenario, PriceInputs):
            card = self.toolbox.call("simulate_market_shock", cases=[self.scenario.moves])
            text = price_working(card)
        elif self.focus.kind == "mix" and isinstance(self.scenario, MixInputs):
            card = self.toolbox.call("compare_allocation", weights=self.scenario.weights)
            text = mix.working(card, self.focus.instruments)
        elif self.focus.kind == "example":
            card = self.toolbox.call("show_example", percents=self.focus.percents[:1])
            text = example_working(card)
        elif self.focus.kind == "goal" and isinstance(self.scenario, GoalInputs):
            card = self.toolbox.call(
                "simulate_goal_path", **self.scenario.model_dump(exclude={"kind"})
            )
            text = goal_working(card)
        elif self.focus.kind == "goal" and self.scenario is None:
            text = goal_working(self.toolbox.call("get_goal"))
        elif self.focus.kind == "ranking":
            text = (
                "I multiply the units you hold by the last recorded price of each investment, then "
                "sort the results. Anything without a price is left out, and cash is kept apart."
            )
        elif self.focus.kind == "holding":
            card = self.toolbox.call("find_holding", instrument=self.focus.instruments[0])
            text = holding_working(card)
        elif self.focus.element == "overview.value" and self._only(*known, frozenset({"not"})):
            card = self.toolbox.call("get_performance")
            text = " ".join(part.text for part in performance_blocks(card, [])[:1])
        if text is None:
            return None
        return Reply(
            "why",
            [block("computed_result", text)],
            routing="local_calculation",
            focus=self.focus,
            scenario=self.scenario,
        )

    # Holdings ----------------------------------------------------------------

    def _investments(self) -> list[dict[str, Any]]:
        return [row for row in self.toolbox.state["allocation"] if row["instrument"] != CASH]

    def _named(self, words: tuple[str, ...], raw: str) -> list[str]:
        """Holdings the person wrote out, by verified name or by identifier."""
        found = []
        for row in self._investments():
            identity = row["instrument"]
            name = short_name(identity).lower()
            distinctive = set(re.findall(r"[a-z]{3,}", name)) - GENERIC_NAME_WORDS
            if identity.removeprefix("ISIN:").lower() in raw.lower() or (
                not re.search(r"\d", name) and distinctive & set(words)
            ):
                found.append(identity)
        return found

    def _choose(self, words: tuple[str, ...], raw: str) -> list[str]:
        """The holdings a phrase points at. An explicit name beats a pronoun."""
        named = self._named(words, raw)
        if named:
            return named
        present, rows = set(words), self._investments()
        everyone = [row["instrument"] for row in rows if row["value"] is not None]
        pool = self.focus.instruments if self.focus and self.focus.instruments else []
        pool = [item for item in pool if item in everyone] or everyone
        if present & GROUPS["both"]:
            return pool[:2] if len(pool) >= 2 else everyone[:2]
        if present & (GROUPS["largest"] | GROUPS["smallest"]):
            order = "largest" if present & GROUPS["largest"] else "smallest"
            priced = [row for row in rows if row["value"] is not None]
            priced.sort(key=lambda row: decimal(row["value"]), reverse=order == "largest")
            return [priced[0]["instrument"]] if priced else []
        if present & GROUPS["every"]:
            return everyone
        current = list(self.scenario.moves) if isinstance(self.scenario, PriceInputs) else []
        if present & GROUPS["other"]:
            rest = [item for item in everyone if item not in (current or pool[:1])]
            return rest if len(rest) == 1 else []
        if present & GROUPS["second"] and len(pool) > 1:
            return [pool[1]]
        if present & GROUPS["first"] and pool:
            return [pool[0]]
        if current and self._kind() == "price":
            return current
        named_before = self.focus.instruments if self.focus else []
        if self.focus and self.focus.kind in {"ranking", "holding"} and named_before:
            return named_before[:1]
        # “That one” after an answer that named a single holding, whatever it was about.
        if len(named_before) == 1 and present & (GROUPS["that"] | {"one"}):
            return named_before
        return everyone if len(everyone) == 1 else []

    def _signed(self, percents: tuple[Decimal, ...], *, default_fall: bool) -> list[Decimal]:
        """Give a bare percentage a direction from the words, then from the previous case."""
        value = percents[0]
        if value < 0 or (self.u.has("fall") and not self.u.has("rise")):
            return [-abs(value)]
        if self.u.has("rise") and not self.u.has("fall"):
            return [value]
        earlier: list[Decimal] = []
        if self._kind() == "example" and self.focus:
            earlier = [Decimal(p) for p in self.focus.percents]
        elif isinstance(self.scenario, PriceInputs):
            earlier = [Decimal(next(iter(self.scenario.moves.values())))]
        elif self.focus and self.focus.awaiting == "percent":
            earlier = [Decimal(p) for p in self.focus.percents]
        if earlier:
            return [value if old > 0 else -value for old in earlier]
        return [-value] if default_fall else [-value, value]

    def price(self) -> Reply | None:
        u = self.u
        if u.any("rate", "goal", "monthly", "yearly") or u.amounts or u.date:
            return None
        if self._kind() == "goal" and not u.has("holding") and not self._names_a_holding():
            return None
        if scaled := self._scaled():
            return scaled
        text = SAME_FOR_THE_REST.sub(" ", u.text)
        words = tuple(text.split())
        direction = u.any("fall", "rise")
        bare = len(u.numbers) == 1 and 0 < u.numbers[0] <= 100 and self._bare_size()
        if (
            u.numbers
            and not u.percents
            and (bare or (self.focus and self.focus.awaiting == "percent"))
        ):
            percents: tuple[Decimal, ...] = u.numbers[:1]
        else:
            percents = self._sized()
        if self._kind() == "example" and percents and not self._names_something(words):
            return self._example(self._signed(percents, default_fall=True))
        if self.focus and self.focus.awaiting == "holding" and self.focus.percents and not percents:
            # “Infosys” or “the smaller one” completes the earlier request. A question replaces it.
            chosen = [] if self._starts_over(words) else self._choose(words, self.question)
            if chosen:
                return self._price([dict.fromkeys(chosen, Decimal(p)) for p in self.focus.percents])
            return None
        if not percents:
            if len(clauses := self._clauses()) > 1:
                return self._price([dict(clauses)])
            return self._price_without_number(words, direction)
        if not direction and not isinstance(self.scenario, PriceInputs):
            asks = {"what", "if", "suppose", "try", "move", "moves", "moved", "changes", "changed"}
            if not (asks & set(words)) and self._kind() not in {"holding", "ranking"}:
                return None
        if any(abs(p) != p.quantize(Decimal("0.01")).copy_abs() for p in percents):
            raise DomainError("Use a percentage with up to two decimals, such as 7.5%.")
        clauses = self._clauses()
        if len(clauses) > 1:
            return self._price([dict(clauses)])
        subject = pointing.subject_of(self)
        if subject and subject.portion in percents and len(percents) == 2:
            percents = tuple(one for one in percents if one != subject.portion)
        if subject and not subject.settled:
            signed = self._signed(percents[:1], default_fall=False)
            if subject.instruments:
                return pointing.supposing(self, subject, signed)
            return pointing.which(self, subject, signed)
        chosen = list(subject.instruments) if subject else self._choose(words, self.question)
        points = u.any("holding", "largest", "smallest", "every") or self._named(
            words, self.question
        )
        if u.has("cash") and not points:
            raise DomainError("Cash has no market price to move. Choose an investment instead.")
        if not chosen:
            return self._which_holding(self._signed(percents, default_fall=False))
        cases = [signed for p in percents[:2] for signed in self._signed((p,), default_fall=False)][
            :2
        ]
        reply = self._price([dict.fromkeys(chosen, percent) for percent in cases])
        if subject and (conflict := pointing.mismatch(self, subject)):
            # It gives the share already, so the usual sentence about it would only repeat that.
            kept = [one for one in reply.blocks if "of your total with cash" not in one.text]
            reply.blocks = [kept[0], block("observed_fact", conflict), *kept[1:]]
        return reply

    def _scaled(self) -> Reply | None:
        """“Double that” and “halve it” after a price move change the size of the move."""
        times = {"double": Decimal(2), "doubled": Decimal(2), "twice": Decimal(2)}
        times |= {"halve": Decimal("0.5"), "halved": Decimal("0.5"), "triple": Decimal(3)}
        found = [times[word] for word in self.u.words if word in times]
        if len(found) != 1 or self._kind() != "price" or not isinstance(self.scenario, PriceInputs):
            return None
        known = frozenset("what if try make say about and now was were as much big bad".split())
        if not self.u.has("that") or not self._only(frozenset(times), GROUPS["that"], known):
            return None
        moves = {key: Decimal(size) * found[0] for key, size in self.scenario.moves.items()}
        return None if min(moves.values()) < -100 else self._price([moves])

    def _sized(self) -> tuple[Decimal, ...]:
        """The size of a price move. “Equity went down 8” leaves out the percent sign."""
        u = self.u
        if u.percents or len(u.numbers) != 1 or u.has("cost") or not 0 < u.numbers[0] <= 100:
            return u.percents
        moved = re.search(rf"\b(?:{'|'.join(GROUPS['fall'] | GROUPS['rise'])}) *$", self._before())
        # “It dropped 15”, right after an answer about one holding.
        before = self.focus.instruments if self.focus else []
        pointed = u.has("that") and (len(before) == 1 or self._kind() in {"ranking", "holding"})
        return u.numbers if moved and (pointed or self._names_something(u.words)) else ()

    def _before(self) -> str:
        """The words in front of the only plain number, without “by” or “like”."""
        text = self.question.lower().split(f"{self.u.numbers[0].normalize():f}")[0]
        return re.sub(r"(?:\s+(?:by|like|about|around|say|maybe|another))+\s*$", " ", text)

    def _puts_on_explore(self) -> bool:
        return self.route == "scenario" and bool({"put", "on", "in", "use"} & set(self.u.words))

    def _bare_size(self) -> bool:
        """“Make it 15” right after a price move is another percentage."""
        moving = self._kind() == "price" and isinstance(self.scenario, PriceInputs)
        known = frozenset(
            "make it try what about say and to instead with use how worse than that like if was "
            "were only maybe closer something but now again half".split()
        )
        return moving and self._only(known)

    def _starts_over(self, words: tuple[str, ...]) -> bool:
        return words[:1] == ("which",) or bool((ASKING - {"which"}) & set(words))

    def _names_something(self, words: tuple[str, ...]) -> bool:
        if set(words) & (GROUPS["largest"] | GROUPS["smallest"] | GROUPS["every"]):
            return True
        return bool({"my", "holding", "investment"} & set(words)) or bool(
            self._named(words, self.question)
        )

    def _clauses(self) -> list[tuple[str, Decimal]]:
        """“Infosys falls 10% and the bond fund rises 5%” as one move per holding."""
        found: list[tuple[str, Decimal]] = []
        falling: bool | None = None  # “gold by 10% and equity by 20%” says it once
        for part in re.split(r"\b(?:and|while|but)\b|[,;]", self.question, flags=re.I):
            clause = understand(part)
            named = self._named(clause.words, part)
            sizes = clause.percents
            if not sizes and clause.any("fall", "rise") and len(clause.numbers) == 1:
                # “Gold up 10 and equity down 10” leaves out the percent signs.
                sizes = clause.numbers if named and 0 < clause.numbers[0] <= 100 else ()
            if not sizes:
                continue
            if clause.any("fall", "rise"):
                falling = clause.has("fall")
            if len(named) != 1 or falling is None:
                return []
            amount = abs(sizes[0])
            found.append((named[0], -amount if falling else amount))
        return found if len({name for name, _ in found}) == len(found) else []

    def _price_without_number(self, words: tuple[str, ...], direction: bool) -> Reply | None:
        moves = self.scenario.moves if isinstance(self.scenario, PriceInputs) else None
        points = set(words) & (
            GROUPS["other"] | GROUPS["first"] | GROUPS["second"] | GROUPS["both"]
        )
        same = {"same", "about", "try", "do", "instead", "with", "what", "one", "ones"}
        same |= {"amount", "size", "percent", "percentage", "thing"}
        same |= {"if", "happened", "happens", "were", "had", "been", "but"}
        if moves and self._kind() == "price" and not direction:
            named = self._named(words, self.question)
            rest = self.u.unexplained(
                GROUPS["other"],
                GROUPS["first"],
                GROUPS["second"],
                GROUPS["both"],
                GROUPS["holding"],
                GROUPS["that"],
                frozenset(same),
                frozenset(re.findall(r"[a-z]+", " ".join(short_name(n).lower() for n in named))),
            )
            if (points or named) and not rest:
                chosen = self._choose(words, self.question)
                percent = Decimal(next(iter(moves.values())))
                return self._price([dict.fromkeys(chosen, percent)]) if chosen else None
        hypothetical = self.u.said("what if", "suppose", "what happens if", "if")
        if direction and hypothetical and moves and self._only_direction(words):
            amount = abs(Decimal(next(iter(moves.values()))))
            sign = -1 if self.u.has("fall") else 1
            return self._price([dict.fromkeys(moves, sign * amount)])
        priced = bool({"price", "prices", "value", "values"} & set(words))
        lost = pointing.subject_of(self) if direction and hypothetical else None
        if lost and lost.portion and lost.basis in {"unknown", "every"} and not lost.missing:
            # “What if a third of my money vanished?” gives the size and means all of it.
            sign = -1 if self.u.has("fall") else 1
            everyone = [r["instrument"] for r in self._investments() if r["value"] is not None]
            reply = self._price([dict.fromkeys(everyone, sign * lost.portion)])
            size = f"{percent_text(lost.portion)}%"
            told = f"I took that as every investment moving {size}. Cash stays as it is."
            reply.blocks.insert(0, block("scenario_assumption", told))
            return reply
        if not (direction and hypothetical and (priced or self._names_something(words))):
            return None
        if lost and not lost.settled:
            sizes = [
                sign * Decimal(n) for sign in (-1 if self.u.has("fall") else 1,) for n in (10, 20)
            ]
            guess = pointing.supposing if lost.instruments else pointing.which
            return guess(self, lost, sizes)
        chosen = list(lost.instruments) if lost else self._choose(words, self.question)
        sign = -1 if self.u.has("fall") else 1
        if self.toolbox.empty:
            return self._which_holding([sign * Decimal(10), sign * Decimal(20)])
        if not chosen:
            return self._which_holding([sign * Decimal(10), sign * Decimal(20)])
        reply = self._price([dict.fromkeys(chosen, sign * Decimal(n)) for n in (10, 20)])
        reply.blocks.insert(
            0, block("scenario_assumption", "You didn’t give a size, so here are 10% and 20%.")
        )
        return reply

    def _only_direction(self, words: tuple[str, ...]) -> bool:
        known = FILLER | GROUPS["fall"] | GROUPS["rise"] | GROUPS["that"] | GROUPS["instead"]
        return not [w for w in words if w not in known | {"what", "if", "suppose", "happens"}]

    def _which_holding(self, percents: list[Decimal]) -> Reply:
        if self.toolbox.empty:
            reply = self._example(percents[:2])
            told = "Nothing is recorded yet, so here is how it works with made-up numbers."
            reply.blocks.insert(0, block("unknown", told))
            reply.suggestions = [chip("Make that simpler"), chip("Add a balance")]
            return reply
        names = [row for row in self._investments() if row["value"] is not None]
        if not names:
            raise DomainError(
                "None of your investments has a recorded price, so I can’t work out a price move. "
                "Add a dated price in Sources."
            )
        return Reply(
            "price",
            [block("unknown", "Which investment should move?")],
            clarifying=True,
            focus=Focus(
                kind="price",
                instruments=[row["instrument"] for row in names][:20],
                percents=[percent_text(p) for p in percents],
                awaiting="holding",
            ),
            suggestions=[
                *[chip(short_name(row["instrument"])) for row in names[:3]],
                chip("All of them", "Everything"),
            ][:4],
        )

    def _price(self, cases: list[dict[str, Decimal]], *, shows: int = 0) -> Reply:
        """Up to two cases side by side. Explore holds one, which ``shows`` picks."""
        moves = [{k: percent_text(v) for k, v in case.items()} for case in cases]
        card = self.toolbox.call("simulate_market_shock", cases=moves)
        shown = PriceInputs(moves=moves[shows])
        if self.workspace.route == "scenario":
            # Explore is already open, so keep the page and the conversation on one preview.
            self.toolbox.call("show_scenario", inputs=shown.model_dump())
        elif (
            self.route == "scenario" and self.u.any("see", "go", "back") or self._puts_on_explore()
        ):
            self.toolbox.call("show_scenario", inputs=shown.model_dump())
        single = len(moves) == 1
        bigger = percent_text(max(abs(v) for v in cases[0].values()) * 2)
        return Reply(
            "price",
            price_blocks(card, self.depth),
            routing="local_calculation",
            focus=Focus(
                kind="price",
                instruments=list(moves[shows]),
                percents=[next(iter(case.values())) for case in moves],
            ),
            scenario=shown,
            suggestions=[
                *([chip(f"What if {bigger}%?")] if single and Decimal(bigger) <= 100 else []),
                chip("How did you work that out?"),
            ],
        )

    # A different mix ---------------------------------------------------------

    def _with_cash(self, text: str) -> list[str]:
        """Every holding a phrase names, with cash counted as one."""
        words = tuple(re.findall(r"[a-z]+", text.lower()))
        found = self._named(words, text)
        if not found and set(words) & (GROUPS["largest"] | GROUPS["smallest"]):
            found = self._choose(words, text)
        return [*found, *([CASH] if "cash" in words else [])]

    def mix(self) -> Reply | None:
        ongoing = self._kind() == "mix" and isinstance(self.scenario, MixInputs)
        if self._practising() or self.workspace.route == "lab" or self.u.has("test"):
            return None
        if not (self.u.amounts or self.u.percents) and len(self.u.numbers) == 1:
            if self.u.numbers[0] >= 100:  # “shift 20000 from equity to gold”
                self.u = replace(self.u, amounts=self.u.numbers, numbers=())
        if not mix.about(self.u, self.question, self._with_cash, ongoing=ongoing):
            return None
        fresh = self.u.said("what if", "suppose")
        earlier: mix.Shares = {}
        if ongoing and self.focus and isinstance(self.scenario, MixInputs) and not fresh:
            shares = self.scenario.weights
            earlier = {key: Decimal(shares[key]) for key in self.focus.instruments if key in shares}
        found = mix.read(
            self.question,
            mix.recorded(self.toolbox.state),
            self._with_cash,
            earlier=earlier,
            pointed=self.focus.instruments[-1:] if ongoing and self.focus else [],
            rupees=self._share_of_total(self.u.amounts[0]) if self.u.amounts else None,
        )
        if found is None:
            return self._point_at("explore.mix")
        weights, named = found
        return self._mix({key: percent_text(value) for key, value in weights.items()}, named)

    def _share_of_total(self, amount: Decimal) -> Decimal:
        return amount / decimal(self.toolbox.state["portfolio"]["equity"]["value"]) * 100

    def _mix(self, weights: dict[str, str], named: list[str]) -> Reply:
        card = self.toolbox.call("compare_allocation", weights=weights)
        inputs = MixInputs(weights=weights)
        if self.workspace.route == "scenario":
            self.toolbox.call("show_scenario", inputs=inputs.model_dump())
        return Reply(
            "mix",
            mix.mix_blocks(card, named, self.depth),
            routing="local_calculation",
            focus=Focus(
                kind="mix", route="scenario", element="explore.mix", instruments=named[:20]
            ),
            scenario=inputs,
            suggestions=[
                chip("Split it evenly", "Split my investments evenly"),
                chip("How did you work that out?"),
            ],
        )

    # Drafts for the person to finish -----------------------------------------

    def aim(self) -> Reply | None:
        """“I want to save 5 lakh in 3 years” becomes a goal to review."""
        u, words = self.u, set(self.u.words)
        date = u.date or (add_months(self.toolbox.as_of, u.within) if u.within else None)
        waiting = self.focus.base if self.focus and self.focus.awaiting == "date" else None
        draft = self.focus if self.focus and self.focus.target else None
        if draft and draft.element != "overview.goal":  # what an amount takes, not a new goal
            draft = None
        if draft and not u.percents and not u.has("monthly") and self._only(REDRAFTING):
            if len(u.amounts) == 1 and not u.numbers:
                return self._aim([u.amounts[0]], date or draft.target_date, None)
            if date and not u.amounts and not u.numbers:
                return self._aim([Decimal(draft.target or 0)], date, None)
        if len(u.amounts) == 1 and not (draft or u.percents or u.numbers or u.has("monthly")):
            # “Change it to 30 lakh” in a talk about the goal. Too large to be a monthly amount.
            goal = self.toolbox.state["active_goal"]
            setting = self._only(REDRAFTING, SETTING, GROUPS["goal"], GROUPS["that"])
            on_goal = self._kind() == "goal" or (
                self.focus is not None and self.focus.element == "overview.goal"
            )
            if goal and on_goal and setting:
                large = u.amounts[0] >= 10 * decimal(goal["monthly"])
                if large and 3 * u.amounts[0] >= decimal(goal["target"]):
                    return self._aim([u.amounts[0]], date or goal["target_date"], None)
        if draft and u.any("monthly") and u.any("that") and not (u.amounts or u.numbers):
            return self._drafted_monthly(draft)
        amounts = list(u.amounts)
        if amounts and u.has("monthly") and len(u.numbers) == 1:
            amounts += u.numbers  # “8 lakh in 4 years with 12000 a month”
        if waiting and date and not amounts and not u.numbers:
            return self._aim([Decimal(waiting)], date, None)
        if not amounts or u.percents or u.any("less", "more", "instead") or len(amounts) > 2:
            return None
        if (u.has("monthly") and len(amounts) == 1) or self._practising():
            return None
        aims = re.search(r"\b(?:goal|target)\b.*\b(?:of|to|at|is|for)\b", u.text)
        saving = words & {"save", "collect", "raise", "aside"}
        first = self.toolbox.state["active_goal"] is None and saving
        named = aims and words & (SETTING | {"goal", "wrong", "should"})
        if not (date and words & AIMING) and not named and not first:
            return None
        if {"towards", "toward"} & words or self._names_a_holding():
            return None
        amounts.sort(reverse=True)
        if date is None and self.toolbox.state["active_goal"] is None and not self.toolbox.empty:
            whole = inr(amounts[0])
            return Reply(
                "aim",
                [block("unknown", f"When do you need the {whole}?")],
                clarifying=True,
                focus=Focus(
                    kind="goal", element="overview.goal", awaiting="date", base=money(amounts[0])
                ),
                suggestions=[
                    chip(f"In {years} years", f"Set a goal of {whole} in {years} years")
                    for years in (3, 5, 10)
                ],
            )
        title = TITLED.search(u.text)
        name = title[1].removesuffix(" in").removesuffix(" by") if title else ""
        return self._aim(amounts, date, name.capitalize() if len(name) > 2 else None)

    def _aim(self, amounts: list[Decimal], date: str | None, title: str | None) -> Reply:
        draft: GoalDraft = self.toolbox.call(
            "draft_goal",
            target=money(amounts[0]),
            target_date=date,
            monthly=money(amounts[1]) if len(amounts) == 2 else None,
            title=title,
        )
        when = f"{inr(draft.target)} by {long_date(draft.target_date)}"
        if draft.path:
            short = decimal(draft.path.shortfall)
            ends = f"{inr(draft.path.shortfall)} short" if short else "which covers it"
            told = (
                f"That changes your goal to {when}. With {inr(draft.monthly)} a month, the plan "
                f"would reach {inr(draft.path.end_value)}, {ends}."
            )
        else:
            told = (
                f"That is {when}. Saving {inr(draft.needed or '0')} a month would cover it with no "
                "growth, before counting anything you already have."
            )
        return Reply(
            "aim",
            [
                block("computed_result", told),
                block(
                    "education",
                    "Review it to choose what already counts towards it. Nothing is saved until "
                    "you confirm it there.",
                ),
            ],
            routing="local_calculation",
            focus=Focus(
                kind="goal",
                route="overview",
                element="overview.goal",
                target=money(decimal(draft.target)),
                target_date=draft.target_date,
            ),
            goal_proposal=GoalProposal(
                **draft.model_dump(
                    include={"title", "target", "monthly", "target_date", "annual_return"}
                )
            ),
        )

    def _drafted_monthly(self, draft: Focus) -> Reply:
        """“What’s that per month?” about a goal that isn’t approved yet."""
        assert draft.target and draft.target_date
        start, end = day(self.toolbox.as_of), day(draft.target_date)
        months = (end.year - start.year) * 12 + end.month - start.month - (end.day < start.day)
        each = (Decimal(draft.target) / max(months, 1)).quantize(Decimal(1), ROUND_CEILING)
        told = (
            f"From nothing, {inr(draft.target)} by {long_date(draft.target_date)} takes about "
            f"{inr(each)} a month for {months} months, with no growth."
        )
        return Reply(
            "aim",
            [
                block("computed_result", told),
                block("education", "Anything you already have set aside for it lowers that."),
            ],
            routing="local_calculation",
            focus=draft,
            scenario=self.scenario,
        )

    def record(self) -> Reply | None:
        """“Add 10 units of Infosys” fills in the records form. The person saves it."""
        u, words = self.u, set(self.u.words)
        # “I own 10 units of Infosys” says the same as “add” it. “Do I own…” is a question.
        counted = UNITS.search(self.question.lower().replace(",", ""))
        telling = counted and re.match(
            r"(?:so )?(?:i|ive|we) (?:\w+ )?(?:own|have|hold|got)\b", u.text
        )
        if not (words & RECORDING or telling) or u.any("order", "monthly", "goal", "undo", "test"):
            return None
        if u.percents or u.date or self._practising() or self.route not in {None, "sources"}:
            return None
        amounts = [Decimal(counted[1])] if counted else [*u.amounts, *u.numbers]
        if len(amounts) != 1:
            return None
        known = {
            name
            for name, spoken in verified_names().items()
            if set(re.findall(r"[a-z]{4,}", spoken.lower())) & words
        }
        named = self._named(u.words, self.question) or sorted(known)
        if u.has("cash") and not named:
            self.toolbox.call("draft_records", cash=money(amounts[0]))
            filled = f"I filled in {inr(amounts[0])} as your cash."
        elif len(named) == 1 and u.numbers and (counted or not u.amounts):
            units = f"{amounts[0].normalize():f}"
            self.toolbox.call("draft_records", instrument=named[0], units=units)
            filled = f"I filled in {units} units of {short_name(named[0])}."
        elif not named and u.numbers and not u.amounts and words & {"unit", "units", "shares"}:
            units = f"{amounts[0].normalize():f}"
            self.toolbox.call("draft_records", units=units)
            filled = (
                f"I filled in {units} units. Kosh can’t match that name to an investment, so enter "
                "its ISIN from your statement."
            )
        else:
            return None
        return Reply(
            "record",
            [
                block("education", filled),
                block(
                    "education",
                    "Enter the whole balance on that date, not only what you added, because it "
                    "replaces the last one. Nothing counts until you check and save it.",
                ),
            ],
            routing="local_action",
            focus=Focus(kind="route", route="sources", element="sources.add"),
        )

    def ranking(self) -> Reply | None:
        u = self.u
        if u.any("order", "goal", "monthly", "why") and not u.any("worth"):
            return None
        known = (WORDS, *GROUPS.values(), self._named_words())
        if u.said("what happens if", "what if") and not self._only(*known):
            return None  # “what if the big fund goes sideways” isn't asking which one is big
        off_topic = {
            "gain",
            "gains",
            "loss",
            "losses",
            "risk",
            "risks",
            "return",
            "returns",
            "drawdown",
            "performance",
            "performing",
            "fee",
            "fees",
            "cost",
            "costs",
            "profit",
            "winner",
        }
        if off_topic & set(u.words) or u.percents or u.amounts or self.concept_name():
            return None
        largest, smallest = u.has("largest"), u.has("smallest")
        with_cash = u.has("cash")
        about = u.any("holding", "worth", "cash", "every") or "one" in u.words
        if largest != smallest:
            follow_up = self._kind() in {"ranking", "holding", "price"} and len(u.words) <= 5
            on_overview = self.workspace.route == "overview" and self._only(
                ASKING, GROUPS["largest"], GROUPS["smallest"]
            )
            if not (about or follow_up or on_overview):
                return None
            order = "largest" if largest else "smallest"
            card = self.toolbox.call("list_holdings", order=order)
            return Reply(
                "ranking",
                ranking_blocks(card, with_cash=with_cash),
                routing="local_lookup",
                focus=Focus(kind="ranking", instruments=[row.instrument for row in card.rows]),
                scenario=self.scenario,
                suggestions=[chip("What if it fell by 10%?"), chip("How did you work that out?")]
                if card.rows
                else [chip("Where do I add a price?", "Where do I add a statement?")],
            )
        lists = {"what", "which", "list", "show", "see", "view", "all", "own", "hold", "have"}
        split = "my" in u.words and u.has("mix")
        owned = split or u.has("holding") or bool({"own", "hold"} & set(u.words))
        if (
            owned
            and lists & set(u.words)
            and self._only(GROUPS["holding"], GROUPS["mix"], frozenset(lists))
        ):
            card = self.toolbox.call("list_holdings", order="largest")
            return Reply(
                "holdings",
                list_blocks(card),
                routing="local_lookup",
                focus=Focus(kind="ranking", instruments=[row.instrument for row in card.rows]),
                scenario=self.scenario,
                suggestions=[chip("Which holding is largest?"), chip("What if it fell by 10%?")],
            )
        return None

    def holding(self) -> Reply | None:
        u = self.u
        if u.any("order", "fall", "rise", "goal", "monthly", "example") or u.percents or u.amounts:
            return None
        ordinal = u.any("first", "second", "other")
        picked = self._kind() == "holding" and u.any("that") and u.any("worth", "holding")
        pointing = picked or (ordinal and self._kind() in {"ranking", "holding", "price"})
        asks = {"much", "many", "about", "worth", "value", "units", "own", "hold", "have", "price"}
        named = self._named(u.words, self.question)
        name_words = frozenset(
            re.findall(r"[a-z]+", " ".join(short_name(n).lower() for n in named))
        )
        if len(named) != 1 and not pointing:
            return None
        known = (
            GROUPS["worth"],
            GROUPS["first"],
            GROUPS["second"],
            GROUPS["other"],
            GROUPS["holding"],
            GROUPS["that"],
            ASKING,
            name_words,
            frozenset(asks | {"one", "ones", "details", "detail", "more", "isin", "selected"}),
        )
        if u.unexplained(*known):
            return None
        chosen = named or self._choose(u.words, self.question)
        if len(chosen) != 1:
            return None
        return self._holding(chosen)

    def _holding(self, chosen: list[str]) -> Reply:
        card = self.toolbox.call("find_holding", instrument=chosen[0])
        return Reply(
            "holding",
            holding_blocks(card),
            routing="local_lookup",
            focus=Focus(kind="holding", instruments=chosen),
            scenario=self.scenario,
            suggestions=[chip("What if it fell by 10%?")],
        )

    # Status ------------------------------------------------------------------

    def status(self) -> Reply | None:
        u = self.u
        if u.percents or u.amounts or u.numbers or u.any("order", "example", "more", "less"):
            return None
        portfolio = {"portfolio", "data", "records", "information", "recorded", "prices", "price"}
        spoken = {
            "much",
            "many",
            "have",
            "had",
            "left",
            "remaining",
            "far",
            "going",
            "doing",
            "currently",
            "today",
        }
        spoken |= {"relate", "relates", "remains", "before", "fixed", "compare", "until", "date"}
        spoken |= set(
            "stupid realistic good bad ok okay fine sensible crazy doable possible".split()
        )
        if goal := self.toolbox.state["active_goal"]:  # “the education thing”
            spoken |= set(re.findall(r"[a-z]{4,}", str(goal["title"]).lower())) | {"thing", "one"}
            titled = set(re.findall(r"[a-z]{4,}", str(goal["title"]).lower())) & set(u.words)
            on_track = {"track", "going", "progress"} & set(u.words)
            if on_track and titled and self._only(ASKING, USING, frozenset(spoken)):
                return self._goal_status()
        spoken |= {"track", "progress", "reach", "status", "short", "enough", "meet", "hit", "any"}
        base = (ASKING, USING, frozenset(portfolio | spoken), GROUPS["holding"], GROUPS["worth"])
        if u.has("goal") and spoken & set(u.words) and self._only(*base, GROUPS["goal"]):
            return self._goal_status()
        if (
            u.has("gaps")
            and not u.has("goal")
            and self._only(*base, GROUPS["gaps"], GROUPS["total"])
        ):
            return self._summary(coverage=True)
        moved = u.said("gone up", "gone down", "went up", "went down", "grown", "in profit")
        doing = (moved or {"doing", "going"} & set(u.words)) and (
            {"portfolio", "money"} & set(u.words) or u.has("holding")
        )
        earned = u.said("make money", "made money", "make any money", "made any money")
        absent = u.said("no return", "no returns", "no gain", "no profit")
        since = frozenset("this year month week since started so make made did gone went".split())
        since |= frozenset(MONTHS) | GROUPS["rise"] | GROUPS["fall"]
        if absent:  # “Why is there no return?”
            earned, since = True, since | {"why", "no", "there", "yet"}
        if (doing or earned or u.has("performance")) and self._only(
            *base, GROUPS["performance"], GROUPS["total"], since if earned or moved else frozenset()
        ):
            summary = self.toolbox.call("get_portfolio_summary")
            total = summary_blocks(summary, about_cash=False)
            card = self.toolbox.call("get_performance")
            if card is None:  # the answer says why, so the card beside it doesn't repeat it
                summary.gaps = [gap for gap in summary.gaps if gap.label != NO_RETURN]
            return Reply(
                "performance",
                [*(total[:1] if doing else []), *performance_blocks(card, self.toolbox.paid())],
                routing="local_calculation",
                focus=Focus(kind="route", route="overview", element="overview.value"),
                scenario=self.scenario,
                suggestions=[chip("What is missing from my portfolio?")],
            )
        asks_total = u.has("total") or (u.has("worth") and "portfolio" in u.words)
        asks_total = asks_total or u.said("how much do i have", "how much have i got")
        if asks_total and self._only(*base, GROUPS["total"]):
            return self._summary(coverage=False)
        return None

    def _goal_status(self) -> Reply:
        card = self.toolbox.call("get_goal")
        return Reply(
            "goal_status",
            goal_blocks(card, self.depth),
            routing="local_calculation",
            focus=Focus(kind="goal", route="overview", element="overview.goal"),
            scenario=self.scenario,
            suggestions=[chip("What should I change?", "What should I change to get there?")],
        )

    def _summary(self, *, coverage: bool) -> Reply:
        card = self.toolbox.call("get_portfolio_summary")
        about_cash = "cash" in self.u.words and not coverage
        return Reply(
            "coverage" if coverage else "summary",
            coverage_blocks(card) if coverage else summary_blocks(card, about_cash=about_cash),
            routing="local_lookup",
            focus=Focus(kind="route", route="overview", element="overview.value"),
            scenario=self.scenario,
            suggestions=[
                chip("Which holding is largest?"),
                *([] if coverage else [chip("What is missing from my portfolio?")]),
            ],
        )

    # Goals -------------------------------------------------------------------

    def goal(self) -> Reply | None:
        u = self.u
        if u.any("order", "largest", "smallest", "example", "why"):
            return None
        in_goal = self._kind() == "goal" or (
            isinstance(self.scenario, GoalInputs) and self._kind() != "price"
        )
        amount = u.amounts[0] if u.amounts else None
        # “What if I start paying in 18000” is about the monthly amount, though it never says so.
        paying = bool(PAYING_IN.search(u.text)) and not self._practising()
        if amount is None and paying and len(u.numbers) == 1 and u.numbers[0] >= 100:
            amount = u.numbers[0]
        if amount is None and u.numbers and not u.percents:
            if u.any("monthly", "more", "less", "instead") or in_goal:
                amount = u.numbers[0]
        dated = (
            u.date
            or u.months
            or u.within
            or (
                u.has("date")
                and ({"different", "another", "new", "other", "change"} & set(u.words))
            )
        )
        rated = u.percents and (u.any("rate", "yearly") or in_goal) and not u.any("holding")
        stops = bool(set(u.words) & everyday.STOPPING and u.any("compare"))
        if amount is None and not dated and not rated:
            return None
        asks = (
            stops
            or u.months is not None  # “put it off by three years” is the whole request
            or bool(HYPOTHETICAL & set(u.words))
            or bool(re.search(r"\b(?:could|can|should) (?:i|we)\b", u.text))
            or u.any("more", "less", "instead")
            or in_goal
        )
        about = in_goal or paying or u.any("goal", "monthly", "rate", "yearly") or dated
        if not asks or not about or self._names_a_holding():
            return None
        plan = self.toolbox.goal_plan()
        saved = GoalInputs(
            monthly=money(decimal(plan.monthly)),
            target_date=plan.target_date,
            annual_return=plan.annual_return,
        )
        if two := self._two_ways(saved):
            return self._side_by_side(*two)
        current = self.scenario if in_goal and isinstance(self.scenario, GoalInputs) else saved
        focus = Focus(kind="goal", route="scenario", element="explore.goal")
        if u.amounts and BEGINNING.search(u.text):
            return self._goal(current, focus, start=money(u.amounts[0]))
        monthly, target_date, rate = current.monthly, current.target_date, current.annual_return
        notes: list[AnswerBlock] = []
        if amount is not None and not u.amounts and amount <= 30 and rate != saved.annual_return:
            rate, amount = percent_text(amount), None  # “try 10” after a yearly return
        if amount is not None and not u.amounts and amount < 100 <= Decimal(current.monthly) / 10:
            # “Make it 18k”, then “make it 25”. Nobody means ₹25 a month.
            amount *= 1000
            read = f"I read that as {inr(amount)}."
            notes.append(block("scenario_assumption", read))
        if amount is not None and paying and not u.has("monthly") and not in_goal:
            notes.append(block("scenario_assumption", "I took that as an amount every month."))
        if amount is not None:
            monthly, focus = self._monthly(amount, Decimal(current.monthly), focus)
            if focus.change == "add" and focus.base:
                done, onto = (
                    ("took", "off") if decimal(monthly) < Decimal(focus.base) else ("added", "to")
                )
                own = "your " if current is saved else ""
                said = f"I {done} {inr(amount)} {onto} {own}{inr(focus.base)} a month."
                notes.append(block("scenario_assumption", said))
        if u.date:
            target_date = u.date
        elif u.within:
            target_date = add_months(self.toolbox.as_of, u.within)
        elif u.months:
            target_date = add_months(current.target_date, u.months)
        elif dated:
            target_date = add_months(current.target_date, 12)
            notes.append(
                block(
                    "scenario_assumption",
                    f"You didn’t name a date, so I tried a year later, {long_date(target_date)}. "
                    "Tell me another date to use that instead.",
                )
            )
        if day(target_date) <= day(self.toolbox.as_of):
            raise DomainError("Choose a target date in the future.")
        if rated:
            rate = percent_text(u.percents[0])
        reply = self._goal(
            GoalInputs(monthly=monthly, target_date=target_date, annual_return=rate), focus
        )
        reply.blocks = [*notes, *reply.blocks]
        if focus.change == "add" and amount and not EXPLICIT_MORE & set(u.words):
            # “Add 20,000 a month” can also mean 20,000 altogether.
            whole = f"{inr(amount)} in total"
            reply.suggestions.insert(0, chip(whole, f"Use {inr(amount)} a month in total"))
        return reply

    def _two_ways(self, saved: GoalInputs) -> tuple[GoalInputs, GoalInputs] | None:
        """“20,000 a month or two years later” is two plans to compare, not one with both."""
        between = COMPARED if re.search(r"\bcompare\b", self.question, re.I) else EITHER
        sides = between.split(self.question)
        if len(sides) != 2:
            return None
        found: list[GoalInputs] = []
        more = False
        for side in sides:
            said = understand(side)
            changes: dict[str, str] = {}
            if set(said.words) & everyday.STOPPING and not (said.lasting or said.amounts):
                changes["monthly"] = "0.00"
            amount = next(iter((*said.amounts, *(n for n in said.numbers if n >= 100))), None)
            if amount is not None:
                # “Add 4,000 or 5,000” adds both. “Add 4,000 or save 20,000” adds only one.
                own = {"save", "saving", "put", "total", "instead"} & set(said.words)
                more = said.has("more") or (more and not own)
                changes["monthly"] = money(amount + (Decimal(saved.monthly) if more else 0))
            if said.date:
                changes["target_date"] = said.date
            elif said.within:
                changes["target_date"] = add_months(self.toolbox.as_of, said.within)
            elif said.months:
                changes["target_date"] = add_months(saved.target_date, said.months)
            if not changes:
                return None
            if day(changes.get("target_date", saved.target_date)) <= day(self.toolbox.as_of):
                raise DomainError("Choose a target date in the future.")
            found.append(saved.model_copy(update=changes))
        return (found[0], found[1]) if found[0] != found[1] else None

    def _side_by_side(self, first: GoalInputs, second: GoalInputs) -> Reply:
        alone = [
            f"What if I save {inr(way.monthly)} a month by {long_date(way.target_date)}?"
            for way in (first, second)
        ]
        card = self.toolbox.call(
            "simulate_goal_path",
            **first.model_dump(exclude={"kind"}),
            beside=second.model_dump(),
        )
        return Reply(
            "goal",
            two_goal_blocks(card, self.depth),
            routing="local_calculation",
            focus=Focus(kind="goal", route="scenario", element="explore.goal"),
            ways=[first, second],
            suggestions=[
                chip("Look at the first alone", alone[0]),
                chip("Look at the second alone", alone[1]),
            ],
        )

    def _tries(self) -> bool:
        """Whether this is another go at the last what-if and not a further step."""
        words = set(self.u.words)
        return bool(words & {"if", "only", "just"}) and not words & {"another", "again", "further"}

    def _names_a_holding(self) -> bool:
        return bool(self._named(self.u.words, self.question))

    def _monthly(self, amount: Decimal, current: Decimal, focus: Focus) -> tuple[str, Focus]:
        """“More” adds to the last amount. “Instead” replaces the last thing that was changed."""
        before = self.focus if self.focus and self.focus.kind == "goal" else None
        added = before is not None and before.change == "add"
        reducing = added and {"only", "just"} & set(self.u.words) and not self.u.said("in total")
        plainly_more = (GROUPS["more"] - ADDING) & set(self.u.words)
        taken = bool(re.search(r"\b(?:took|take|taking|knock|knocked|cut)\b.*\boff\b", self.u.text))
        if self.u.has("less") or taken:
            value, change, base = current - amount, "add", current
        elif self.u.has("instead") and not added and not plainly_more:
            value, change, base = amount, "set", current
        elif self.u.has("more"):
            value, change, base = current + amount, "add", current
        elif (self.u.has("instead") or reducing) and before and before.base and added:
            base = Decimal(before.base)
            value, change = base + amount, "add"
        else:
            value, change, base = amount, "set", current
        if change == "add" and before and before.change == "add" and before.base and self._tries():
            # “What if I added 5,000?” then “and if I only added 3,000?” start from the same plan.
            base = Decimal(before.base)
            value = base - amount if self.u.has("less") or taken else base + amount
        if value < 0:
            raise DomainError("The monthly amount can’t go below zero.")
        return money(value), focus.model_copy(update={"change": change, "base": money(base)})

    def _goal(self, inputs: GoalInputs, focus: Focus, *, start: str | None = None) -> Reply:
        card = self.toolbox.call(
            "simulate_goal_path", **inputs.model_dump(exclude={"kind"}), start=start
        )
        blocks = goal_blocks(card, self.depth)
        if start:
            told = f"This starts from {inr(start)} set aside, not what you have recorded."
            blocks.insert(0, block("scenario_assumption", told))
        elif self.workspace.route == "scenario":
            self.toolbox.call("show_scenario", inputs=inputs.model_dump())
        return Reply(
            "goal",
            blocks,
            routing="local_calculation",
            focus=focus,
            scenario=inputs,
            suggestions=[
                chip("Use ₹500 more", "Use 500 more"),
                chip("Another date", "Do it again for a different date"),
            ],
        )

    def save(self) -> Reply | None:
        if not self.u.has("save") or self.scenario is None or self.route or self.u.any("order"):
            return None
        if not self._only(
            GROUPS["save"],
            GROUPS["that"],
            GROUPS["result"],
            GROUPS["goal"],
            frozenset({"change", "as", "new", "make"}),
        ):
            return None
        if not isinstance(self.scenario, GoalInputs):
            kind = "price" if isinstance(self.scenario, PriceInputs) else "mix"
            return Reply(
                "save",
                [
                    block(
                        "education",
                        f"A {kind} what-if isn’t a record of something that happened, so it "
                        "doesn’t go into your portfolio. The preview stays open until you undo it.",
                    )
                ],
                focus=self.focus,
                scenario=self.scenario,
            )
        return self._review()

    def _review(self) -> Reply:
        """The what-if as a change to approve. Only the person can approve it."""
        assert isinstance(self.scenario, GoalInputs)
        plan = self.toolbox.goal_plan()
        return Reply(
            "save",
            [
                block(
                    "scenario_assumption",
                    "Here is the change for you to review. Your plan stays as it is until you "
                    "confirm it yourself.",
                )
            ],
            routing="local_action",
            focus=self.focus,
            scenario=self.scenario,
            goal_proposal=GoalProposal(
                title=plan.title,
                target=money(decimal(plan.target)),
                monthly=self.scenario.monthly,
                target_date=self.scenario.target_date,
                annual_return=self.scenario.annual_return,
            ),
        )

    # Paper Practice ----------------------------------------------------------

    def paper(self) -> Reply | None:
        """A question about pretend money, or a request to fill in a practice order."""
        words = set(self.u.words)
        pausing = bool(words & practice.PAUSING and words & {"order", "orders"})
        # Every order in Kosh is a practice one, so “my last order” needs no other word.
        mine = bool(practice.LAST_ORDER.search(self.u.text))
        pretend = bool(words & practice.PRETEND) or pausing or mine
        talking = self._kind() == "practice"
        # Beside the page, a question is about the account unless the talk has moved to a holding.
        here = self._practising() and (
            self.arrived or self._kind() in {"route", "concept", "example"}
        )
        if self.route not in {None, "paper"} or not (pretend or talking or here):
            return None
        defines = self.u.said("what is", "whats", "what does", "what are") or self.u.has("explain")
        if self.concept_name() and defines and not self.u.any("that"):
            return None
        account = self.toolbox.practice_account()
        names = {item.instrument: self._name_words(item.name) for item in self._tradable(account)}
        if account is None:  # nothing to trade yet, but the names are still names
            rows = self.toolbox.state["allocation"]
            names = {
                r["instrument"]: self._name_words(short_name(r["instrument"]))
                for r in rows
                if r["instrument"] != CASH
            }
        if pausing and account:
            self.toolbox.call("focus_element", element="paper.account")
            return Reply(
                "practice",
                [block("education", practice.PAUSE_STEPS)],
                focus=Focus(kind="practice", route="paper", element="paper.account"),
                scenario=self.scenario,
            )
        if pausing:
            return self._no_practice()
        trade = self.focus.trade if talking and self.focus else None
        known = frozenset().union(*names.values()) | GENERIC_NAME_WORDS
        asked = practice.read(self.u, known, discussing=bool(trade))
        if asked is None:
            return None
        if account is None:
            return self._no_practice()
        if asked.about == "how":
            return self._point_at("paper.order")
        if asked.about in {"cost", "draft"}:
            return self._trade(asked, account, names, trade)
        if asked.about in {"order", "cancel"}:
            return self._practice_order(account, cancel=asked.about == "cancel")
        self.toolbox.call("get_paper_summary", account=account.id)
        told = {
            "cash": practice.cash,
            "fees": practice.fees,
            "prices": practice.prices,
            "account": practice.worth,
            "real": practice.real,
        }[asked.about](account)
        return Reply(
            "practice",
            told,
            routing="local_lookup",
            focus=Focus(kind="practice", route="paper", element="paper.account", trade=trade),
            scenario=self.scenario,
            suggestions=[
                chip("How much can I buy?")
                if asked.about == "cash"
                else chip("How much pretend money is left?"),
                *([chip("What happened to my last order?")] if account.orders else []),
            ],
        )

    @staticmethod
    def _tradable(account: PracticeAccount | None) -> list[Any]:
        return account.investments if account else []

    @staticmethod
    def _name_words(name: str) -> frozenset[str]:
        found = frozenset(re.findall(r"[a-z]{2,}", name.lower()))
        return (found - GENERIC_NAME_WORDS) or found

    def _no_practice(self) -> Reply:
        self.toolbox.call("focus_element", element="paper.account")
        tested = bool(self.toolbox.finished_tests())
        text = (
            "Start one on this page. It uses the prices from your strategy test."
            if tested
            else "It uses the prices from a strategy test, so run one in the Strategy Studio first."
        )
        return Reply(
            "practice",
            [
                block("unknown", "There is no practice account in this book yet."),
                block("education", text),
            ],
            routing="local_action",
            focus=Focus(kind="route", route="paper", element="paper.account"),
            suggestions=[] if tested else [chip("Set up a test", "Test a rule")],
        )

    def _trade(
        self,
        asked: practice.Asked,
        account: PracticeAccount,
        names: dict[str, frozenset[str]],
        trade: PracticeTrade | None,
    ) -> Reply:
        shown = self.workspace.practice
        side: Side = asked.side or (trade.side if trade else (shown and shown.side) or "buy")
        instrument = self._which_to_trade(
            account,
            names,
            side,
            [trade.instrument if trade else None, shown.instrument if shown else None],
        )
        size: dict[str, Any] = {
            "units": format(asked.units, "f") if asked.units is not None else None,
            "amount": money(asked.amount) if asked.amount is not None else None,
            "portion": asked.portion,
        }
        if not any(size.values()):
            size = practice.remembered(trade)
        if not any(size.values()) and asked.about == "cost":
            size["units"] = "1"
        sized = any(size.values())
        if instrument is None:
            return Reply(
                "practice",
                [block("unknown", "Which investment?")],
                clarifying=True,
                focus=Focus(
                    kind="practice",
                    route="paper",
                    element="paper.order",
                    trade=PracticeTrade(side=side, units=size["units"], portion=size["portion"]),
                ),
                scenario=self.scenario,
                suggestions=[chip(item.name) for item in account.investments[:4]],
            )
        order = {"account": account.id, "side": side, "instrument": instrument, **size}
        where = Focus(kind="practice", route="paper", element="paper.order")
        if asked.about == "draft" and not sized:
            self.toolbox.call("draft_practice_order", **order)
            name = short_name(instrument)
            where.trade = PracticeTrade(side=side, instrument=instrument)
            return Reply(
                "practice",
                [block("unknown", f"How many units of {name} do you want to {side}?")],
                routing="local_action",
                focus=where,
                scenario=self.scenario,
                suggestions=[
                    chip("10 units", f"{side} 10 units"),
                    chip("As many as I can" if side == "buy" else "All of them", f"{side} the max"),
                ],
            )
        check: OrderCheck = self.toolbox.call("check_practice_order", **order)
        where.trade = practice.trade_of(check)
        if asked.about == "draft" and not check.problems:
            self.toolbox.call("draft_practice_order", **{**order, "units": check.units, **NO_SIZE})
        return Reply(
            "practice",
            practice.drafted(check)
            if asked.about == "draft"
            else practice.cost(check, yes_or_no=asked.yes_or_no),
            routing="local_action" if asked.about == "draft" else "local_calculation",
            focus=where,
            scenario=self.scenario,
            suggestions=practice.next_steps(check, filled=asked.about == "draft"),
        )

    def _which_to_trade(
        self,
        account: PracticeAccount,
        names: dict[str, frozenset[str]],
        side: Side,
        current: list[str | None],
    ) -> str | None:
        """What was named, then what was being discussed, then what the form is set to."""
        said = set(self.u.words)
        named = [item for item, words in names.items() if words & said]
        if len(named) == 1:
            return named[0]
        tradable = [item.instrument for item in account.investments]
        for item in current:
            if not named and item in tradable:
                return item
        held = [item.instrument for item in account.investments if Decimal(item.units) > 0]
        possible = held if side == "sell" and held else tradable
        return possible[0] if not named and len(possible) == 1 else None

    def _practice_order(self, account: PracticeAccount, *, cancel: bool) -> Reply:
        chosen = (self.focus.order if self.focus else None) or (
            self.workspace.practice.order if self.workspace.practice else None
        )
        pool = [order for order in account.orders if order.open] if cancel else account.orders
        order = next((item for item in pool if item.id == chosen), pool[0] if pool else None)
        self.toolbox.call("get_paper_summary", account=account.id)
        if order is None:
            text = "No practice order is open." if cancel else "You haven’t placed an order yet."
            return Reply(
                "practice",
                [block("computed_result", text)],
                routing="local_lookup",
                focus=Focus(kind="practice", route="paper", element="paper.order"),
                scenario=self.scenario,
                suggestions=[chip("What would 10 units cost?")] if not cancel else [],
            )
        blocks = practice.fate(order)
        if cancel:
            self.toolbox.call("focus_element", element="paper.orders", entity=order.id)
            blocks = [
                block(
                    "limitation",
                    "I can’t cancel an order for you. It has a button for that under it.",
                ),
                *blocks[:1],
            ]
        return Reply(
            "practice",
            blocks,
            routing="local_action" if cancel else "local_lookup",
            focus=Focus(kind="practice", route="paper", element="paper.orders", order=order.id),
            scenario=self.scenario,
            suggestions=[chip("Show me where"), chip("How much pretend money is left?")][cancel:],
        )

    def real_trade(self) -> Reply | None:
        """Kosh has no broker. The same order can be practised instead."""
        asks_how = self.u.said(*practice.HOW) and practice.side_of(self.u) is not None
        if self.route not in {None, "paper"} or not (asks_how or practice.real_order(self.u)):
            return None
        side, account = practice.side_of(self.u), self.toolbox.practice_account()
        said = set(self.u.words)
        named = next(
            (i for i in self._tradable(account) if self._name_words(i.name) & said),
            None,
        )
        count = self.u.numbers[0] if self.u.numbers else None
        refusal = block(
            "limitation",
            "I can’t buy or sell anything. Kosh isn’t connected to a broker and never places real "
            "orders.",
        )
        if account is None and self._practising():
            reply = self._no_practice()
            reply.blocks.insert(0, refusal)
            return replace(reply, frame="real_trade")
        approving = self.u.any("goal") and "approve" in said
        return Reply(
            "real_trade",
            [
                refusal,
                *(
                    [block("limitation", "Only you can approve a goal, in the goal’s own form.")]
                    if approving
                    else []
                ),
                *(
                    [
                        block(
                            "education",
                            "You would do that with your own broker or fund company, then add the "
                            "record in Sources.",
                        )
                    ]
                    if asks_how
                    else []
                ),
            ],
            focus=self.focus,
            scenario=self.scenario,
            suggestions=[
                practice.practise(side, count, named.name)
                if side and named
                else chip("Take me to Paper Practice")
            ],
        )

    # Strategy tests ----------------------------------------------------------

    def strategy(self) -> Reply | None:
        """A question about a finished test, or a request to set up another."""
        asked = studio.read(self.u, self.question)
        if asked is None or (self._defines() and not asked.rule):
            return None
        talking = self.focus if self._kind() == "strategy" else None
        shown = self.workspace.test
        implied = talking is not None or (shown is not None and self.arrived)
        # A page or a concept can’t win or lose, so “why did it win?” means the test on screen.
        about_page = self._kind() in {None, "route", "concept"} and not asked.general
        if not (implied or asked.explicit or (shown and (not asked.vague or about_page))):
            return None
        earlier = shown or (talking.test if talking else None)
        if asked.general and talking and talking.aspect not in {None, "change", "compare"}:
            asked = replace(asked, aspect=talking.aspect)
        if asked.simple:
            self.depth = "simple"
        if asked.aspect == "change":
            return self._draft(asked, earlier)
        drafted = talking.test if talking and talking.aspect == "change" else None
        if drafted and earlier and earlier.run != drafted.run and self.u.any("compare"):
            # The person ran the test this chat set up, so “better” means better than the last one.
            asked = replace(asked, aspect="compare")
        if asked.aspect == "compare":
            return self._pair(earlier, asked.better)
        return self._strategy(asked, earlier)

    def _nothing_tested(self, text: str) -> Reply:
        return Reply(
            "strategy",
            [block("unknown", text)],
            clarifying=True,
            focus=self.focus,
            scenario=self.scenario,
            suggestions=[
                chip("Set up a test", "Test a rule"),
                chip("What is a backtest?"),
            ],
        )

    def _strategy(self, asked: studio.Asked, earlier: StudioSelection | None) -> Reply:
        tests = self.toolbox.finished_tests()
        run = earlier.run if earlier else None
        if asked.rule:
            run = next((key for key, found in tests if found.rule_id == asked.rule), None)
            if run is None:
                name = studio.rule_name(asked.rule, READY[asked.rule])
                return self._nothing_tested(f"There is no finished test of {name} yet.")
        elif not tests:
            return self._nothing_tested("There is no finished test in this book yet.")
        same = earlier is not None and earlier.run == run
        line = asked.line or (earlier.line if same and earlier else None)
        date = asked.date or (earlier.date if same and earlier and asked.here else None)
        about = asked.aspect if asked.aspect in {"costs", "falls"} else "result"
        found = self.toolbox.call(
            "get_strategy_result",
            run=run,
            line=line,
            date=date,
            moment=None if date else asked.moment,
            about=about,
        )
        day = found.day.date if found.day else None
        picked = StudioSelection(run=found.run, line=found.line, date=day)
        chosen = asked.line or asked.date or asked.moment or asked.rule
        if asked.show or (chosen and self.workspace.route == "lab"):
            # Beside the Studio, the page and the conversation stay on the same line and day.
            self.toolbox.call(
                "show_strategy_test",
                run=found.run,
                line=found.line,
                date=day,
                falls=asked.aspect == "falls",
            )
        return Reply(
            "strategy",
            studio.answer(
                found,
                asked,
                self.depth,
                warned=self.focus is not None and self.focus.aspect in {"result", "why", "check"},
            ),
            routing="local_lookup",
            focus=Focus(
                kind="strategy",
                route="lab",
                element="lab.result",
                test=picked,
                aspect=asked.aspect,
            ),
            scenario=self.scenario,
            suggestions=studio.suggestions(found, asked.aspect, shown=asked.moment is not None),
        )

    def _pair(self, earlier: StudioSelection | None, better: bool | None) -> Reply:
        card = self.toolbox.call("compare_strategy_tests", run=earlier.run if earlier else None)
        return Reply(
            "strategy",
            studio.versus(card.reports, card.differences, better),
            routing="local_lookup",
            focus=Focus(
                kind="strategy",
                route="lab",
                element="lab.result",
                test=StudioSelection(run=card.runs[0]),
                aspect="compare",
            ),
            scenario=self.scenario,
            suggestions=[chip("What did trading cost?"), chip("Can I trust this?")],
        )

    def _draft(self, asked: studio.Asked, earlier: StudioSelection | None) -> Reply:
        """Fill in the form. Running it stays with the person, because a run is saved."""
        tests = dict(self.toolbox.finished_tests())
        current = tests.get(earlier.run) if earlier else None
        changes = dict(asked.draft)
        if changes.get("rule") == "other":
            changes["rule"] = "sma_cross" if current and current.rule_id != "sma_cross" else ""
            changes["rule"] = changes["rule"] or "sma_50_200"
        if current and changes.get("rule") == current.rule_id:
            return Reply(
                "strategy",
                [
                    block(
                        "education",
                        f"That is {studio.rule_name(current.rule_id, current.rule)}, which this "
                        "test already used. To go further, write a rule of your own.",
                    )
                ],
                focus=self.focus,
                scenario=self.scenario,
                suggestions=[chip("Where do I write my own rule?")],
            )
        draft: DraftTest = self.toolbox.call("draft_strategy_test", **changes)
        blocks = [block("scenario_assumption", studio.drafted(draft, current is not None))]
        if draft.rule in READY:
            rule = StrategyDefinition.from_dict(builtins()[draft.rule])
            blocks.append(block("education", rule.explain()))
        return Reply(
            "strategy",
            blocks,
            routing="local_action",
            focus=Focus(
                kind="strategy", route="lab", element="lab.compare", test=earlier, aspect="change"
            ),
            scenario=self.scenario,
        )

    # Explaining --------------------------------------------------------------

    def concept_name(self) -> str | None:
        return longest(self.u.words, CONCEPT_NAMES)

    def _defines(self) -> bool:
        """“What is a drawdown?” asks for the meaning, “what is the drawdown?” for a figure."""
        name = self.concept_name()
        plain = re.search(r"\bwhat(?:s| is| does| are) (?:an? )?(\w+)", self.u.text)
        return bool(name and plain and any(plain[1] == alias[0] for alias in CONCEPT_NAMES))

    def concept(self, *, loosely: bool = False) -> Reply | None:
        name = self.concept_name()
        asking = ASKING | {"why"} | ({"does", "do", "is", "can"} if loosely else set())
        if name is None:
            return None
        if loosely and name == "fund and stock":  # too common a word to be the subject
            return None
        words = frozenset(word for alias in CONCEPT_NAMES for word in alias)
        told_apart = frozenset(
            "difference between comparison really exactly why matter matters important word term "
            "called".split()
        )
        if self._kind() == "concept" and len(self.u.words) <= 6:
            asking = asking | {"and", "ok", "about"}
        if name is None or not (self.u.any("explain") or asking & set(self.u.words)):
            return None
        known = (
            words,
            ASKING,
            USING,
            frozenset({"about"}),
            GROUPS["explain"],
            GROUPS["simple"],
            told_apart,
        )
        if not loosely and not self._only(*known):
            return None
        concept = CONCEPTS[name]
        return Reply(
            "concept",
            [
                block(
                    "education",
                    concept.simple
                    if self.depth == "simple" or self.u.has("simple")
                    else concept.meaning,
                )
            ],
            focus=Focus(kind="concept", concept=name),
            suggestions=[chip("Give me an example"), chip("Make that simpler")],
        )

    def how_to(self) -> Reply | None:
        if not self.u.said("how do i", "how can i", "how to", "help me"):
            return None
        element = "journal.compose" if self.u.said(*NOTING) else self._form(ASKING)
        if element is None:
            element = self.element
            verbs = SETTING | frozenset("adding see find use".split())
            if element is None or not self._only(ASKING, USING, verbs, self._alias_words()):
                return None
        entry = ELEMENTS[element]
        waiting = [entry.empty] if entry.empty and self.toolbox.empty else []
        return Reply(
            "how_to",
            [
                *(block("unknown", reason) for reason in waiting),
                block("education", entry.steps),
            ],
            focus=Focus(kind="route", route=entry.route, element=element),
            suggestions=[chip("Show me where")],
        )

    def features(self) -> Reply | None:
        words = set(self.u.words)
        asks, uses = words & ASKING, words & USING
        control = self.element if self.route is None else None
        if (
            control
            and asks
            and self._only(ASKING, USING, GROUPS["explain"], GROUPS["that"], words_for(control))
        ):
            entry = ELEMENTS[control]
            return Reply(
                "features",
                [block("education", entry.detail), block("education", entry.steps)],
                focus=Focus(kind="route", route=entry.route, element=control),
                suggestions=[chip("Show me where")],
            )
        if not asks or not self._only(
            ASKING, USING, GROUPS["explain"], GROUPS["that"], self._alias_words(elements=False)
        ):
            return None
        begins = "where" in words and uses & {"begin", "start"}
        if (
            not (uses or begins)
            and not self.u.any("explain")
            and words != {"help"}
            and not self.route
        ):
            return None
        route = self.route or self.workspace.route
        page = PAGES[route]
        if page.empty and self.toolbox.empty:
            if route == self.workspace.route:
                self.toolbox.call("focus_element", element=BEGIN[route])
            return Reply(
                "features",
                [block("education", page.empty)],
                focus=Focus(kind="route", route=route, element=BEGIN[route]),
                suggestions=[chip("Add a balance"), chip("Show me an example")],
            )
        if route == "paper" and self.toolbox.practice_account() is None:
            reply = self._no_practice()
            reply.blocks.insert(0, block("education", page.purpose))
            return replace(reply, frame="features")
        self.toolbox.call("explain_feature", route=route, depth=self.depth)
        if route == self.workspace.route:
            self.toolbox.call("focus_element", element=page.elements[0])
        introduced = self.focus is not None and self.focus.route == route
        introduced = introduced and not (uses & {"for", "about", "possible", "purpose"})
        blocks = (
            []
            if introduced
            else [block("education", page.simple if self.depth == "simple" else page.purpose)]
        )
        count = len(page.elements)
        blocks.append(
            block(
                "education",
                f"There {'are' if count > 1 else 'is'} {COUNTS[count]} "
                f"thing{'s' if count > 1 else ''} you can do "
                f"{'here' if route == self.workspace.route else 'there'}."
                + (" The first is a good place to start." if count > 1 else ""),
            )
        )
        return Reply(
            "features",
            blocks,
            focus=Focus(
                kind="journal" if route == "journal" else "route",
                route=route,
                element=page.elements[0],
            ),
            suggestions=[
                chip("Show me an example"),
                *([] if route == self.workspace.route else [chip(f"Take me to {page.title}")]),
            ],
        )

    FRAMES: tuple[Callable[["Planner"], Reply | None], ...] = (
        pointing.confirmed,
        greeting,
        everyday.acknowledged,
        meant,
        journey.about_this,
        asides.told_off,
        asides.before_this,
        asides.running,
        asides.figure,
        asides.colours,
        asides.rules,
        asides.updating,
        asides.adding,
        asides.best_doing,
        asides.checking,
        origins.assumed,
        origins.came_from,
        asides.prices_from,
        asides.beaten_by,
        thread.followed,
        undo,
        everyday.limits,
        enter,
        journal,
        everyday.settings,
        view,
        show_result,
        both,
        save,
        locate,
        forecast,
        navigate,
        reading,
        aim,
        record,
        paper,
        real_trade,
        strategy,
        mix,
        about_kosh,
        simpler,
        example,
        everyday.unnamed,
        everyday.repeated,
        everyday.priced,
        everyday.whereabouts,
        everyday.topping_up,
        asides.scheduled,
        asides.paying_in,
        why,
        everyday.weighing,
        everyday.overall,
        everyday.shares,
        everyday.spread,
        everyday.side_by_side,
        asides.general,
        origins.unheld,
        everyday.dated,
        thread.dearer,
        everyday.skipping,
        everyday.stopping,
        everyday.adopting,
        everyday.by_then,
        everyday.enough,
        everyday.reaching,
        everyday.advice,
        price,
        status,
        goal,
        ranking,
        holding,
        how_to,
        concept,
        features,
        origins.purpose,
        journey.nothing_beside,
    )

    def respond(self) -> Reply | None:
        real_order = self.u.any("order") and self.route != "paper"
        skipped = {"price", "goal", "ranking", "holding"} if real_order else set()
        reply = self._first([frame for frame in self.FRAMES if frame.__name__ not in skipped])
        return reply or self._last_sentence()

    def _last_sentence(self) -> Reply | None:
        """“Sorry. What’s my biggest risk?” asks one thing. Two real questions stay together."""
        parts = [part for part in re.split(r"(?<=[.!?])\s+", self.question.strip()) if part]
        if len(parts) < 2 or any(
            understand(part).unexplained(GREETING, everyday.SAYING_YES, PLEASANT)
            for part in parts[:-1]
        ):
            return None
        return self.again(parts[-1])

    def final(self, reply: Reply) -> bool:
        return reply.frame in FINAL and not reply.read_as

    def sure(self, reply: Reply) -> bool:
        """Whether every word was understood, so a model has nothing to add to this answer.

        Refusals and forms are final whatever else was said. The person's own words about their
        Journal or a real order never need a second opinion.
        """
        if self.final(reply):
            return True
        if reply.read_as or reply.clarifying or reply.guessed:
            return False
        if reply.certain:
            return True
        return not self.u.unexplained(UNDERSTOOD, self._names())

    def _names(self) -> frozenset[str]:
        words = [
            word
            for row in ([] if self.toolbox.empty else self._investments())
            for word in f"{short_name(row['instrument'])} {row['instrument']}".lower().split()
        ]
        return frozenset(part for word in words for part in word.split("-"))

    def understood(self) -> Reply | None:
        """The answer to a clear request, which may be worded as one of the known questions."""
        return self.respond() or self._first([everyday.understood])

    def nearest(self) -> Reply | None:
        """The last local attempt, once nothing else could answer."""
        return self._first([everyday.understood, everyday.nearest])

    def offers(self) -> tuple[str, ...]:
        """Questions close enough to suggest, when none was close enough to answer."""
        return everyday.offers(self)

    def again(self, question: str) -> Reply | None:
        """Answer another wording of the question in the same conversation."""
        return self.part(question, self.toolbox, nested=self.nested).respond()

    def part(self, question: str, toolbox: Toolbox, *, nested: bool = True) -> "Planner":
        """The same conversation with another question, or with half of this one."""
        return Planner(
            question,
            toolbox,
            depth=self.depth,
            focus=self.focus,
            scenario=self.scenario,
            asked_on=None if self.arrived else self.workspace.route,
            explained=self.explained,
            last=self.last,
            tried=self.tried,
            ways=self.ways,
            nested=nested,
        )

    def _first(self, frames: Sequence[Callable[["Planner"], Reply | None]]) -> Reply | None:
        for frame in frames:
            try:
                reply = frame(self)
            except NothingRecorded as refused:
                return self._records_first(str(refused))
            except DomainError as refused:
                return Reply(
                    frame.__name__,
                    [block("limitation", str(refused))],
                    clarifying=True,
                    focus=self.focus,
                    scenario=self.scenario,
                )
            if reply is not None:
                return self._with_reason(reply)
        return None

    def _with_reason(self, reply: Reply) -> Reply:
        """Puts a new idea right after the first figure it explains."""
        explains_itself = reply.frame in {"spread", "shares", "dated", "comparison"}
        wanted = self.depth == "guided" and not explains_itself
        found = reason(self.toolbox.cards, reply.focus) if wanted else None
        # A question read as another one has been through here already.
        if found is None or reply.idea or found[0] in self.explained or reply.clarifying:
            return reply
        at = next(
            (
                index
                for index, item in enumerate(reply.blocks)
                if item.category in {"computed_result", "observed_fact"}
            ),
            None,
        )
        if reply.frame == "reaching":  # two results that belong together
            at = len(reply.blocks) - 1
        if at is not None:
            reply.idea, text = found
            reply.blocks.insert(at + 1, block("education", text))
        return reply
