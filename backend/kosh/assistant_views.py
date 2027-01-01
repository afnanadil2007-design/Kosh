"""Read-only response catalogue. No provider argument can supply a view or action."""

import hashlib
import json
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self

from pydantic import Field, model_validator

from kosh.api_types import Contract
from kosh.common import day
from kosh.companion_responses import GoalPathPoint

if TYPE_CHECKING:
    from kosh.assistant_runtime import AssistantAnswer

Amount = Annotated[str, Field(pattern=r"^\d{1,24}(\.\d{1,8})?$")]
Identity = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")]


HYPOTHETICAL = {
    "run_strategy_comparison",
    "compare_contribution",
    "get_scenario",
    "simulate_market_shock",
    "simulate_goal_path",
}


class Binding(Contract):
    version: Literal[1]
    book_id: Identity
    turn_id: Identity
    revision: int = Field(ge=0)
    as_of: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


class ToolReceipt(Binding):
    tool: str = Field(max_length=60)
    result_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    thread_id: str = Field(max_length=100)
    key: str = Field(pattern=r"^[a-f0-9]{64}$")
    risk: Literal["read", "hypothetical"]
    status: Literal["checked", "limited", "cached"]
    elapsed_ms: int = Field(ge=0)


class ViewBase(Binding):
    result_id: Identity
    currency: Literal["INR"]
    component_id: str = Field(pattern=r"^[a-f0-9]{64}$")


class PortfolioView(ViewBase):
    kind: Literal["portfolio"]
    action: Literal["overview", "sources"]


class StrategyView(ViewBase):
    kind: Literal["strategy"]
    action: Literal["lab"]
    family: Literal["sma", "rebalance", "rules", "baseline"]


class GoalView(ViewBase):
    kind: Literal["goal"]
    action: Literal["scenario"]
    goal_id: Identity
    target: Amount
    monthly: Amount
    annual_return: str = Field(pattern=r"^-?\d{1,3}(\.\d{1,8})?$")
    gap: Amount
    points: list[GoalPathPoint] = Field(min_length=2, max_length=602)
    baseline: list[GoalPathPoint] = Field(max_length=602)
    baseline_gap: Amount | None
    baseline_monthly: Amount | None
    baseline_rate: str | None = Field(pattern=r"^-?\d{1,3}(\.\d{1,8})?$")
    basis: Literal["confirmed", "draft"]

    @model_validator(mode="after")
    def verify_paths(self) -> Self:
        for path, gap in ((self.points, self.gap), (self.baseline, self.baseline_gap)):
            if not path and gap is None:
                continue
            if not path or gap is None or path[0].date != self.as_of:
                raise ValueError("A complete dated path is required.")
            previous = ""
            for entry in path:
                if day(entry.date).isoformat() <= previous:
                    raise ValueError("Path dates must increase.")
                previous = entry.date
                for number in [entry.scenario, entry.contributions]:
                    if len(number) > 30 or not number.replace(".", "", 1).isdigit():
                        raise ValueError("Only finite nonnegative amounts are supported.")
            if Decimal(gap) != max(Decimal(0), Decimal(self.target) - Decimal(path[-1].scenario)):
                raise ValueError("Gap must match the target and final point.")
        if self.baseline and [p.date for p in self.points] != [p.date for p in self.baseline]:
            raise ValueError("Comparison dates differ.")
        return self


AssistantView = Annotated[PortfolioView | StrategyView | GoalView, Field(discriminator="kind")]


def digest(data: object) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def binding(answer: "AssistantAnswer") -> dict[str, Any]:
    return dict(
        version=1,
        turn_id=answer.id,
        book_id=answer.book_id,
        revision=answer.book_revision,
        as_of=answer.as_of,
    )


def receipts(answer: "AssistantAnswer") -> list[ToolReceipt]:
    return [
        ToolReceipt(
            **binding(answer),
            tool=t.name,
            result_digest=digest(t.model_dump()),
            thread_id=answer.conversation_id,
            key=digest([binding(answer), answer.conversation_id, index, t.name, t.model_dump()]),
            risk="hypothetical" if t.name in HYPOTHETICAL else "read",
            status="cached"
            if answer.cache_hit
            else "limited"
            if t.category in {"unknown", "limitation"}
            else "checked",
            elapsed_ms=0 if answer.cache_hit else t._elapsed_ms,
        )
        for index, t in enumerate(answer.tools)
    ]


