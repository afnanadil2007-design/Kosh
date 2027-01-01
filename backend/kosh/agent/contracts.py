"""Everything the assistant may show or ask the interface to do.

These types are the whole vocabulary. There is no field for a URL, selector, script or HTML, so a
model or a document cannot supply one.
"""

from typing import Annotated, Literal

from pydantic import Field

from kosh.api_types import Contract
from kosh.paper_report import Outcome, Side
from kosh.price_moves import Percent, PriceMoveResult
from kosh.strategy_report import LineId, StrategyReport

RouteId = Literal["overview", "scenario", "lab", "journal", "ai", "sources", "profile", "paper"]
ElementId = Literal[
    "overview.value",
    "overview.allocation",
    "overview.goal",
    "overview.brief",
    "explore.prices",
    "explore.mix",
    "explore.goal",
    "lab.compare",
    "lab.rules",
    "lab.prices",
    "lab.result",
    "journal.compose",
    "sources.add",
    "sources.records",
    "sources.documents",
    "sources.research",
    "paper.account",
    "paper.order",
    "paper.orders",
    "profile.preferences",
    "profile.memory",
    "profile.ai",
    "profile.appearance",
    "ai.threads",
]
ViewId = Literal["mix", "bars", "table"]
# Guided adds the reason behind a result. Simple is only ever asked for, one answer at a time.
Depth = Literal["simple", "guided", "standard", "detailed"]
Idea = Literal["mix", "share", "path", "value", "total", "return", "test", "cost", "fall"]
Identity = Annotated[str, Field(min_length=1, max_length=100)]
Day = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
Money = Annotated[str, Field(pattern=r"^\d{1,12}(\.\d{1,2})?$")]
Rate = Annotated[str, Field(pattern=r"^-?\d{1,2}(\.\d{1,4})?$")]


class PriceInputs(Contract):
    kind: Literal["price"] = "price"
    moves: dict[Identity, Percent] = Field(min_length=1, max_length=50)


class GoalInputs(Contract):
    """Only the three assumptions Explore lets a person change."""

    kind: Literal["goal"] = "goal"
    monthly: Money
    target_date: Day
    annual_return: Rate


Share = Annotated[str, Field(pattern=r"^\d{1,3}(\.\d{1,6})?$")]


class MixInputs(Contract):
    """What percentage of the total each holding and cash would be."""

    kind: Literal["mix"] = "mix"
    weights: dict[Identity, Share] = Field(min_length=1, max_length=51)


ScenarioInputs = Annotated[PriceInputs | GoalInputs | MixInputs, Field(discriminator="kind")]


class StudioSelection(Contract):
    """The finished strategy test on screen, with the line and day picked in it."""

    run: Identity
    line: LineId | None = None
    date: Day | None = None


class PracticeSelection(Contract):
    """The practice account on screen, the order last looked into, and what its form is set to."""

    account: Identity | None = None
    order: Identity | None = None
    instrument: Identity | None = None
    side: Side | None = None


class WorkspaceContext(Contract):
    """What the person is looking at. Sent by the browser, so it is validated and never trusted."""

    route: RouteId
    previous_route: RouteId | None = None
    instrument: Identity | None = None
    scenario: ScenarioInputs | None = None
    test: StudioSelection | None = None
    practice: PracticeSelection | None = None


class Navigate(Contract):
    kind: Literal["navigate"] = "navigate"
    id: Identity
    route: RouteId


class FocusElement(Contract):
    kind: Literal["focus_element"] = "focus_element"
    id: Identity
    route: RouteId
    element: ElementId
    entity: Identity | None = None


class SelectView(Contract):
    kind: Literal["select_view"] = "select_view"
    id: Identity
    view: ViewId


class ShowScenario(Contract):
    kind: Literal["show_scenario"] = "show_scenario"
    id: Identity
    revision: int
    inputs: ScenarioInputs


class ClearScenario(Contract):
    kind: Literal["clear_scenario"] = "clear_scenario"
    id: Identity


class ShowTest(Contract):
    """Open a finished test in Strategy Studio, at one line and day."""

    kind: Literal["show_test"] = "show_test"
    id: Identity
    run: Identity
    line: LineId
    date: Day | None = None
    falls: bool = False


class DraftTest(Contract):
    """Fill in the form for a new test. Only the person can run it."""

    kind: Literal["draft_test"] = "draft_test"
    id: Identity
    rule: Identity | None = None
    fee_pct: str | None = None
    gap_pct: str | None = None
    money: Money | None = None
    cadence: Literal["monthly", "quarterly"] | None = None


