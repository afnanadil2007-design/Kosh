"""Checked product responses for OpenAPI and the production frontend contract.

Frozen simulation specifications/results are versioned JSON artifacts. Their enclosing
record and lifecycle are typed here; the numerical engine validates the artifact shape.
Source dataclasses are reused so normalization and API provenance do not diverge.
"""

from typing import Any, Literal

from pydantic import Field

from kosh import contracts as c
from kosh.api_types import Contract
from kosh.companion_contracts import Plan, Profile, Setup
from kosh.period_return import ReturnPeriod
from kosh.sources import (
    Observation,
    ObservationConflict,
    ObservationCoverage,
    ProviderContract,
)
from kosh.strategy_report import StrategyRun

FigureStatus = Literal[
    "supported", "missing", "stale", "conflicting", "unsupported", "not_applicable"
]


class CompanionHolding(c.Holding):
    observed_at: str | None = None


class CompanionPortfolio(Contract):
    """Same ledger figures plus source-observation coverage extensions.

    A separate response type avoids narrowing a mutable list on c.Portfolio. Every
    financial field still uses the existing Figure/Fact contract and Decimal authority.
    """

    method_version: Literal["kosh-ledger-1"] = "kosh-ledger-1"
    as_of: str
    cash: c.Figure
    equity: c.Figure
    known_subtotal: c.Figure
    holdings: list[CompanionHolding]
    realized: c.Figure
    performance: c.Figure
    period: ReturnPeriod | None = None
    ledger: list[c.Fact]
    approved_entries: int
    account: str
    unknowns: list[str] = Field(default_factory=list)


class SourceRecord(Contract):
    id: str
    source_hash: str
    status: Literal["staged", "approved"]
    # Staging returns the just-created source before a later state read adds its date.
    created_at: str | None = None
    observations: list[Observation]
    coverage: list[ObservationCoverage]
    warnings: list[str]
    parser_version: Literal["kosh-observation-v1"]
    sample: bool
    source_id: str
    provider: str
    account_id: str
    duplicates: int = Field(ge=0)
    conflicts: list[ObservationConflict]
    # Why this preview can't be saved, when that is already known.
    blocked: str | None = None
    history_eligible: bool = False
    confirm_complete_closes: bool = False


class GoalPathPoint(Contract):
    date: str
    contributions: str
    scenario: str


class AllocationComparison(Contract):
    instrument: str
    original: str | None
    proposed: str
    delta: str | None = None
    weight: str


class GoalPreviewResponse(Contract):
    remaining_target: str | None = None
    target_date: str | None = None
    current: str | None
    gap: str | None
    warnings: list[str]
    state: Literal["ready", "deadline_reached", "needs_review"]
    calculation: c.GoalCalculation | None
    points: list[GoalPathPoint]
    saved_path: list[GoalPathPoint] = Field(default_factory=list)
    saved_delta: str | None = None
    saved_gap: str | None = None
    unassigned_known_value: str | None = None
    allocation: list[AllocationComparison] = Field(default_factory=list)


class ActivityRecord(Contract):
    kind: str
    amount: str | None
    fee: str | None
    instrument: str | None
    date: str
    source: str


class ContributionPattern(Contract):
    value: Literal["regular", "irregular"]
    evidence: list[str | None]
    reason: str


class ProfileRevision(Contract):
    id: str
    created_at: str
    profile: Profile


class ScenarioRecord(Contract):
    kind: Literal["goal", "allocation"] = "goal"
    id: str
    created_at: str
    name: str
    plan: Plan
    weights: dict[str, str]
    result: GoalPreviewResponse
    status: Literal["proposal_only"]
    baseline_goal_id: str | None = None
    baseline: GoalPreviewResponse | None = None


class ExperimentRecord(Contract):
    id: str
    status: Literal["running", "completed", "failed", "cancelled"]
    created_at: str
    specification: dict[str, Any]
    result: dict[str, Any] | None
    error: str | None


class JournalRecord(Contract):
    id: str
    created_at: str
    title: str
    text: str
    goal_id: str | None
    experiment_id: str | None
    portfolio_snapshot: CompanionPortfolio | None = None
    goal_snapshot: c.Goal | None = None
    revision: int = 0
    tags: list[str] = Field(default_factory=list)
    updated_at: str | None = None


class AllocationPart(Contract):
    instrument: str
    name: str
    value: str | None
    status: FigureStatus
    as_of: str
    share_pct: str | None


class CompanionState(Contract):
    portfolio_version: str | None = None
    setup: Setup
    portfolio: CompanionPortfolio
    goals: list[c.Goal]
    active_goal: c.Goal | None
    goal_status: GoalPreviewResponse | None
    plan: Plan
    activity: list[ActivityRecord]
    sources: list[SourceRecord]
    pattern: ContributionPattern | None
    schedules: list[Observation]
    provider: ProviderContract
    profiles: list[ProfileRevision]
    scenarios: list[ScenarioRecord]
    runs: list[StrategyRun]
    journal: list[JournalRecord]
    allocation: list[AllocationPart]
    names: dict[str, str]
    as_of: str
    has_legacy: bool
    sample: bool
