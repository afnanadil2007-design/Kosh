"""Capabilities the assistant may call, each with typed arguments and one bound book.

The local planner and a hosted model use the same entry point, so they share the same checks. A
capability can read, calculate, or ask the interface to show something. None of them can write.
"""

import hashlib
import json
from collections.abc import Callable
from copy import copy
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from typing import Annotated, Any, Literal

from pydantic import Field, ValidationError

from kosh.agent.contracts import (
    CapabilityCall,
    Card,
    ClearScenario,
    Day,
    Depth,
    DraftOrder,
    DraftRecords,
    DraftTest,
    ElementId,
    ExampleCard,
    FeatureCard,
    FeatureItem,
    FocusElement,
    Gap,
    GoalCard,
    GoalInputs,
    GoalPath,
    HoldingCard,
    Identity,
    Intent,
    MixCard,
    MixInputs,
    MixRow,
    Money,
    Navigate,
    PerformanceCard,
    PriceCard,
    PriceInputs,
    RankedHolding,
    RankingCard,
    Rate,
    RouteId,
    ScenarioInputs,
    SelectView,
    ShowScenario,
    ShowTest,
    StrategyCard,
    StrategyPair,
    SummaryCard,
    Units,
    ViewId,
    WorkspaceContext,
)
from kosh.agent.examples import price_example
from kosh.agent.registry import ELEMENTS, PAGES
from kosh.api_types import Contract
from kosh.assistant_runtime import ToolFigure, ToolRead
from kosh.common import DomainError, add_months, day, decimal, money
from kosh.companion_contracts import Plan
from kosh.companion_finance import allocation_comparison, assigned_value, preview
from kosh.goals import calculate_goal
from kosh.instruments import SAMPLES, short_name, verified_name, verified_names
from kosh.paper_report import OrderCheck, Outcome, PracticeAccount, PracticeInvestment, Side, plain
from kosh.price_moves import CASH, Percent, PriceMoveResult, percent_text, price_move, share
from kosh.strategy_dsl import READY
from kosh.strategy_report import (
    LineId,
    Moment,
    StrategyFacts,
    StrategyReport,
    differences,
    facts,
)


class NoArgs(Contract):
    pass


class HoldingsArgs(Contract):
    order: Literal["largest", "smallest"] = "largest"
    limit: int = Field(default=20, ge=1, le=20)


class HoldingArgs(Contract):
    instrument: Identity


class FeatureArgs(Contract):
    route: RouteId
    depth: Depth = "standard"


class ExampleArgs(Contract):
    percents: list[Percent] = Field(default=["-20"], min_length=1, max_length=2)


class MoveArgs(Contract):
    cases: list[dict[Identity, Percent]] = Field(min_length=1, max_length=2)


class NavigateArgs(Contract):
    route: RouteId


class FocusArgs(Contract):
    element: ElementId
    entity: Identity | None = None


class ViewArgs(Contract):
    view: ViewId


class ScenarioArgs(Contract):
    inputs: ScenarioInputs


Cost = Annotated[str, Field(pattern=r"^\d{1,3}(\.\d{1,4})?$")]


class StrategyArgs(Contract):
    """Without a run, the latest finished test. A date without a year is the latest such day."""

    run: Identity | None = None
    line: LineId | None = None
    date: Annotated[str, Field(pattern=r"^(\d{4}-)?\d{2}-\d{2}$")] | None = None
    moment: Moment | None = None
    about: Literal["result", "costs", "falls"] = "result"


class PairArgs(Contract):
    run: Identity | None = None
    earlier: Identity | None = None


class ShowTestArgs(Contract):
    run: Identity
    line: LineId
    date: Day | None = None
    falls: bool = False


class DraftArgs(Contract):
    rule: Identity | None = None
    fee_pct: Cost | None = None
    gap_pct: Cost | None = None
    money: Money | None = None
    cadence: Literal["monthly", "quarterly"] | None = None


class PracticeArgs(Contract):
    """Without an account, the one on screen, or else the newest."""

    account: Identity | None = None


class OrderArgs(PracticeArgs):
    """How much to trade is given one way: in units, in rupees, or as a part of what is possible."""

    side: Side
    instrument: Identity
    units: Units | None = None
    amount: Money | None = None
    portion: Literal["all", "half"] | None = None


class DraftOrderArgs(OrderArgs):
    outcome: Outcome | None = None


class GoalDraftArgs(Contract):
    """Whatever is missing comes from the goal in use, if there is one."""

    title: str | None = Field(default=None, min_length=2, max_length=100)
    target: Money | None = None
    target_date: Day | None = None
    monthly: Money | None = None


Moves = dict[Identity, Percent]
PLAN_INPUTS = ("monthly", "target_date", "annual_return")


class GoalPathArgs(GoalInputs):
    """Everything after ``beside`` is a what-if that the plan itself has no field for."""

    beside: GoalInputs | None = None
    moves: Moves = Field(default_factory=dict, max_length=50)  # price changes before it starts
    start: Money | None = None
    skip: int = Field(default=0, ge=0, le=600)  # payments left out, from next month on
    prices_rise: Rate | None = None  # what the goal pays for gets dearer by this much a year


