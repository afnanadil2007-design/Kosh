"""HTTP contracts. Domain functions accept plain Python values."""

from typing import Literal

from pydantic import Field

from kosh.api_types import Contract as Contract
from kosh.api_types import Figure as Figure
from kosh.research_contracts import ResearchAnswer


class Fact(Contract):
    event_id: str
    date: str
    type: str
    instrument: str
    quantity: str
    amount: str
    fee: str
    currency: str
    basis: str
    corrects: str
    source: str


class PreviewRow(Contract):
    row: int
    raw: dict[str, str]
    fact: Fact | None
    issues: list[str]
    approved: bool = False
    can_approve: bool = False


class Reconciliation(Contract):
    id: str
    date: str
    instrument: str
    unit: str
    reported: str
    reconstructed: str
    difference: str
    status: str


class Batch(Contract):
    id: str
    name: str
    source_hash: str
    snapshot_hash: str
    created_at: str
    status: str
    rows: list[PreviewRow]
    reconciliation: list[Reconciliation]
    replay_error: str | None
    acknowledgments: dict[str, str]


class ImportRequest(Contract):
    name: str = Field(min_length=1, max_length=100)
    statement: str = Field(max_length=500000)
    snapshot: str = Field(max_length=100000)


class ApprovalRequest(Contract):
    rows: list[int] = Field(min_length=1, max_length=2000)
    acknowledge: bool = False


class AcknowledgeRequest(Contract):
    issue_id: str
    note: str = Field(min_length=8, max_length=500)


class Holding(Contract):
    instrument: str
    name: str
    quantity: str
    basis: Figure
    mark: Figure
    market_value: Figure
    unrealized: Figure


class Portfolio(Contract):
    method_version: Literal["kosh-ledger-1"] = "kosh-ledger-1"
    as_of: str
    cash: Figure
    equity: Figure
    known_subtotal: Figure
    holdings: list[Holding]
    realized: Figure
    performance: Figure
    ledger: list[Fact]
    approved_entries: int
    account: str = "Personal research book · INR"


class GoalInput(Contract):
    title: str = Field(min_length=2, max_length=100)
    target: str
    target_date: str
    monthly: str
    annual_return: str = "0"
    inflation: str = "0"
    root_id: str | None = None
    expected_sequence: int | None = None
    expected_dataset_hash: str | None = None


class GoalCalculation(Contract):
    method_version: Literal["kosh-goal-1", "kosh-goal-2"] = "kosh-goal-1"
    months: str
    progress_pct: str | None
    gap: str | None
    required_monthly: str | None
    scenario_value: str | None
    inflated_target: str | None
    reason: str


class Goal(GoalInput):
    assignments: dict[str, str] | None = None
    assigned_cash: str = "0"
    approval_snapshot_id: str | None = None
    id: str
    version: int
    created_at: str
    approved_at: str | None
    scope: str
    as_of: str
    calculation: GoalCalculation
    valuation: Figure


class ResearchInput(Contract):
    title: str = Field(min_length=3, max_length=120)
    claim: str = Field(min_length=8, max_length=2000)
    source_title: str = Field(min_length=3, max_length=120)
    url: str = Field(min_length=8, max_length=1000)
    published: str
    accessed: str
    location: str = Field(min_length=2, max_length=300)
    passage: str = Field(min_length=8, max_length=3000)


class Research(ResearchInput):
    id: str
    created_at: str


class ExperimentInput(Contract):
    fast: int = Field(ge=2, le=99)
    slow: int = Field(ge=3, le=100)
    start: str
    split: str
    end: str
    capital: str = "100000"
    commission_bps: str = "10"
    slippage_bps: str = "5"
    quantity_step: Literal["1", "0.1", "0.01"] = "1"
    allocation: str = "1"
    instrument: Literal["KOSH-EQUITY"] = "KOSH-EQUITY"
    adjustment_policy: Literal["synthetic-no-corporate-actions"] = "synthetic-no-corporate-actions"
    calendar: Literal["kosh-weekdays-v1"] = "kosh-weekdays-v1"
    engine_version: Literal["kosh-daily-1.0"] = "kosh-daily-1.0"


class FrozenSpecification(ExperimentInput):
    dataset_hash: str
    dataset_version: str
    frozen_at: str
    previous_held_out_runs: int