Units = Annotated[str, Field(pattern=r"^\d{1,9}(\.\d{1,8})?$")]


class DraftOrder(Contract):
    """Fill in the practice order form. Only the person can place the order."""

    kind: Literal["draft_order"] = "draft_order"
    id: Identity
    account: Identity
    side: Side
    instrument: Identity
    units: Units | None = None
    outcome: Outcome | None = None


class DraftRecords(Contract):
    """Fill in the form for typed records. The person checks them, then saves them."""

    kind: Literal["draft_records"] = "draft_records"
    id: Identity
    instrument: Identity | None = None
    units: Units | None = None
    cash: Money | None = None


Intent = Annotated[
    Navigate
    | FocusElement
    | SelectView
    | ShowScenario
    | ClearScenario
    | ShowTest
    | DraftTest
    | DraftOrder
    | DraftRecords,
    Field(discriminator="kind"),
]


class Suggestion(Contract):
    label: str = Field(min_length=1, max_length=80)
    ask: str = Field(min_length=1, max_length=200)


class FeatureItem(Contract):
    label: str
    detail: str
    element: ElementId | None = None
    ask: str | None = None


class FeatureCard(Contract):
    kind: Literal["features"] = "features"
    route: RouteId
    items: list[FeatureItem] = Field(max_length=6)


class ExampleRow(Contract):
    name: str
    before: str
    after: str


class ExampleCase(Contract):
    label: str
    percent: str
    rows: list[ExampleRow] = Field(max_length=4)
    total_before: str
    total_after: str
    change: str
    change_pct: str


class ExampleCard(Contract):
    """Invented numbers, labelled as such and unrelated to the book."""

    kind: Literal["example"] = "example"
    fictional: Literal[True] = True
    title: str
    cases: list[ExampleCase] = Field(min_length=1, max_length=2)


class PriceCard(Contract):
    kind: Literal["price_move"] = "price_move"
    cases: list[PriceMoveResult] = Field(min_length=1, max_length=2)


class MixRow(Contract):
    instrument: str
    name: str
    before: str
    before_pct: str
    after: str
    after_pct: str
    change: str


class MixCard(Contract):
    """The recorded total, split differently. Nothing is bought or sold."""

    kind: Literal["mix"] = "mix"
    total: str
    revision: int
    # The exact shares behind the rounded ones shown in each row.
    weights: dict[Identity, Share]
    rows: list[MixRow] = Field(max_length=51)


class RankedHolding(Contract):
    instrument: str
    name: str
    verified: bool
    value: str
    share_pct: str | None
    as_of: str
    is_cash: bool = False


class RankingCard(Contract):
    kind: Literal["ranking"] = "ranking"
    order: Literal["largest", "smallest"]
    rows: list[RankedHolding] = Field(max_length=20)
    cash: RankedHolding | None = None
    unpriced: list[str] = Field(default_factory=list, max_length=50)


class GoalPath(Contract):
    monthly: str
    target_date: str
    annual_return: str
    end_value: str
    shortfall: str
    # Only for a what-if that Explore has no control for: another amount to start from, or
    # payments left out from next month on.
    start: str | None = None
    skipped: int = 0


class GoalCard(Contract):
    kind: Literal["goal_change"] = "goal_change"
    title: str
    target: str
    # Today's amount, when the target is what the same thing would cost after prices rise.
    target_today: str | None = None
    saved: GoalPath
    proposed: GoalPath | None = None
    # A second way, when the person asked to compare two.
    beside: GoalPath | None = None
    difference: str | None = None
    revision: int
    older_prices: list[str] = Field(default_factory=list, max_length=50)


class Gap(Contract):
    label: str
    detail: str
    element: ElementId | None = None


class SummaryCard(Contract):
    kind: Literal["summary"] = "summary"
    total: str
    complete: bool
    invested: str
    cash: str | None
    cash_as_of: str
    priced_from: str | None
    priced_to: str | None
    stale: bool
    gaps: list[Gap] = Field(default_factory=list, max_length=60)


class PerformanceCard(Contract):
    kind: Literal["performance"] = "performance"
    return_pct: str
    start: str
    end: str
    opening: str
    closing: str
    net_flow: str
    gain: str


class HoldingCard(Contract):
    kind: Literal["holding"] = "holding"
    holding: RankedHolding
    quantity: str
    price: str | None
    price_as_of: str
    status: str


