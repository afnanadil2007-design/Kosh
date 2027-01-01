"""Product boundary regressions. Authored examples, never a real-model evaluation."""

import asyncio
import importlib.util
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from kosh import contracts as c
from kosh.answer_policy import refusal, validate_explanation
from kosh.common import DomainError, today
from kosh.companion import render_numbers
from kosh.desk import DeskService
from kosh.desk_insights import preview
from kosh.instruments import supported_identity
from kosh.library import Library
from kosh.main import create_app
from kosh.research_contracts import (
    AskInput,
    ConversationContext,
    ModelExplanation,
    NumericReference,
)
from kosh.research_service import ResearchService
from kosh.research_tools import ResearchTools
from kosh.storage import MIGRATIONS, SQLiteStore
from test_imports import approve_sample

HEADERS = {"X-Kosh-Local": "1"}
DATE = today().isoformat()


def post(client: TestClient, path: str, body: dict) -> dict:
    response = client.post(path, json=body, headers=HEADERS)
    assert response.status_code == 200, response.text
    return response.json()


def advance(client: TestClient, step: int, **changes: object) -> dict:
    w = client.get("/api/workspace").json()
    return post(
        client,
        "/api/workspace",
        {
            "expected_revision": w["revision"],
            "step": step,
            "mode": w["mode"],
            "purpose": "A home deposit",
            "target": "1000000",
            "monthly": "8000",
            "months": 60,
            **changes,
        },
    )


def proposal(client: TestClient) -> tuple[dict, dict]:
    advance(client, 1)
    advance(client, 2, mode="demo")
    post(client, "/api/demo", {})
    for step in [3, 4, 5]:
        state = advance(client, step)
    value = post(
        client, "/api/goals/preview", {"target": "1000000", "monthly": "8000", "months": 60}
    )
    goal = {
        "title": "A home deposit",
        "target": "1000000",
        "monthly": "8000",
        "target_date": value["target_date"],
        "expected_sequence": value["basis_sequence"],
        "expected_dataset_hash": value["dataset_hash"],
    }
    return state, goal


def test_fresh_resume_back_atomic_approval_and_restart(tmp_path: Path) -> None:
    directory = tmp_path / "book"
    with TestClient(create_app(directory)) as client:
        assert client.get("/api/workspace").json()["step"] == 0
        state, goal = proposal(client)
        assert client.get("/api/desk").json()["goals"] == []
        advance(client, 4, monthly="9000")
        state = advance(client, 5, monthly="9000")
        assert not state["complete"]
        goal["monthly"] = "9000"
        result = post(
            client,
            "/api/workspace/set-goal",
            {"expected_revision": state["revision"], "goal": goal},
        )
        assert result["complete"]
        assert (
            post(
                client,
                "/api/workspace/set-goal",
                {"expected_revision": state["revision"], "goal": goal},
            )
            == result
        )
        goals = client.get("/api/desk").json()["goals"]
        assert len(goals) == 1 and goals[0]["approved_at"] and goals[0]["monthly"] == "9000"
    with TestClient(create_app(directory)) as client:
        assert client.get("/api/workspace").json()["goal_id"] == result["goal_id"]
        assert client.get("/api/desk").json()["goals"] == goals


def test_setup_cannot_skip_and_stale_preview_cannot_complete(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path)) as client:
        assert (
            client.post(
                "/api/workspace",
                headers=HEADERS,
                json={"expected_revision": 0, "step": 5, "mode": "demo"},
            ).status_code
            == 422
        )
        state, goal = proposal(client)
        goal["expected_sequence"] = -1
        assert (
            client.post(
                "/api/workspace/set-goal",
                headers=HEADERS,
                json={"expected_revision": state["revision"], "goal": goal},
            ).status_code
            == 422
        )
        assert client.get("/api/desk").json()["goals"] == []
        assert not client.get("/api/workspace").json()["complete"]


def test_completion_failure_rolls_back_goal_and_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import kosh.workspace as workspace

    with TestClient(create_app(tmp_path), raise_server_exceptions=False) as client:
        state, goal = proposal(client)

        def fail(*args: object) -> None:
            raise RuntimeError("simulated write failure")

        monkeypatch.setattr(workspace, "write_workspace", fail)
        reply = client.post(
            "/api/workspace/set-goal",
            headers=HEADERS,
            json={"expected_revision": state["revision"], "goal": goal},
        )
        assert reply.status_code == 500
        assert client.get("/api/desk").json()["goals"] == []
        assert not client.get("/api/workspace").json()["complete"]