def presentation(answer: "AssistantAnswer", snapshot: dict[str, Any]) -> AssistantView | None:
    if not answer.tools or answer.mode == "cancelled" or answer.as_of != snapshot.get("as_of"):
        return None
    prior = snapshot.get("_gap_view") if not answer.cache_hit else answer.view
    if answer.cache_hit or prior is not None:
        if not prior:
            return None
        # The validated cached view belongs to the exact result, including transient comparisons.
        cached: AssistantView = prior.model_copy(update=binding(answer))
        cached.component_id = digest(cached.model_dump(exclude={"component_id"}))
        return cached
    names = {t.name for t in answer.tools}
    refs = {f.ref: f for t in answer.tools for f in t.figures}
    context = answer.context
    base = {**binding(answer), "currency": "INR", "component_id": "0" * 64}
    view: AssistantView
    if context.experiment_id and names & {"get_experiment", "run_strategy_comparison"}:
        run = next((item for item in snapshot["runs"] if item["id"] == context.experiment_id), None)
        if not run or run["status"] != "completed" or not run["result"] or not refs:
            return None
        view = StrategyView(
            **base,
            kind="strategy",
            action="lab",
            result_id=run["id"],
            family=context.strategy_family or "sma",
        )
    elif (goal := snapshot.get("active_goal")) and (
        "goal:endpoint" in refs or "scenario:endpoint" in refs or "compare_contribution" in names
    ):
        selected = snapshot.get("_comparison") or snapshot.get("assistant_scenario")
        if context.scenario_id or (not selected and "goal:endpoint" not in refs):
            return None
        plan = selected["plan"] if selected else snapshot["plan"]
        path = selected["result"] if selected else snapshot["goal_status"]
        if not path or not path["points"] or path["gap"] is None:
            return None
        baseline = path.get("saved_path") or []
        prior = (selected or {}).get("basis") or snapshot["plan"]
        view = GoalView(
            **base,
            kind="goal",
            action="scenario",
            result_id=selected["id"] if selected else goal["id"],
            goal_id=goal["id"],
            target=plan["target"],
            monthly=plan["monthly"],
            annual_return=plan["annual_return"],
            gap=path["gap"],
            points=path["points"],
            baseline=baseline,
            baseline_gap=path.get("saved_gap"),
            baseline_monthly=prior["monthly"] if baseline else None,
            baseline_rate=prior["annual_return"] if baseline else None,
            basis="draft" if (selected or {}).get("basis") else "confirmed",
        )
    elif (
        "get_holdings" in names
        and context.source_version
        and (
            "portfolio:scope" in refs
            or "portfolio:subtotal" in refs
            or any(
                t.details.get("topic")
                in {
                    "portfolio_allocation",
                    "portfolio_exposure",
                    "portfolio_performance",
                    "portfolio_profit",
                }
                for t in answer.tools
            )
        )
    ):
        missing = (
            any(
                t.details.get("topic") in {"portfolio_performance", "portfolio_profit"}
                for t in answer.tools
            )
            and "portfolio:return" not in refs
        )
        view = PortfolioView(
            **base,
            kind="portfolio",
            action="sources" if missing else "overview",
            result_id=context.source_version,
        )
    else:
        return None
    view.component_id = digest(view.model_dump(exclude={"component_id"}))
    return view


def valid_view(answer: "AssistantAnswer") -> bool:
    view = answer.view
    if view is None:
        return True
    if any(getattr(view, key) != value for key, value in binding(answer).items()):
        return False
    if view.component_id != digest(view.model_dump(exclude={"component_id"})):
        return False
    if isinstance(view, PortfolioView):
        return view.result_id == answer.context.source_version
    if isinstance(view, StrategyView):
        family = "buy_hold" if view.family == "baseline" else view.family
        figures = [
            f
            for read in answer.tools
            if read.name in {"get_experiment", "run_strategy_comparison"}
            for f in read.figures
            if f.ref.startswith("experiment:")
        ]
        return (
            view.result_id == answer.context.experiment_id
            and view.family == (answer.context.strategy_family or "sma")
            and any(f.ref.startswith(f"experiment:{family}:") for f in figures)
            and all(f.sources == [view.result_id] for f in figures)
        )
    if view.goal_id != answer.context.goal_version:
        return False
    if any(t.name == "compare_contribution" for t in answer.tools):
        expected = {
            "new_monthly": view.monthly,
            "new_gap": view.gap,
            "base_gap": view.baseline_gap,
            "base_monthly": view.baseline_monthly,
            "growth": view.annual_return,
            "target": view.target,
        }
        values = {
            f.ref: f.value
            for t in answer.tools
            if t.name == "compare_contribution"
            for f in t.figures
        }
        return all(
            value is not None and values.get(f"comparison:{view.result_id}:{key}") == value
            for key, value in expected.items()
        )
    return view.result_id == (answer.context.scenario_snapshot or view.goal_id)