class StrategyCard(Contract):
    """One test: each rule beside simply holding, on the same dates and costs."""

    kind: Literal["strategy"] = "strategy"
    run: Identity
    line: LineId
    about: Literal["result", "costs", "falls"]
    report: StrategyReport


class StrategyPair(Contract):
    """Two tests, each against holding on its own dates."""

    kind: Literal["strategy_pair"] = "strategy_pair"
    runs: list[Identity] = Field(min_length=2, max_length=2)
    reports: list[StrategyReport] = Field(min_length=2, max_length=2)
    differences: list[str] = Field(default_factory=list, max_length=6)


Card = Annotated[
    FeatureCard
    | ExampleCard
    | PriceCard
    | MixCard
    | RankingCard
    | GoalCard
    | HoldingCard
    | SummaryCard
    | PerformanceCard
    | StrategyCard
    | StrategyPair,
    Field(discriminator="kind"),
]

FocusKind = Literal[
    "route",
    "example",
    "price",
    "mix",
    "ranking",
    "holding",
    "goal",
    "concept",
    "journal",
    "strategy",
    "practice",
    # A free answer from the hosted model, about nothing Kosh has a name for.
    "open",
]
# What a question about a strategy test wants to know.
Aspect = Literal[
    "result",
    "why",
    "costs",
    "falls",
    "trades",
    "rule",
    "check",
    "trust",
    "day",
    "compare",
    "change",
]


Portion = Literal["all", "half"]


class PracticeTrade(Contract):
    """The practice order being discussed, so that “what about 20?” can change it."""

    side: Side
    # Missing while the person says which investment they mean.
    instrument: Identity | None = None
    units: Units | None = None
    portion: Portion | None = None


class Focus(Contract):
    """What “that”, “it” or “the first one” refers to on the next turn."""

    kind: FocusKind
    route: RouteId | None = None
    element: ElementId | None = None
    instruments: list[Identity] = Field(default_factory=list, max_length=20)
    percents: list[Percent] = Field(default_factory=list, max_length=2)
    concept: str | None = Field(default=None, max_length=60)
    # The other of two things that were compared, so “which is safer?” has both.
    other: str | None = Field(default=None, max_length=60)
    awaiting: Literal["percent", "holding", "date"] | None = None
    # How the last goal change was made, so “do it with 500 instead” replaces the right number.
    change: Literal["add", "set"] | None = None
    base: Money | None = None
    # A new goal that was worked out and not approved yet, so “make that 8 lakh” changes it.
    target: Money | None = None
    target_date: Day | None = None
    skipped: int | None = Field(default=None, ge=1, le=600)
    test: StudioSelection | None = None
    aspect: Aspect | None = None
    trade: PracticeTrade | None = None
    order: Identity | None = None


Routing = Literal[
    "local_action",
    "local_calculation",
    "local_lookup",
    "local_guide",
    "hosted",
    "ai_off",
    "ai_needs_consent",
    "ai_quota",
    "ai_waiting",
    "ai_unavailable",
    "ai_unconfirmed",
]


class CapabilityCall(Contract):
    name: str = Field(max_length=60)
    detail: str = Field(default="", max_length=200)
    # Matches the streamed event, so the browser can tie what it saw to what was stored.
    result_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class AgentTurn(Contract):
    """Dialogue state, stored once with its answer and erased with it."""

    version: Literal[1] = 1
    frame: str = Field(max_length=40)
    routing: Routing
    route: RouteId
    depth: Depth
    calls: list[CapabilityCall] = Field(default_factory=list, max_length=8)
    focus: Focus | None = None
    # The clear request a hosted model read the question as, when Kosh then answered that.
    read_as: str | None = Field(default=None, max_length=160)
    scenario: ScenarioInputs | None = None
    scenario_cleared: bool = False
    # Earlier what-ifs, newest first, for “go back to the first one” and “which hurts more?”.
    tried: list[ScenarioInputs] = Field(default_factory=list, max_length=6)
    # Two ways that were just compared, for “the second” and “both”.
    ways: list[GoalInputs] = Field(default_factory=list, max_length=2)
    cards: list[Card] = Field(default_factory=list, max_length=4)
    intents: list[Intent] = Field(default_factory=list, max_length=4)
    suggestions: list[Suggestion] = Field(default_factory=list, max_length=4)
    # Ideas this conversation has already given, so none is repeated.
    explained: list[Idea] = Field(default_factory=list, max_length=9)
