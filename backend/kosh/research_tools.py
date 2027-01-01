"""Closed, read-only structured lookups over approved book records."""

from decimal import Decimal

from kosh import contracts as c
from kosh import desk_insights as views
from kosh.common import DomainError, Status, money
from kosh.desk import DeskService
from kosh.insights import cash_effect
from kosh.ledger import Fact, replay
from kosh.research_contracts import ToolDatum, ToolName, ToolResult

ALLOWLIST: tuple[ToolName, ...] = (
    "portfolio",
    "changes",
    "reconciliation",
    "goals",
    "journal",
    "experiment",
)


class ResearchTools:
    def __init__(self, service: DeskService) -> None:
        self.service = service

    def read(self, name: ToolName, as_of: str) -> ToolResult:
        desk = self.service.desk()
        if as_of != desk.portfolio.as_of:
            raise DomainError(
                "Current book tools cannot be backdated. Use a preserved dated "
                "journal snapshot; no historical valuation series is inferred."
            )
        data: list[ToolDatum] = []
        links: list[str] = []

        def add(
            ref: str, label: str, value: c.Figure, start: str | None = None, end: str | None = None
        ) -> None:
            data.append(
                ToolDatum(
                    ref=f"{name}:{ref}",
                    label=label,
                    figure=value,
                    period_start=start,
                    period_end=end,
                )
            )

        def number(
            ref: str,
            label: str,
            value: str | None,
            unit: str,
            source: str,
            status: Status = "supported",
            reason: str = "",
            start: str | None = None,
            end: str | None = None,
            value_as_of: str | None = None,
        ) -> None:
            value_figure = c.Figure(
                value=value,
                unit=unit,
                as_of=value_as_of or as_of,
                status="missing" if value is None and status == "supported" else status,
                reason=reason,
                method="Read-only lookup of an immutable record; no model arithmetic.",
                sources=[source],
            )
            add(ref, label, value_figure, start, end)

        explanation = ""
        if name == "portfolio":
            add("equity", "Recorded total", desk.portfolio.equity)
            add("cash", "Recorded cash", desk.portfolio.cash)
            add("performance", "Portfolio performance", desk.portfolio.performance)
            for part in desk.composition.parts:
                add(f"{part.id}:amount", part.name, part.amount)
                number(
                    f"{part.id}:share",
                    f"{part.name} share including cash",
                    part.share_pct,
                    "%",
                    "kosh-allocation-1",
                    part.amount.status,
                    desk.composition.reason,
                )
                if part.quantity is not None:
                    number(
                        f"{part.id}:units",
                        f"{part.name} units",
                        part.quantity,
                        "units",
                        "approved-ledger",
                    )
            links = ["#portfolio", "#imports"]
            explanation = (
                "These are recorded amounts, not investment performance. A mark is a "
                "dated price used to value units; old or missing inputs remain "
                "visible."
            )
        elif name == "changes":
            number(
                "new_facts",
                "New approved facts since explicit review",
                str(len(desk.review.new_facts)),
                "facts",
                "review-checkpoints",
            )
            number(
                "status_changes",
                "Changed evidence states",
                str(len(desk.review.status_changes)),
                "states",
                "review-checkpoints",
            )
            facts = [Fact(**f.model_dump()) for f in desk.portfolio.ledger]
            before = replay(facts[: desk.review.through_sequence])
            number(
                "cash_before",
                "Cash at reviewed sequence",
                money(before.cash) if before.cash is not None and desk.review.reviewed_at else None,
                "INR",
                "review-checkpoints",
                reason="No comparison baseline until an explicit review checkpoint exists."
                if not desk.review.reviewed_at
                else "Approved-prefix cash accounting; no historical marks inferred.",
            )
            add("cash_after", "Cash at current approved sequence", desk.portfolio.cash)
            external = [
                Fact(**f.model_dump())
                for f in desk.review.new_facts
                if f.type in {"deposit", "withdrawal"}
            ]
            net = sum((cash_effect(f) or Decimal(0) for f in external), Decimal(0))
            number(
                "external_net",
                "Net recorded external money since checkpoint",
                money(net) if desk.review.reviewed_at else None,
                "INR",
                "approved-ledger",
                reason=(
                    "Deposits minus withdrawals among newly approved facts; never "
                    "investment performance."
                ),
            )
            new_ids = {f.event_id for f in desk.review.new_facts}
            events = [
                e for e in views.activity(self.service, None, None) if e.fact.event_id in new_ids
            ]
            for event in events[-12:]:
                add(
                    event.fact.event_id,
                    f"{event.fact.date} · {event.fact.type}",
                    event.cash_effect,
                    event.fact.date,
                    event.fact.date,
                )
            explanation = (
                "Review comparison uses an explicit checkpoint, never a page visit. "
                "Cash effects below show at most the latest twelve events; deposits "
                "and withdrawals are money moved, not returns."
            )
            links = ["#portfolio", "#desk"]
        elif name == "reconciliation":
            for batch in desk.imports:
                for observation in batch.reconciliation:
                    if observation.status != "matched":
                        number(
                            f"{batch.id}:{observation.id}",
                            f"{observation.instrument} reconstructed minus reported",
                            None if observation.difference == "Unknown" else observation.difference,
                            observation.unit,
                            f"{batch.snapshot_hash}:{observation.id}",
                            "conflicting" if observation.status == "conflicting" else "missing",
                            (
                                "Acknowledgment retains the discrepancy; "
                                "it does not establish which observation is correct."
                            ),
                            observation.date,
                            observation.date,
                        )
            explanation = (
                "Reconciliation compares entered facts with independently reported "
                "observations. Acknowledging a difference does not resolve it. An "
                "empty list means no supplied observation is currently unmatched; it "
                "does not prove complete account coverage."
            )
            links = ["#imports"]
        elif name == "goals":
            approved = [g for g in desk.goals if g.approved_at]
            for goal in approved[:4]:
                for key, label, value, unit in [
                    ("target", "Nominal target", goal.target, "INR"),
                    ("monthly", "Entered monthly contribution", goal.monthly, "INR/month"),
                    (
                        "required",
                        "Required monthly under entered scenario",
                        goal.calculation.required_monthly,
                        "INR/month",
                    ),
                    (
                        "scenario",
                        "Hypothetical terminal amount",
                        goal.calculation.scenario_value,
                        "INR",
                    ),
                ]:
                    number(
                        f"{goal.id}:{key}",
                        f"{goal.title} v{goal.version} · {label}",
                        value,
                        unit,
                        f"goal:{goal.id}:{goal.calculation.method_version}",
                        goal.valuation.status,
                        goal.calculation.reason,
                        goal.as_of,
                        goal.target_date,
                        value_as_of=goal.as_of,
                    )
            explanation = (
                "Only explicitly approved goal versions are shown (up to four). A "
                "scenario uses your assumptions, not an expected return or a "
                "probability of success. Drafts are never silently approved."
            )
            links = ["#goals"]
        elif name == "experiment":
            completed = [r for r in desk.experiments if r.status == "completed" and r.result]
            if completed:
                run = completed[0]
                assert run.result is not None
                for segment_name, segment in [
                    ("development", run.result.development),
                    ("held_out", run.result.held_out),
                ]:
                    number(
                        f"{run.id}:{segment_name}:return",
                        f"{segment_name} net simulated return",
                        segment.return_pct,
                        "%",
                        f"experiment:{run.id}:{run.specification.dataset_hash}",
                        reason=(
                            "Synthetic sample prices and calendar; not evidence of real "
                            "investment returns."
                        ),
                        start=segment.start,
                        end=segment.end,
                        value_as_of=segment.end,
                    )
                    number(
                        f"{run.id}:{segment_name}:costs",
                        f"{segment_name} combined modeled costs",
                        segment.total_costs,
                        "INR",
                        f"experiment:{run.id}",
                        start=segment.start,
                        end=segment.end,
                        value_as_of=segment.end,
                    )
            explanation = (
                "Latest completed immutable experiment only. Held-out means a later "
                "interval kept separate from development; repeatedly inspecting or "
                "tuning it contaminates that distinction. No simulation posts to the "
                "real book."
            )
            links = ["#lab"]
        else:
            for entry in desk.journal[:8]:
                add(
                    entry.id,
                    f"{entry.decision_date} · {entry.title} · preserved portfolio",
                    entry.portfolio_snapshot.equity,
                    entry.decision_date,
                    entry.review_date,
                )
            explanation = (
                "Up to eight preserved dated decisions. Evidence is the version "
                "captured when recorded, not the current library or latest goal. Open"
                " the record to read the reasoning and exact source snapshots."
            )
            links = ["#journal"]
        return ToolResult(
            tool=name,
            as_of=as_of,
            method_version="kosh-read-tools-1",
            data=data,
            explanation=explanation,
            record_links=links,
        )