class ReachArgs(Contract):
    target: Money | None = None  # the approved goal's amount when left out
    target_date: Day | None = None  # the approved goal's date when left out
    moves: Moves = Field(default_factory=dict, max_length=50)
    both: bool = False  # show waiting longer beside saving more


class Reach(Contract):
    target: Money
    saved: GoalPath
    needed: Money
    reached_on: Day | None


class GoalDraft(Contract):
    """A plan to review. It becomes a goal only when the person confirms it in the form."""

    title: str
    target: str
    target_date: str
    monthly: str
    annual_return: str
    replaces: str | None
    # Without a goal, the monthly amount that covers it alone, with no growth.
    needed: str | None = None
    path: GoalPath | None = None


class RecordArgs(Contract):
    instrument: Identity | None = None
    units: Units | None = None
    cash: Money | None = None


NO_RETURN = "No return yet"


class NothingRecorded(DomainError):
    """A capability needs figures, and the book is still empty."""


@dataclass(frozen=True)
class Capability:
    args: type[Contract]
    description: str
    records: bool = False  # refused while the book is empty


CAPABILITIES: dict[str, Capability] = {
    "get_workspace_context": Capability(
        NoArgs, "The page the person is on, what is selected there and the preview on screen."
    ),
    "get_portfolio_summary": Capability(
        NoArgs,
        "Recorded total, cash and anything without a price. Dated balances, not returns.",
        records=True,
    ),
    "get_performance": Capability(
        NoArgs,
        "The measured return, if the records contain enough dated history for one.",
        records=True,
    ),
    "get_goal": Capability(
        NoArgs, "The approved goal and where its saved plan ends.", records=True
    ),
    "list_holdings": Capability(
        HoldingsArgs,
        "Investments ordered by recorded value. Cash is reported separately. Unpriced holdings "
        "are listed apart and are not zero.",
        records=True,
    ),
    "find_holding": Capability(
        HoldingArgs, "Units, price, value and dates for one holding id.", records=True
    ),
    "explain_feature": Capability(FeatureArgs, "What one page is for and what can be done there."),
    "show_example": Capability(
        ExampleArgs, "A made-up ₹60 and ₹40 example of a price move. Needs no records."
    ),
    "simulate_market_shock": Capability(
        MoveArgs,
        "What the recorded total becomes if chosen holdings move by a percentage. Up to two cases "
        "as maps of holding id to percent, such as -10.",
        records=True,
    ),
    "simulate_goal_path": Capability(
        GoalPathArgs,
        "The approved goal with a different monthly amount, date or yearly return, and a second "
        "way beside it when two are being compared.",
        records=True,
    ),
    "reach_goal": Capability(
        ReachArgs,
        "The monthly amount that reaches the goal on its date, and when the present amount gets "
        "there.",
        records=True,
    ),
    "compare_allocation": Capability(
        MixInputs,
        "The recorded total split differently: a map of holding id, or Cash, to its percentage. "
        "They add up to 100.",
        records=True,
    ),
    "draft_goal": Capability(
        GoalDraftArgs,
        "Prepare a goal, or a change to the one in use, for the person to review and confirm.",
        records=True,
    ),
    "draft_records": Capability(
        RecordArgs,
        "Ask the interface to fill in the form for typed records. The person checks and saves "
        "them.",
    ),
    "navigate": Capability(NavigateArgs, "Ask the interface to open a page."),
    "focus_element": Capability(FocusArgs, "Ask the interface to highlight a known control."),
    "select_view": Capability(ViewArgs, "Ask the interface for the mix, bars or table view."),
    "show_scenario": Capability(
        ScenarioArgs, "Ask the interface to open Explore with these what-if inputs."
    ),
    "clear_scenario": Capability(NoArgs, "Ask the interface to drop the what-if preview."),
    "get_strategy_result": Capability(
        StrategyArgs,
        "One finished strategy test: each line beside simply holding, costs, falls, trades and, "
        "for a date or moment, that day. Simulated on past or made-up prices.",
    ),
    "compare_strategy_tests": Capability(
        PairArgs, "Two finished strategy tests and what else differs between them."
    ),
    "show_strategy_test": Capability(
        ShowTestArgs, "Ask the interface to open a finished test at one line and day."
    ),
    "draft_strategy_test": Capability(
        DraftArgs,
        "Ask the interface to fill in the form for a new test. The person runs it. Rules are "
        "sma_cross (quick), sma_50_200 (slow) or a confirmed rule's id.",
    ),
    "get_paper_summary": Capability(
        PracticeArgs,
        "The practice account: pretend cash, what it holds, fees and its orders. It is separate "
        "from the recorded portfolio.",
    ),
    "check_practice_order": Capability(
        OrderArgs,
        "What a practice order would cost, and whether the account's risk check would take it. "
        "Records nothing.",
    ),
    "draft_practice_order": Capability(
        DraftOrderArgs,
        "Ask the interface to fill in the practice order form. Only the person can place it.",
    ),
}