class CurvePoint(Contract):
    date: str
    equity: str
    cash: str
    position_value: str
    drawdown_pct: str


class SimulatedFill(Contract):
    date: str
    signal_date: str
    side: str
    quantity: str
    quoted_open: str
    fill_price: str
    commission: str
    slippage: str


class SimulatedTrade(Contract):
    entered_at: str
    exited_at: str
    net_pnl: str


class Segment(Contract):
    start: str
    end: str
    sessions: int
    initial: str
    final: str
    return_pct: str
    max_drawdown_pct: str
    commission: str
    slippage: str
    total_costs: str
    closed_trades: int
    exposure_pct: str
    sharpe: str | None
    sortino: str | None
    ratio_reason: str
    cagr: str | None
    cagr_reason: str
    ended_open: bool
    dropped_final_signal: bool
    curve: list[CurvePoint]
    fills: list[SimulatedFill]
    trades: list[SimulatedTrade]
    rejected: list[str]


class ExperimentResult(Contract):
    specification: ExperimentInput
    development: Segment
    held_out: Segment
    development_reference: Segment
    held_out_reference: Segment
    warmup_sessions: int
    limitations: list[str]


class Experiment(Contract):
    id: str
    created_at: str
    status: str
    specification: FrozenSpecification
    result: ExperimentResult | None
    error: str | None


class JournalInput(Contract):
    title: str = Field(min_length=3, max_length=120)
    decision_date: str
    review_date: str
    body: str = Field(min_length=10, max_length=4000)
    goal_id: str | None = None
    research_id: str | None = None
    experiment_id: str | None = None
    answer_id: str | None = None


class Journal(JournalInput):
    id: str
    created_at: str
    portfolio_snapshot: Portfolio
    goal_snapshot: Goal | None
    research_snapshot: Research | None
    experiment_snapshot: Experiment | None
    answer_snapshot: ResearchAnswer | None = None


class WatchItem(Contract):
    instrument: str
    name: str
    mark: Figure


class AllocationPart(Contract):
    id: str
    name: str
    quantity: str | None
    amount: Figure
    mark: Figure | None
    share_pct: str | None


class Composition(Contract):
    as_of: str
    complete: bool
    total: Figure
    known_subtotal: Figure
    parts: list[AllocationPart]
    method_version: str = "kosh-allocation-1"
    reason: str


class ReviewComparison(Contract):
    reviewed_at: str | None
    through_sequence: int
    new_facts: list[Fact]
    status_changes: list[str]


class ReviewRequest(Contract):
    expected_sequence: int = Field(ge=0)
    expected_dataset_hash: str


class ActivityEvent(Contract):
    fact: Fact
    category: str
    cash_effect: Figure


class ActivityDetail(ActivityEvent):
    before_cash: Figure
    after_cash: Figure
    before_units: Figure
    after_units: Figure
    before_basis: Figure
    after_basis: Figure
    sequence: int


class GoalPreviewInput(Contract):
    target: str
    monthly: str
    annual_return: str = "0"
    inflation: str = "0"
    target_date: str | None = None
    months: int | None = Field(default=None, ge=1, le=600)


class ScenarioPoint(Contract):
    month: int
    date: str
    baseline: str | None
    scenario: str | None


class GoalPreview(Contract):
    as_of: str
    target_date: str
    valuation: Figure
    calculation: GoalCalculation
    values: dict[str, str | None]
    widths: dict[str, str | None]
    scale: str
    points: list[ScenarioPoint] = Field(default_factory=list)
    basis_sequence: int
    dataset_hash: str


class StrategyDraftInput(Contract):
    text: str = Field(min_length=5, max_length=600)


class StrategyDraft(Contract):
    specification: ExperimentInput | None
    understood: list[str]
    assumptions: list[str]
    unsupported: list[str]
    requires_confirmation: bool = True


class Desk(Contract):
    composition: Composition
    review: ReviewComparison
    portfolio: Portfolio
    imports: list[Batch]
    goals: list[Goal]
    research: list[Research]
    journal: list[Journal]
    experiments: list[Experiment]
    watchlist: list[WatchItem]
    dataset_hash: str
    dataset_version: str
    calendar: str
    sample: bool = True


class FreezeRequest(Contract):
    specification: ExperimentInput


class RunRequest(Contract):
    run_id: str