def test_phase2_book_additive_migration_and_explicit_attachment(tmp_path: Path) -> None:
    # Build the prior schema, then fill its domain facts through the existing service.
    path = tmp_path / "legacy"
    path.mkdir()
    with sqlite3.connect(path / "kosh.sqlite3") as db:
        db.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY)")
        for version, sql in enumerate(MIGRATIONS[:3], 1):
            db.executescript(sql)
            db.execute("INSERT INTO schema_migrations VALUES(?)", (version,))
    service = DeskService(SQLiteStore(path))
    approve_sample(service)
    g = service.create_goal(
        c.GoalInput(
            title="Original purpose", target="500000", monthly="1000", target_date="2028-10-25"
        )
    )
    service.approve_goal(g.id)
    before = service.desk().model_dump()
    with TestClient(create_app(path)) as client:
        w = client.get("/api/workspace").json()
        assert w["has_existing_book"] and not w["attached"] and not w["complete"]
        response = client.post(
            "/api/workspace",
            headers=HEADERS,
            json={"expected_revision": 0, "step": 1, "mode": "demo"},
        )
        assert response.status_code == 422
        advance(client, 1, mode="existing", attach_existing=True)
        for step in [2, 3, 4, 5]:
            w = advance(client, step)
        result = post(
            client,
            "/api/workspace/set-goal",
            {"expected_revision": w["revision"], "existing_goal_id": g.id},
        )
        assert result["goal_id"] == g.id
        assert client.get("/api/desk").json() == before


@pytest.mark.parametrize(
    "identity,expected",
    [
        ("ISIN:INE002A01018", True),
        ("ISIN:INE009A01021", True),
        ("ISIN:INE002A01019", False),
        ("RELIANCE", False),
        ("ISIN:US0378331005", False),
        ("KOSH-EQUITY", True),
    ],
)
def test_instrument_identity_not_a_sample_alias(identity: str, expected: bool) -> None:
    assert supported_identity(identity) is expected


def test_real_normalized_import_missing_prices_and_demo_isolation(service: DeskService) -> None:
    statement = (
        (service.fixtures / "statement-v1.csv")
        .read_text()
        .replace("KOSH-EQUITY", "ISIN:INE002A01018")
        .replace("KOSH-BOND", "ISIN:INE009A01021")
        .replace("KOSH-GOLD", "ISIN:INE002A01018")
    )
    # Synthetic purchase rows for the same ISIN are additive, never renamed to sample prices.
    snapshot = (
        "version,date,kind,instrument,value,currency\n"
        "kosh-snapshot-v1,2026-10-23,cash,,123285,INR\n"
    )
    batch = service.stage(
        c.ImportRequest(
            name="Normalized fixture with explicit identities",
            statement=statement,
            snapshot=snapshot,
        )
    )
    service.approve(
        batch.id,
        c.ApprovalRequest(rows=[r.row for r in batch.rows if r.can_approve], acknowledge=True),
    )
    book = service.desk()
    assert book.portfolio.equity.value is None and not book.composition.complete
    assert all(h.mark.value is None for h in book.portfolio.holdings)
    assert {h.instrument: h.name for h in book.portfolio.holdings} == {
        "ISIN:INE002A01018": "ISIN:INE002A01018 · name not verified",
        "ISIN:INE009A01021": "Infosys · ordinary shares",
    }
    with pytest.raises(DomainError, match="separate books"):
        approve_sample(service)


@pytest.mark.parametrize(
    "question",
    [
        "Explain my allocation in simple language.",
        "How does this relate to the goal I set?",
        "What changes if I contribute more each month?",
        "What changed since I last reviewed?",
        "Explain that gold holding.",
        "What can this experiment tell me, and what can’t it?",
        "What information is missing before you can answer?",
        "I do not want to buy shares now; just explain my holdings.",
    ],
)
def test_natural_tasks_have_grounded_guided_answers(service: DeskService, question: str) -> None:
    approve_sample(service)
    research = ResearchService(service, Library(service.store))
    answer = asyncio.run(
        research.ask(
            AskInput(
                request_id="task-regression",
                question=question,
                as_of=DATE,
                conversation_id="conversation",
            )
        )
    )
    assert answer.mode == "deterministic"
    assert answer.tools and len(answer.tools) <= 4
    assert answer.summary and not answer.model
    if "gold" in question:
        assert "15600.00 INR" in answer.summary and "stale" in answer.summary


