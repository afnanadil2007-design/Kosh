"""Production companion contracts; money remains Decimal text across HTTP."""

from typing import Annotated, Any, Literal

from pydantic import Field, field_validator

from kosh.contracts import Contract


class Profile(Contract):
    purpose: Literal[
        "wealth", "education", "home", "retirement", "understand", "trading", "other", "unsure"
    ] = "unsure"
    custom_purpose: str = Field(default="", max_length=80)

    @field_validator("custom_purpose", mode="before")
    @classmethod
    def normalize_purpose(cls, value: Any) -> Any:
        return " ".join(value.split()) if isinstance(value, str) else value

    depth: Literal["beginner", "familiar", "detailed"] = "beginner"
    pattern: Literal["confirmed", "edited", "unsure", "dismissed"] = "unsure"
    contribution: Literal["regular", "irregular", "none", "unsure"] = "unsure"
    liquidity: Literal["separate", "available", "unsure"] = "unsure"
    note: str = Field(default="", max_length=500)
    interests: Literal["diversification", "liquidity", "costs"] = "diversification"


class Plan(Contract):
    title: str = Field(default="My investment goal", min_length=2, max_length=100)
    target: str = "2500000"
    target_date: str = "2034-10-27"
    monthly: str = "15000"
    annual_return: str = "0"
    assignments: dict[str, str] = Field(default_factory=dict, max_length=200)
    cash: str = "0"
    root_id: str | None = None


class Setup(Contract):
    book_id: str
    revision: int = 0
    step: int = Field(default=0, ge=0, le=5)
    mode: Literal["unselected", "empty", "sample", "import", "existing"] = "unselected"
    complete: bool = False
    profile: Profile = Field(default_factory=Profile)
    draft: Plan = Field(default_factory=lambda: Plan(target="", target_date="", monthly="0"))
    goal_id: str | None = None


class CompanionSetupUpdate(Contract):
    expected_revision: int
    step: int = Field(ge=0, le=5)
    profile: Profile
    draft: Plan


class SkipSource(Contract):
    expected_revision: int = Field(ge=0)


SamplePersona = Literal["regular", "irregular", "combined"]


class SampleRequest(Contract):
    persona: SamplePersona
    expected_revision: int
    example_plan: bool = False
    open_overview: bool = False

    def receipt(self) -> dict[str, Any]:
        return self.model_dump(exclude=None if self.open_overview else {"open_overview"})


class SourceImport(Contract):
    text: str = Field(max_length=500000)
    provider: str = Field(default="canonical-csv", min_length=1, max_length=60)
    source_id: str = Field(min_length=1, max_length=100)
    account_id: str = Field(min_length=1, max_length=100)
    captured_at: str


class ApproveSource(Contract):
    confirm_complete_closes: bool = Field(default=False, strict=True)
    acknowledge_partial: bool = False


class GoalApproval(Contract):
    expected_revision: int
    plan: Plan
    profile: Profile
    acknowledge_stale: bool = False
    request_id: str = Field(min_length=8, max_length=80)


class ScenarioRequest(Contract):
    kind: Literal["goal", "allocation"] = "goal"
    plan: Plan
    weights: dict[str, str] = Field(default_factory=dict, max_length=200)
    name: str = Field(default="Exploration", max_length=100)
    base_revision: int | None = None
    compare_saved: bool = False


class ScenarioReference(Contract):
    id: str


class CashflowInput(Contract):
    date: str
    amount: str


class GoalDraftSave(Contract):
    expected_draft_revision: int = Field(ge=0)
    base_goal_id: str | None = None
    plan: Plan


class StrategyApproval(Contract):
    name: str = Field(min_length=1, max_length=80)
    definition: dict[str, Any]
    previous_id: str | None = None
    request_id: str = Field(min_length=8, max_length=80)


class RunInput(Contract):
    validation_start: str | None = None
    as_of: str | None = None
    strategy_id: str | None = None
    strategy: dict[str, Any] | None = None
    goal_id: str | None = None
    dataset_id: str = "sample"
    start: str = "2025-04-01"
    end: str = "2026-03-31"
    initial_cash: str = "100000"
    initial_positions: dict[str, str] = Field(default_factory=dict, max_length=20)
    target_weights: dict[str, str] = Field(default_factory=dict, max_length=20)
    fast: int = Field(default=5, ge=2, le=99)
    slow: int = Field(default=20, ge=3, le=100)
    commission_bps: str = "10"
    slippage_bps: str = "5"
    rebalance: Literal["monthly", "quarterly"] = "monthly"
    cashflows: list[CashflowInput] = Field(default_factory=list, max_length=1000)
    quantity_steps: dict[str, str] = Field(default_factory=dict, max_length=20)
    request_id: str = Field(min_length=8, max_length=80)


class DailyProviderPreview(Contract):
    raw: str = Field(max_length=2000000)
    instrument_key: str = Field(max_length=100)
    sessions: list[str] = Field(max_length=10000)
    captured_at: str
    action_affected: bool = False


class DatasetImport(Contract):
    provider_raw: str | None = Field(default=None, max_length=2000000)
    manifest: dict[str, Any]
    csv: str = Field(max_length=2000000)


class ProfileApproval(Contract):
    expected_revision: int
    profile: Profile


class JournalText(Contract):
    title: str = Field(default="", max_length=100)
    text: str = Field(min_length=2, max_length=4000)
    tags: list[Annotated[str, Field(min_length=1, max_length=30)]] = Field(
        default_factory=list, max_length=8
    )

    @field_validator("text")
    @classmethod
    def meaningful_text(cls, value: str) -> str:
        if len(value.strip()) < 2:
            raise ValueError("Write at least two characters.")
        return value


class JournalNote(JournalText):
    goal_id: str | None = None
    experiment_id: str | None = None
    include_snapshot: bool = False
    request_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


class JournalEdit(JournalText):
    expected_revision: int = Field(ge=0)


class JournalDelete(Contract):
    expected_revision: int = Field(ge=0)


class JournalVersion(Contract):
    id: str = Field(min_length=1, max_length=100)
    revision: int = Field(ge=0)


class JournalReflectionRequest(Contract):
    expected_revision: int = Field(ge=0)
    related: JournalVersion | None = None


class JournalExcerpt(JournalVersion):
    created_at: str
    quote: str


class JournalReflection(Contract):
    mode: Literal["local_prompt"] = "local_prompt"
    sources: list[JournalExcerpt]
    question: str


SetupUpdate = CompanionSetupUpdate
