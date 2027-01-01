from datetime import date

import pytest
from kosh.common import DomainError
from kosh.contracts import GoalInput, JournalInput, ResearchInput
from kosh.desk import DeskService
from kosh.goals import calculate_goal
from test_imports import approve_sample


def test_zero_growth_contribution_fixture() -> None:
    result = calculate_goal(
        target="500000",
        target_date="2028-10-25",
        monthly="7500",
        annual_return="0",
        inflation="0",
        as_of="2026-10-25",
        current="284805",
    )
    assert result["months"] == "24"
    assert result["gap"] == "215195.00"
    assert result["required_monthly"] == "8966.46"
    assert result["scenario_value"] == "464805.00"
    assert result["progress_pct"] == "56.96"
    missing = calculate_goal(
        target="500000",
        target_date="2028-10-25",
        monthly="0",
        annual_return="0",
        inflation="0",
        as_of="2026-10-25",
        current=None,
    )
    assert missing["scenario_value"] is None


def test_approved_goal_versions_and_decision_evidence_do_not_change(service: DeskService) -> None:
    approve_sample(service)
    goal = service.create_goal(
        GoalInput(title="Reserve", target="500000", target_date="2028-10-25", monthly="7500")
    )
    assert goal.approved_at is None
    note = service.create_research(
        ResearchInput(
            title="Dated marks",
            claim="Gold sample mark is older than the equity mark.",
            source_title="Kosh sample report",
            url="/api/sample-report",
            published="2026-10-23",
            accessed=date.today().isoformat(),
            location="Observation 1",
            passage="KOSH-GOLD is marked as of 14 October 2026.",
        )
    )
    request = JournalInput(
        title="Review evidence",
        decision_date=date.today().isoformat(),
        review_date="2027-01-01",
        body="Review the older mark before changing the plan.",
        goal_id=goal.id,
        research_id=note.id,
    )
    with pytest.raises(DomainError, match="approved"):
        service.create_decision(request)
    approved = service.approve_goal(goal.id)
    decision = service.create_decision(request)
    revised = service.create_goal(
        GoalInput(
            title="Reserve revised",
            target="600000",
            target_date="2028-10-25",
            monthly="9000",
            root_id=goal.root_id,
        )
    )
    assert revised.version == 2 and revised.approved_at is None
    assert decision.goal_snapshot == approved
    assert decision.research_snapshot == note
    assert service.desk().journal[0] == decision
    assert decision.portfolio_snapshot.equity.value == "284805.00"
    with pytest.raises(DomainError, match="backdated"):
        service.create_decision(request.model_copy(update={"decision_date": "2026-10-24"}))


def test_invalid_citation_dates_and_schemes_are_refused(service: DeskService) -> None:
    values = dict(
        title="Dated evidence",
        claim="This claim has an inspectable source.",
        source_title="Source",
        url="javascript:alert(1)",
        published="2026-10-23",
        accessed="2026-10-25",
        location="Page 1",
        passage="A retained source passage.",
    )
    with pytest.raises(DomainError, match="HTTPS"):
        service.create_research(ResearchInput(**values))
    values.update(url="https://example.org/source", published="2027-01-01")
    with pytest.raises(DomainError, match="Publication"):
        service.create_research(ResearchInput(**values))