class Toolbox:
    """One turn's view of one book. It records what was called and what should be shown."""

    def __init__(
        self,
        *,
        turn_id: str,
        revision: int,
        as_of: str,
        workspace: WorkspaceContext,
        load_state: Callable[[], dict[str, Any]],
        list_tests: Callable[[], list[dict[str, Any]]],
        load_test: Callable[[str], dict[str, Any] | None],
        list_practice: Callable[[], list[PracticeAccount]],
        check_practice: Callable[[str, str, Side, Decimal], OrderCheck],
        report: Callable[[str], None] = lambda _: None,
    ):
        self.turn_id = turn_id
        self.revision = revision
        self.as_of = as_of
        self.workspace = workspace
        self.calls: list[CapabilityCall] = []
        self.cards: list[Card] = []
        self.intents: list[Intent] = []
        self.reads: list[ToolRead] = []
        self._load, self._report = load_state, report
        self._list_tests, self._load_test = list_tests, load_test
        self._list_practice, self._check_practice = list_practice, check_practice
        self._state: dict[str, Any] | None = None

    def aside(self) -> "Toolbox":
        """The same book for a look that shows and records nothing."""
        other = copy(self)
        other.calls, other.cards, other.intents, other.reads = [], [], [], []
        other._report = lambda _: None
        return other

    @property
    def state(self) -> dict[str, Any]:
        """Portfolio data, read only when a capability needs it."""
        if self._state is None:
            self._state = self._load()
        return self._state

    @property
    def empty(self) -> bool:
        """Nothing has been recorded in this book yet."""
        return not self.state["portfolio"]["approved_entries"]

    def call(self, name: str, **values: Any) -> Any:
        capability = CAPABILITIES.get(name)
        if capability is None:
            raise DomainError("That capability does not exist in Kosh.")
        self._report(f"reading:{name}")
        try:
            if capability.records and self.empty:
                raise NothingRecorded("Nothing is recorded yet, so I can’t work that out.")
            args = capability.args.model_validate(values)
            result = getattr(self, f"_{name}")(args)
        except (DomainError, ValidationError) as error:
            self._report(f"tool_failed:{name}")
            if isinstance(error, ValidationError):
                raise DomainError("Those inputs are not valid for this tool.") from error
            raise
        detail = json.dumps(args.model_dump(exclude_defaults=True), ensure_ascii=False)
        shown = result.model_dump() if isinstance(result, Contract) else result
        fingerprint = hashlib.sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()
        self.calls.append(
            CapabilityCall(
                name=name,
                detail="" if detail == "{}" else detail[:200],
                result_digest=fingerprint,
            )
        )
        self._report(f"tool_completed:{name}:{fingerprint}")
        return result

    def add_intent(self, kind: type[Any], **values: Any) -> Any:
        intent = kind(id=f"{self.turn_id}.{len(self.intents) + 1}", **values)
        self.intents.append(intent)
        return intent

    # Reading -----------------------------------------------------------------

    def _holding(self, instrument: str) -> dict[str, Any]:
        holdings: list[dict[str, Any]] = self.state["portfolio"]["holdings"]
        for holding in holdings:
            if holding["instrument"] == instrument:
                return holding
        raise DomainError("That holding is not part of this portfolio.")

    def _figure(self, instrument: str, label: str, figure: dict[str, Any]) -> ToolFigure:
        known = {"supported", "partial", "missing", "stale", "conflicting"}
        return ToolFigure(
            ref=f"value:{instrument}",
            label=label,
            value=figure["value"],
            unit=figure["unit"],
            as_of=figure["as_of"],
            status=figure["status"] if figure["status"] in known else "unsupported",
            category="observed_fact",
            reason=figure.get("reason", ""),
            sources=figure.get("sources", [])[:20],
        )

    def _observed(self, instruments: list[str]) -> list[ToolFigure]:
        figures = [
            self._figure(item, short_name(item), self._holding(item)["market_value"])
            for item in instruments
            if item != CASH
        ]
        return [*figures, self._figure(CASH, CASH, self.state["portfolio"]["cash"])]

    def _record(
        self, name: str, summary: str, figures: list[ToolFigure], *, hypothetical: bool = False
    ) -> None:
        self.reads.append(
            ToolRead(
                name=name,
                as_of=self.as_of,
                summary=summary,
                category="computed_result" if hypothetical else "observed_fact",
                figures=figures[:80],
            )
        )

    def _get_workspace_context(self, args: NoArgs) -> WorkspaceContext:
        return self.workspace

    def _get_portfolio_summary(self, args: NoArgs) -> SummaryCard:
        portfolio = self.state["portfolio"]
        priced = [h for h in portfolio["holdings"] if h["market_value"]["value"] is not None]
        invested = sum((decimal(h["market_value"]["value"]) for h in priced), Decimal(0))
        cash, dates = portfolio["cash"], sorted(h["mark"]["as_of"] for h in priced)
        stale = any(h["mark"]["status"] == "stale" for h in priced)
        gaps = [
            Gap(
                label="No price",
                detail=f"{short_name(h['instrument'])} has no recorded price, so the total leaves "
                "it out.",
                element="sources.add",
            )
            for h in portfolio["holdings"]
            if h["market_value"]["value"] is None
        ]
        if cash["value"] is None:
            gaps.append(
                Gap(
                    label="No cash balance",
                    detail="Cash isn’t recorded, so the total covers investments only.",
                    element="sources.add",
                )
            )
        if stale:
            gaps.append(
                Gap(
                    label="Older prices",
                    detail="Some prices are old, so today’s value may be different.",
                    element="sources.add",
                )
            )
        gaps += [
            Gap(
                label="Unconfirmed name",
                detail=f"Kosh can’t confirm which company {short_name(h['instrument'])} is.",
            )
            for h in portfolio["holdings"]
            if not verified_name(h["instrument"])
        ]
        if portfolio["performance"]["value"] is None:
            gaps.append(
                Gap(
                    label=NO_RETURN,
                    detail="A return needs earlier balances and every deposit and withdrawal.",
                )
            )
        card = SummaryCard(
            total=portfolio["equity"]["value"] or portfolio["known_subtotal"]["value"] or "0.00",
            complete=portfolio["equity"]["value"] is not None,
            invested=money(invested),
            cash=cash["value"],
            cash_as_of=cash["as_of"],
            priced_from=dates[0] if dates else None,
            priced_to=dates[-1] if dates else None,
            stale=stale,
            gaps=gaps,
        )
        self._record(
            "get_portfolio_summary",
            "Recorded balances",
            self._observed([h["instrument"] for h in portfolio["holdings"]]),
        )
        self.cards.append(card)
        return card

    def _get_performance(self, args: NoArgs) -> PerformanceCard | None:
        portfolio = self.state["portfolio"]
        measured, period = portfolio["performance"], portfolio["period"]
        if measured["value"] is None or not period:
            return None
        card = PerformanceCard(
            return_pct=measured["value"],
            **{key: period[key] for key in ("start", "end", "opening", "closing")},
            net_flow=period["net_flow"],
            gain=period["gain"],
        )
        figure = self._figure("return", "Return over the period", measured)
        self._record("get_performance", "Measured return", [figure])
        self.cards.append(card)
        return card

    def paid(self) -> list[tuple[str, str, str]]:
        """Recorded cost and last value for each holding that has both."""
        return [
            (short_name(h["instrument"]), h["basis"]["value"], h["market_value"]["value"])
            for h in self.state["portfolio"]["holdings"]
            if h.get("basis") and h["basis"]["value"] and h["market_value"]["value"]
        ]

    def _ranked(self, row: dict[str, Any]) -> RankedHolding:
        return RankedHolding(
            instrument=row["instrument"],
            name=short_name(row["instrument"]),
            verified=verified_name(row["instrument"]),
            value=row["value"],
            share_pct=row["share_pct"],
            as_of=row["as_of"],
            is_cash=row["instrument"] == CASH,
        )

    def _list_holdings(self, args: HoldingsArgs) -> RankingCard:
        rows = self.state["allocation"]
        priced = [r for r in rows if r["instrument"] != CASH and r["value"] is not None]
        priced.sort(key=lambda r: decimal(r["value"]), reverse=args.order == "largest")
        cash = next((r for r in rows if r["instrument"] == CASH and r["value"] is not None), None)
        card = RankingCard(
            order=args.order,
            rows=[self._ranked(r) for r in priced[: args.limit]],
            cash=self._ranked(cash) if cash else None,
            unpriced=[short_name(r["instrument"]) for r in rows if r["value"] is None],
        )
        self._record(
            "list_holdings",
            f"Investments by recorded value, {args.order} first",
            self._observed([row.instrument for row in card.rows]),
        )
        self.cards.append(card)
        return card

    def _find_holding(self, args: HoldingArgs) -> HoldingCard:
        holding = self._holding(args.instrument)
        row = next(r for r in self.state["allocation"] if r["instrument"] == args.instrument)
        if row["value"] is None:
            raise DomainError(
                f"You hold {holding['quantity']} units of {short_name(args.instrument)}, but there "
                "is no recorded price, so I can’t say what they are worth."
            )
        card = HoldingCard(
            holding=self._ranked(row),
            quantity=holding["quantity"],
            price=holding["mark"]["value"],
            price_as_of=holding["mark"]["as_of"],
            status=holding["market_value"]["status"],
        )
        self._record("find_holding", card.holding.name, self._observed([args.instrument]))
        self.cards.append(card)
        return card

    # Explaining --------------------------------------------------------------

    def _explain_feature(self, args: FeatureArgs) -> FeatureCard:
        card = FeatureCard(
            route=args.route,
            items=[
                FeatureItem(
                    label=ELEMENTS[element].label,
                    detail=ELEMENTS[element].detail,
                    element=element,
                    ask=ELEMENTS[element].ask,
                )
                for element in PAGES[args.route].elements
            ],
        )
        self.cards.append(card)
        return card

    def _show_example(self, args: ExampleArgs) -> ExampleCard:
        card = price_example([Decimal(p) for p in args.percents])
        self.cards.append(card)
        return card

    # Calculating -------------------------------------------------------------

    def _simulate_market_shock(self, args: MoveArgs) -> PriceCard:
        card = PriceCard(cases=[price_move(self.state, moves) for moves in args.cases])
        figures = self._observed([row.instrument for row in card.cases[0].rows])
        for number, case in enumerate(card.cases, 1):
            figures += [
                self._hypothetical(f"case{number}:total", "What-if total", case.total_after),
                self._hypothetical(f"case{number}:change", "Change in total", case.change),
            ]
        self._record(
            "simulate_market_shock", "Price move on recorded balances", figures, hypothetical=True
        )
        self.cards.append(card)
        return card

    def _hypothetical(self, ref: str, label: str, value: str) -> ToolFigure:
        return ToolFigure(
            ref=ref,
            label=label,
            value=value,
            unit="INR",
            as_of=self.as_of,
            status="supported",
            category="scenario_assumption",
            reason="A what-if calculation, not a transaction or a forecast.",
        )

    def goal_plan(self) -> Plan:
        if not self.state["active_goal"]:
            raise DomainError(
                "There is no approved goal yet, so I have nothing to compare with. Set an amount "
                "and a date in Overview first."
            )
        return Plan.model_validate(self.state["plan"])

    def moved_start(self, plan: Plan, moves: dict[str, str]) -> Decimal:
        """How much a price change adds to what is set aside for the goal, or takes off it."""
        return sum(
            (
                decimal(units)
                * decimal(self._holding(item)["mark"]["value"])
                * Decimal(moves[item])
                / 100
                for item, units in plan.assignments.items()
                if item in moves and decimal(units)
            ),
            Decimal(0),
        )

    def _changed_path(self, plan: Plan, args: "GoalPathArgs") -> GoalPath:
        """The path from another starting amount, or with some payments left out."""
        path = self._goal_path(plan)
        recorded = assigned_value(plan, self.state["portfolio"])[0]
        assert recorded is not None  # or the path above would have refused
        start = decimal(args.start or recorded) + self.moved_start(plan, args.moves)
        common = {
            "target": plan.target,
            "annual_return": plan.annual_return,
            "inflation": "0",
        }
        when, begun = self.as_of, money(start)
        if args.skip:
            when = add_months(self.as_of, args.skip)
            if day(when) >= day(plan.target_date):
                raise DomainError("That would skip every payment before the goal’s date.")
            waited = calculate_goal(
                **common, monthly="0", target_date=when, as_of=self.as_of, current=begun
            )
            begun = waited["scenario_value"] or begun
        ended = calculate_goal(
            **common,
            monthly=plan.monthly,
            target_date=plan.target_date,
            as_of=when,
            current=begun,
        )["scenario_value"]
        assert ended is not None
        return path.model_copy(
            update={
                "end_value": ended,
                "shortfall": money(max(decimal(plan.target) - decimal(ended), Decimal(0))),
                "start": money(start) if money(start) != money(decimal(recorded)) else None,
                "skipped": args.skip,
            }
        )

    def _dearer(self, plan: Plan, rate: str) -> str:
        """What the goal's amount today would be on its date, if prices rose at this rate."""
        found = calculate_goal(
            target=plan.target,
            target_date=plan.target_date,
            monthly="0",
            annual_return="0",
            inflation=rate,
            as_of=self.as_of,
            current="0",
        )["inflated_target"]
        assert found is not None
        return found

    def _goal_path(self, plan: Plan) -> GoalPath:
        result = preview(plan, self.state["portfolio"], self.as_of)
        if result["state"] == "deadline_reached":
            raise DomainError("Choose a target date in the future.")
        if result["gap"] is None:
            raise DomainError(
                "One of the investments set aside for this goal has no recorded price, so the path "
                "can’t be calculated. Add a dated price in Sources."
            )
        return GoalPath(
            monthly=money(decimal(plan.monthly)),
            target_date=plan.target_date,
            annual_return=plan.annual_return,
            end_value=result["calculation"]["scenario_value"],
            shortfall=result["gap"],
        )

    def _older_prices(self, plan: Plan) -> list[str]:
        return [
            f"{short_name(item)}: {self._holding(item)['mark']['as_of']}"
            for item, units in plan.assignments.items()
            if decimal(units) and self._holding(item)["mark"]["status"] == "stale"
        ]

    def _get_goal(self, args: NoArgs) -> GoalCard:
        plan = self.goal_plan()
        saved = self._goal_path(plan)
        card = GoalCard(
            title=plan.title,
            target=money(decimal(plan.target)),
            saved=saved,
            revision=self.revision,
            older_prices=self._older_prices(plan),
        )
        self._record(
            "get_goal",
            "Saved plan at its date",
            [self._hypothetical("goal:saved", "Saved plan at its date", saved.end_value)],
            hypothetical=True,
        )
        self.cards.append(card)
        return card

    def _simulate_goal_path(self, args: GoalPathArgs) -> GoalCard:
        plan, today = self.goal_plan(), None
        if args.prices_rise and decimal(args.prices_rise):
            today = money(decimal(plan.target))
            plan = plan.model_copy(update={"target": self._dearer(plan, args.prices_rise)})

        def path(inputs: GoalInputs) -> GoalPath:
            changes = {name: getattr(inputs, name) for name in PLAN_INPUTS}
            changed = plan.model_copy(update=changes)
            if inputs is args and (args.moves or args.start or args.skip):
                return self._changed_path(changed, args)
            return self._goal_path(changed)

        saved, proposed = self._goal_path(plan), path(args)
        beside = path(args.beside) if args.beside else None
        card = GoalCard(
            title=plan.title,
            target=money(decimal(plan.target)),
            target_today=today,
            saved=saved,
            proposed=None if today and proposed == saved else proposed,
            beside=beside,
            difference=money(decimal(proposed.end_value) - decimal(saved.end_value)),
            revision=self.revision,
            older_prices=self._older_prices(plan),
        )
        self._record(
            "simulate_goal_path",
            "Saved plan and what-if plan over their own dates",
            [
                self._hypothetical("goal:saved", "Saved plan at its date", saved.end_value),
                self._hypothetical("goal:proposed", "What-if plan at its date", proposed.end_value),
                *(
                    [self._hypothetical("goal:beside", "Second plan at its date", beside.end_value)]
                    if beside
                    else []
                ),
            ],
            hypothetical=True,
        )
        self.cards.append(card)
        return card

    def _reach_goal(self, args: ReachArgs) -> Reach:
        plan = self.goal_plan()
        if args.target:
            plan = plan.model_copy(update={"target": args.target})
        if args.target_date:
            if day(args.target_date) <= day(self.as_of):
                raise DomainError("Choose a target date in the future.")
            plan = plan.model_copy(update={"target_date": args.target_date})
        target, saved = decimal(plan.target), self._goal_path(plan)
        # A price fall comes off what is set aside today, and every ending with it.
        moved = GoalPathArgs(
            monthly="0", target_date=self.as_of, annual_return="0", moves=args.moves
        )
        if args.moves:
            saved = self._changed_path(plan, moved)

        def ending(monthly: Decimal) -> Decimal:
            changed = plan.model_copy(update={"monthly": money(monthly)})
            path = self._changed_path(changed, moved) if args.moves else self._goal_path(changed)
            return decimal(path.end_value)

        # The end value rises by the same amount for every rupee added each month.
        nothing, step = ending(Decimal(0)), Decimal(10_000)
        each = (ending(step) - nothing) / step
        needed = max((target - nothing) / each, Decimal(0)).to_integral_value(ROUND_CEILING)
        while ending(needed) < target:  # paise lost to rounding
            needed += 1

        def there(months: int) -> bool:
            date = add_months(self.as_of, months)
            later = plan.model_copy(update={"target_date": date})
            path = self._changed_path(later, moved) if args.moves else self._goal_path(later)
            return not decimal(path.shortfall)

        reached_on = None
        if decimal(plan.annual_return) >= 0 and there(600):
            early, late = 0, 600
            while late - early > 1:
                middle = (early + late) // 2
                early, late = (early, middle) if there(middle) else (middle, late)
            reached_on = add_months(self.as_of, late)
        found = Reach(
            target=money(target), saved=saved, needed=money(needed), reached_on=reached_on
        )
        proposed = plan.model_copy(update={"monthly": found.needed})
        self._record(
            "reach_goal",
            "What it takes to reach the goal",
            [
                self._hypothetical("goal:saved", "Saved plan at its date", saved.end_value),
                self._hypothetical("goal:needed", "Needed each month", found.needed),
            ],
            hypothetical=True,
        )
        self.cards.append(
            GoalCard(
                title=plan.title,
                target=found.target,
                saved=saved,
                proposed=(
                    self._changed_path(proposed, moved) if args.moves else self._goal_path(proposed)
                )
                if decimal(saved.shortfall)
                else None,
                difference=money(ending(needed) - decimal(saved.end_value))
                if decimal(saved.shortfall)
                else None,
                beside=self._goal_path(plan.model_copy(update={"target_date": reached_on}))
                if args.both and reached_on and decimal(saved.shortfall)
                else None,
                revision=self.revision,
                older_prices=self._older_prices(plan),
            )
        )
        return found

    def _compare_allocation(self, args: MixInputs) -> MixCard:
        portfolio, now = self.state["portfolio"], self.state["allocation"]
        compared = allocation_comparison(args.weights, portfolio)
        total = decimal(portfolio["equity"]["value"])
        shares = {row["instrument"]: row["share_pct"] for row in now}
        card = MixCard(
            total=money(total),
            revision=self.revision,
            weights=args.weights,
            rows=[
                MixRow(
                    instrument=row["instrument"],
                    name=short_name(row["instrument"]),
                    before=row["original"],
                    before_pct=shares.get(row["instrument"]) or "0",
                    after=row["proposed"],
                    after_pct=percent_text(round(decimal(row["weight"]), 2)),
                    change=row["delta"],
                )
                for row in compared
            ],
        )
        figures = self._observed([row.instrument for row in card.rows])
        figures += [
            self._hypothetical(f"mix:{row.instrument}", f"What-if {row.name}", row.after)
            for row in card.rows
        ]
        self._record("compare_allocation", "A different mix", figures, hypothetical=True)
        self.cards.append(card)
        return card

    def _draft_goal(self, args: GoalDraftArgs) -> GoalDraft:
        goal = self.goal_plan() if self.state["active_goal"] else None
        target = args.target or (goal.target if goal else None)
        date = args.target_date or (goal.target_date if goal else None)
        if target is None or date is None or not decimal(target):
            raise DomainError("A goal needs an amount and a date.")
        months = 0
        while months <= 600 and day(add_months(self.as_of, months + 1)) <= day(date):
            months += 1
        if not 1 <= months <= 600:
            raise DomainError("Choose a date between one month and 50 years from now.")
        each = (decimal(target) / months).to_integral_value(rounding=ROUND_CEILING)
        needed = None if goal else money(each)
        monthly = args.monthly or (goal.monthly if goal else needed) or "0"
        draft = GoalDraft(
            title=args.title or (goal.title if goal else "My goal"),
            target=money(decimal(target)),
            target_date=date,
            monthly=money(decimal(monthly)),
            annual_return=goal.annual_return if goal else "0",
            replaces=goal.title if goal else None,
            needed=needed,
        )
        if goal:
            changed = {"target": draft.target, "target_date": date, "monthly": draft.monthly}
            draft.path = self._goal_path(goal.model_copy(update=changed))
            figures = [
                self._hypothetical("goal:draft", "New plan at its date", draft.path.end_value)
            ]
            self._record("draft_goal", "A changed goal", figures, hypothetical=True)
        return draft

    # Strategy tests ----------------------------------------------------------

    def finished_tests(self) -> list[tuple[str, StrategyReport]]:
        """Tests with a result, newest first."""
        return [
            (test["id"], StrategyReport.model_validate(test["report"]))
            for test in self._list_tests()
            if test["report"]
        ]

    def _finished(self, run: str | None) -> tuple[str, StrategyReport]:
        for identity, summary in self.finished_tests():
            if run in {None, identity}:
                return identity, summary
        raise DomainError(
            "There is no finished test in this book yet."
            if run is None
            else "That test is not in this book."
        )

    def _on_screen(self, run: str) -> bool:
        test = self.workspace.test
        return self.workspace.route == "lab" and test is not None and test.run == run

    def _get_strategy_result(self, args: StrategyArgs) -> StrategyFacts:
        identity, summary = self._finished(args.run)
        record = self._load_test(identity)
        if record is None:
            raise DomainError("That test is not in this book.")
        found = facts(record, summary, args.line, args.date, args.moment)
        self._record(
            "get_strategy_result",
            f"{summary.rule}, simulated from {summary.start} to {summary.end}",
            [
                ToolFigure(
                    ref=f"test:{identity}:{line.line}:{name}",
                    label=f"{line.name}, {label}",
                    value=value,
                    unit=unit,
                    as_of=summary.end,
                    status="supported",
                    category="computed_result",
                    reason="A replay of past prices, not something that happened to your money.",
                    sources=[identity],
                )
                for line in summary.lines
                for name, label, value, unit in (
                    ("final", "ended at", line.final, "INR"),
                    ("costs", "trading costs", line.costs, "INR"),
                    ("fall", "largest fall", line.fall.pct, "%"),
                )
            ],
            hypothetical=True,
        )
        if not self._on_screen(identity):
            # Beside the page itself, a copy of its table would only repeat it.
            self.cards.append(
                StrategyCard(run=identity, line=found.line, about=args.about, report=summary)
            )
        return found

    def _compare_strategy_tests(self, args: PairArgs) -> StrategyPair:
        tests = self.finished_tests()
        new = self._finished(args.run)
        older = [test for test in tests if test[0] != new[0]]
        old = self._finished(args.earlier) if args.earlier else older[0] if older else None
        if old is None or old[0] == new[0]:
            raise DomainError(
                "Only one test has finished in this book, so there is nothing to compare."
            )
        card = StrategyPair(
            runs=[new[0], old[0]],
            reports=[new[1], old[1]],
            differences=differences(new[1], old[1]),
        )
        self.cards.append(card)
        return card

    def _show_strategy_test(self, args: ShowTestArgs) -> ShowTest:
        _, summary = self._finished(args.run)
        if args.line not in {line.line for line in summary.lines}:
            raise DomainError("That test doesn’t have the line you asked about.")
        intent: ShowTest = self.add_intent(ShowTest, **args.model_dump())
        return intent

    def _draft_strategy_test(self, args: DraftArgs) -> DraftTest:
        known = {*READY, *(summary.rule_id for _, summary in self.finished_tests())}
        if args.rule is not None and args.rule not in known:
            raise DomainError("That rule is not in this book.")
        for cost in (args.fee_pct, args.gap_pct):
            if cost is not None and decimal(cost) > 1:
                raise DomainError("Each trading cost can be at most 1% of a trade.")
        if args.money is not None and decimal(args.money) <= 0:
            raise DomainError("A test needs some pretend money to start with.")
        intent: DraftTest = self.add_intent(DraftTest, **args.model_dump())
        return intent

    # Paper Practice ----------------------------------------------------------

    def practice_account(self, identity: str | None = None) -> PracticeAccount | None:
        """The account asked for, the one on screen, or the newest."""
        accounts = self._list_practice()
        shown = self.workspace.practice.account if self.workspace.practice else None
        for wanted in (identity, shown):
            found = next((item for item in accounts if item.id == wanted), None)
            if found or (wanted and wanted == identity):
                return found
        return accounts[0] if accounts else None

    def _get_paper_summary(self, args: PracticeArgs) -> PracticeAccount:
        account = self.practice_account(args.account)
        if account is None:
            raise DomainError(
                "That practice account is not in this book."
                if args.account
                else "There is no practice account in this book yet."
            )
        self._record(
            "get_paper_summary",
            f"{account.name}, pretend money at {account.market_date} prices",
            [
                self._pretend(account, "value", "Worth", account.value),
                self._pretend(account, "cash", "Pretend cash", account.cash),
                self._pretend(account, "held", "Set aside for open orders", account.held_back),
                self._pretend(account, "fees", "Fees so far", account.fees),
            ],
            hypothetical=True,
        )
        return account

    def _pretend(self, account: PracticeAccount, name: str, label: str, value: str) -> ToolFigure:
        return ToolFigure(
            ref=f"practice:{account.id}:{name}",
            label=label,
            value=value,
            unit="INR",
            as_of=account.market_date,
            status="supported",
            category="scenario_assumption",
            reason="Pretend money in a practice account, not part of your portfolio.",
        )

    def _trade(self, args: OrderArgs) -> tuple[PracticeAccount, PracticeInvestment, OrderCheck]:
        """Works out the units and checks the order the way the page does."""
        account = self._get_paper_summary(PracticeArgs(account=args.account))
        self.reads.pop()  # the order's own figures are recorded instead
        item = next((i for i in account.investments if i.instrument == args.instrument), None)
        if item is None:
            raise DomainError(
                f"{short_name(args.instrument)} isn’t in this practice account. It can only trade "
                "what was in the strategy test."
            )

        def check(units: Decimal) -> OrderCheck:
            return self._check_practice(account.id, item.instrument, args.side, units)

        step = decimal(item.step)
        if args.units is not None:
            units = decimal(args.units)
        elif args.amount is not None:
            units = decimal(args.amount) / decimal(item.price) // step * step
        else:
            most = decimal(check(step).most)
            units = most // (2 * step) * step if args.portion == "half" else most
        found = check(units or step)
        self._record(
            "check_practice_order",
            f"{args.side.capitalize()} {found.units} of {found.name} with pretend money",
            [
                self._pretend(account, "price", "Price a unit", found.price),
                self._pretend(account, "fee", "Fee", found.fee),
                self._pretend(account, "total", "Cash that would move", found.total),
            ],
            hypothetical=True,
        )
        return account, item, found

    def _check_practice_order(self, args: OrderArgs) -> OrderCheck:
        return self._trade(args)[2]

    def _draft_practice_order(self, args: DraftOrderArgs) -> DraftOrder:
        sized = args.units or args.amount or args.portion
        account, item, found = self._trade(args)
        if sized and found.problems:
            raise DomainError(" ".join(found.problems))
        intent: DraftOrder = self.add_intent(
            DraftOrder,
            account=account.id,
            side=args.side,
            instrument=item.instrument,
            units=plain(decimal(found.units)) if sized else None,
            outcome=args.outcome,
        )
        return intent

    # Asking the interface ----------------------------------------------------

    def _navigate(self, args: NavigateArgs) -> Navigate:
        intent: Navigate = self.add_intent(Navigate, route=args.route)
        return intent

    def _focus_element(self, args: FocusArgs) -> FocusElement:
        if args.element == "paper.orders" and args.entity is not None:
            account = self.practice_account()
            if account is None or args.entity not in {order.id for order in account.orders}:
                raise DomainError("That order is not in this practice account.")
        elif args.entity is not None and args.entity != CASH:
            self._holding(args.entity)
        intent: FocusElement = self.add_intent(
            FocusElement,
            route=ELEMENTS[args.element].route,
            element=args.element,
            entity=args.entity,
        )
        return intent

    def _select_view(self, args: ViewArgs) -> SelectView:
        intent: SelectView = self.add_intent(SelectView, view=args.view)
        return intent

    def _show_scenario(self, args: ScenarioArgs) -> ShowScenario:
        """Recalculate before showing, so an invalid or foreign input never reaches the page."""
        if isinstance(args.inputs, PriceInputs):
            price_move(self.state, args.inputs.moves)
        elif isinstance(args.inputs, MixInputs):
            allocation_comparison(args.inputs.weights, self.state["portfolio"])
        else:
            self._goal_path(
                self.goal_plan().model_copy(update=args.inputs.model_dump(exclude={"kind"}))
            )
        intent: ShowScenario = self.add_intent(
            ShowScenario, revision=self.revision, inputs=args.inputs
        )
        return intent

    def _draft_records(self, args: RecordArgs) -> DraftRecords:
        if self.state["setup"]["mode"] == "sample":
            raise DomainError(
                "This book is a sample with made-up investments. Your own records go in a separate "
                "book, so the two can never mix."
            )
        if args.instrument is not None:
            known = {h["instrument"] for h in self.state["portfolio"]["holdings"]}
            if args.instrument not in (known | set(verified_names())) - set(SAMPLES):
                raise DomainError("Kosh can’t confirm which investment that is.")
        intent: DraftRecords = self.add_intent(DraftRecords, **args.model_dump())
        return intent

    def _clear_scenario(self, args: NoArgs) -> ClearScenario:
        intent: ClearScenario = self.add_intent(ClearScenario)
        return intent


def cash_row(result: PriceMoveResult) -> str | None:
    return next((row.before for row in result.rows if row.instrument == CASH), None)


__all__ = ["CAPABILITIES", "Toolbox", "cash_row", "share"]