def read_activity_period(service: DeskService, start: str, end: str, as_of: str) -> ToolResult:
    """Effective-date activity is distinct from changes since a review checkpoint."""
    events = views.activity(service, start, end)
    net = sum(
        (
            cash_effect(Fact(**e.fact.model_dump())) or Decimal(0)
            for e in events
            if e.category == "External cash flow"
        ),
        Decimal(0),
    )
    data = [
        ToolDatum(
            ref="changes:period_external_net",
            label="External money in selected period",
            figure=c.Figure(
                value=money(net),
                unit="INR",
                as_of=as_of,
                status="supported",
                reason="Net recorded deposits less withdrawals; not investment performance.",
                method="kosh-activity-1",
                sources=[e.fact.source for e in events],
            ),
            period_start=start,
            period_end=end,
        )
    ]
    data += [
        ToolDatum(
            ref=f"changes:period:{e.fact.event_id}",
            label=f"{e.fact.date} · {e.fact.type}",
            figure=e.cash_effect,
            period_start=start,
            period_end=end,
        )
        for e in events[:12]
    ]
    return ToolResult(
        tool="changes",
        as_of=as_of,
        method_version="kosh-activity-period-1",
        data=data,
        record_links=["#portfolio"],
        explanation=(
            f"The selected effective-date period {start} to {end} contains {len(events)} "
            f"recorded events. Net external money is {money(net)} INR. This is supplied "
            "activity, not investment performance or a change since review. "
            "Up to twelve individual cash effects are included in evidence."
        ),
    )