def test_followup_context_removed_context_and_compound_reads(service: DeskService) -> None:
    approve_sample(service)
    research = ResearchService(service, Library(service.store))
    first = asyncio.run(
        research.ask(
            AskInput(
                request_id="first-turn",
                question="Explain that gold holding",
                as_of=DATE,
                conversation_id="thread",
            )
        )
    )
    follow = asyncio.run(
        research.ask(
            AskInput(
                request_id="second-turn",
                question="How does this relate to my goal?",
                as_of=DATE,
                conversation_id="thread",
                parent_answer_id=first.id,
            )
        )
    )
    assert follow.context and follow.context.instrument == "KOSH-GOLD"
    assert {t.tool for t in follow.tools} == {"portfolio", "goals"}
    removed = asyncio.run(
        research.ask(
            AskInput(
                request_id="third-turn",
                question="Explain my allocation",
                as_of=DATE,
                conversation_id="thread",
                parent_answer_id=follow.id,
                context=ConversationContext(),
            )
        )
    )
    assert removed.context and removed.context.instrument is None
    with pytest.raises(DomainError, match="does not belong"):
        asyncio.run(
            research.ask(
                AskInput(
                    request_id="wrong-thread",
                    question="Explain that",
                    as_of=DATE,
                    conversation_id="other",
                    parent_answer_id=first.id,
                )
            )
        )
    assert refusal("Buy shares now") is not None


def test_numeric_prose_tokens_are_checked_and_rendered(service: DeskService) -> None:
    approve_sample(service)
    result = ResearchTools(service).read("portfolio", DATE)
    d = next(d for d in result.data if d.ref == "portfolio:cash")
    value = ModelExplanation(
        summary="Recorded cash is {{portfolio:cash}}.",
        claims=[],
        numerical_references=[
            NumericReference(
                ref=d.ref,
                value=d.figure.value or "",
                unit=d.figure.unit,
                as_of=d.figure.as_of,
                period_start=None,
                period_end=None,
            )
        ],
        uncertainty="Dated evidence only.",
    )
    validate_explanation(value, [result], [])
    r = ResearchService(service, Library(service.store)).base(
        AskInput(request_id="numeric-prose", question="Explain cash", as_of=DATE)
    )
    r.explanation = value
    assert "123285.00 INR" in render_numbers(value.summary, r)
    bad = value.model_copy(update={"summary": "Recorded cash is {{invented}}."})
    with pytest.raises(DomainError):
        validate_explanation(bad, [result], [])


def test_scenario_time_axis_and_preview_do_not_mutate(service: DeskService) -> None:
    approve_sample(service)
    before = service.desk().model_dump()
    result = preview(service, c.GoalPreviewInput(target="1000000", monthly="8000", months=60))
    assert result.points[0].month == 0 and result.points[-1].month == 60
    assert result.points[-1].scenario == result.calculation.scenario_value
    assert result.points[-1].baseline == "764805.00"
    assert service.desk().model_dump() == before


def test_evaluation_gate_rejects_failed_metrics() -> None:
    path = Path(__file__).resolve().parents[2] / "scripts/evaluate.py"
    spec = importlib.util.spec_from_file_location("evaluation_gate", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = {
        "summaries": {"development": {"policy": {"passed": 0, "denominator": 1}, "rankers": {}}},
        "cases": [],
    }
    assert not module.acceptance(report)["passed"]
    report["summaries"]["development"]["policy"]["passed"] = 1
    assert module.acceptance(report)["passed"]


def test_memory_clear_does_not_erase_goal_history(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path)) as client:
        state, goal = proposal(client)
        w = post(
            client,
            "/api/workspace/set-goal",
            {"expected_revision": state["revision"], "goal": goal},
        )
        goals = client.get("/api/desk").json()["goals"]
        cleared = post(
            client,
            "/api/workspace/memory",
            {"expected_revision": w["revision"], "constraints": "", "enabled": False},
        )
        assert not cleared["memory_enabled"] and cleared["constraints"] == ""
        assert client.get("/api/desk").json()["goals"] == goals


def test_selected_activity_period_is_not_review_comparison(service: DeskService) -> None:
    approve_sample(service)
    research = ResearchService(service, Library(service.store))
    answer = asyncio.run(
        research.ask(
            AskInput(
                request_id="selected-period",
                question="Explain recorded activity in this period.",
                as_of=DATE,
                conversation_id="period-conversation",
                context=ConversationContext(period_start="2026-10-01", period_end="2026-10-15"),
            )
        )
    )
    result = next(t for t in answer.tools if t.tool == "changes")
    assert result.method_version == "kosh-activity-period-1"
    assert result.data[0].figure.value == "25000.00"
    assert all(d.period_start == "2026-10-01" and d.period_end == "2026-10-15" for d in result.data)
    assert "not investment performance or a change since review" in answer.summary
