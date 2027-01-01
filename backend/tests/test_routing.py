"""Development regressions for Ask Kosh's production workspace contract."""

from datetime import date
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from kosh.main import create_app
from test_companion_assistant import approve, ask, post, sampled


@pytest.mark.parametrize(
    "question",
    [
        "What can you do for me?",
        "How can you help here?",
        "What can I do on this page?",
        "What can you help me with on this page?",
    ],
)
def test_explore_capability_questions_stay_in_explore(tmp_path, question):
    client = TestClient(create_app(tmp_path / "fictional-book"))
    state = approve(client, sampled(client))

    response = ask(
        client,
        state,
        question=question,
        context={"screen": "scenario"},
        use_model=True,
    )

    response.raise_for_status()
    answer = response.json()
    assert answer["context"]["screen"] == "scenario"
    assert answer["mode"] == "deterministic" and answer["model"] is None
    assert not answer["tools"]
    assert all(not block["numeric_refs"] for block in answer["blocks"])
    assert "saved plan" in answer["blocks"][0]["text"]


def preview_input(state):
    saved = state["plan"]
    return {
        "kind": "goal",
        "base_revision": state["setup"]["revision"],
        "plan": {**saved, "monthly": str(Decimal(saved["monthly"]) / 2)},
    }


def result_figures(answer):
    return {figure["ref"]: figure for read in answer["tools"] for figure in read["figures"]}


def test_unsaved_explore_uses_current_preview_without_creating_proposals(tmp_path):
    client = TestClient(create_app(tmp_path / "fictional-book"))
    state = approve(client, sampled(client))
    paper = client.get("/api/companion/paper").json()
    draft = preview_input(state)
    preview = post(client, "/goals/preview", {**draft, "compare_saved": True})
    preview.raise_for_status()
    expected = preview.json()
    assert Decimal(expected["saved_delta"]) < 0

    response = ask(
        client,
        state,
        question="Explain this result",
        context={"screen": "scenario"},
        scenario_draft=draft,
        use_model=True,
        consent=True,
    )
    response.raise_for_status()
    answer = response.json()
    fingerprint = answer["context"]["scenario_snapshot"]
    assert fingerprint
    assert answer["context"]["scenario_id"] is None
    assert answer["context"]["goal_version"] == state["active_goal"]["id"]
    assert answer["mode"] == "deterministic" and answer["model"] is None
    assert answer["actual_model"] is None
    assert [read["name"] for read in answer["tools"]] == ["get_scenario"]
    assert (
        result_figures(answer)["scenario:endpoint"]["value"]
        == (expected["calculation"]["scenario_value"])
    )
    assert result_figures(answer)["scenario:gap"]["value"] == expected["gap"]
    assert any("hypothetical" in block["text"].lower() for block in answer["blocks"])
    assert all(warning in answer["blocks"][0]["text"] for warning in expected["warnings"])

    for i, question in enumerate(["Compare this with my saved plan", "Why is it lower?"]):
        reply = ask(
            client,
            state,
            request_id=f"k01_scenario_followup_{i}",
            question=question,
            context={"screen": "scenario"},
            scenario_draft=draft,
            parent_answer_id=answer["id"],
            conversation_id=answer["conversation_id"],
        )
        reply.raise_for_status()
        answer = reply.json()
        assert answer["context"]["scenario_snapshot"] == fingerprint
        assert result_figures(answer)["scenario:endpoint_delta"]["value"] == expected["saved_delta"]
        assert (
            result_figures(answer)["scenario:saved_endpoint"]["value"]
            == (expected["saved_path"][-1]["scenario"])
        )
        assert any("scenario:endpoint_delta" in block["numeric_refs"] for block in answer["blocks"])

    changed_date = date.fromisoformat(draft["plan"]["target_date"])
    edited = {
        **draft,
        "plan": {
            **draft["plan"],
            "target_date": changed_date.replace(year=changed_date.year + 1).isoformat(),
            "monthly": str(Decimal(draft["plan"]["monthly"]) / 2),
            "annual_return": "4",
        },
    }
    edited_preview = post(client, "/goals/preview", {**edited, "compare_saved": True})
    edited_preview.raise_for_status()
    edited_expected = edited_preview.json()["calculation"]["scenario_value"]
    assert edited_expected != expected["calculation"]["scenario_value"]
    reused = ask(
        client,
        state,
        request_id=response.json()["id"],
        question="Explain this result",
        context={"screen": "scenario"},
        scenario_draft=edited,
    )
    assert reused.status_code == 422, reused.text

    changed = ask(
        client,
        state,
        request_id="k01_edited_scenario",
        question="Explain this result",
        context={"screen": "scenario"},
        scenario_draft=edited,
        parent_answer_id=answer["id"],
    )
    changed.raise_for_status()
    assert changed.json()["context"]["scenario_snapshot"] != fingerprint
    assert result_figures(changed.json())["scenario:endpoint"]["value"] == edited_expected
    historical = client.get("/api/companion/answers").json()
    assert any(row["context"]["scenario_snapshot"] == fingerprint for row in historical)
    after = client.get("/api/companion").json()
    for key in ("setup", "plan", "portfolio", "goals", "scenarios", "runs", "journal", "profiles"):
        assert after[key] == state[key]
    assert client.get("/api/companion/paper").json() == paper


def test_unsaved_allocation_only_explains_observed_and_proposed_weights(tmp_path):
    client = TestClient(create_app(tmp_path / "fictional-book"))
    state = sampled(client)
    draft = {
        "kind": "allocation",
        "base_revision": state["setup"]["revision"],
        "plan": state["plan"],
        "weights": {"KOSH-EQUITY": "60", "KOSH-GOLD": "20", "Cash": "20"},
    }
    expected = post(client, "/goals/preview", draft)
    expected.raise_for_status()
    response = ask(
        client,
        state,
        question="Explain this result",
        context={"screen": "scenario"},
        scenario_draft=draft,
    )
    response.raise_for_status()
    answer = response.json()
    figures = result_figures(answer)
    assert answer["context"]["scenario_snapshot"]
    assert figures and all(ref.startswith("scenario:allocation:") for ref in figures)
    for i, row in enumerate(expected.json()["allocation"]):
        assert figures[f"scenario:allocation:{i}:proposed"]["value"] == row["proposed"]
    assert client.get("/api/companion").json()["scenarios"] == state["scenarios"]


def test_explore_draft_rejects_wrong_scope_stale_revision_and_invented_values(tmp_path):
    client = TestClient(create_app(tmp_path / "fictional-book"))
    state = approve(client, sampled(client))
    scope = {"context": {"screen": "scenario"}}
    draft = preview_input(state)
    changed_target = str(Decimal(draft["plan"]["target"]) + 1)
    invalid = [
        {**scope, "scenario_draft": {**draft, "base_revision": draft["base_revision"] - 1}},
        {**scope, "scenario_draft": {"kind": "goal", "plan": draft["plan"]}},
        {
            **scope,
            "scenario_draft": {**draft, "plan": {**draft["plan"], "scenario_value": "999999999"}},
        },
        {**scope, "scenario_draft": {**draft, "plan": {**draft["plan"], "annual_return": "900"}}},
        {**scope, "scenario_draft": {**draft, "plan": {**draft["plan"], "target": changed_target}}},
        {**scope, "scenario_draft": {**draft, "plan": {**draft["plan"], "cash": "1"}}},
        {
            **scope,
            "scenario_draft": {**draft, "plan": {**draft["plan"], "target_date": "2034-02-30"}},
        },
        {"context": {"screen": "lab"}, "scenario_draft": draft},
        {**scope, "scenario_draft": draft, "book_id": "another-private-book"},
    ]
    for i, overrides in enumerate(invalid):
        response = ask(
            client,
            state,
            request_id=f"k01_invalid_draft_{i}",
            question="Explain this result",
            **overrides,
        )
        assert response.status_code == 422, response.text
    assert client.get("/api/companion/answers").json() == []
    assert client.get("/api/companion").json()["scenarios"] == state["scenarios"]


def test_client_cannot_resolve_draft_by_claiming_a_snapshot_fingerprint(tmp_path):
    client = TestClient(create_app(tmp_path / "fictional-book"))
    state = approve(client, sampled(client))
    response = ask(
        client,
        state,
        question="Explain this result",
        context={"screen": "scenario"},
        scenario_draft=preview_input(state),
    )
    response.raise_for_status()
    answer = response.json()
    forged = ask(
        client,
        state,
        request_id="k01_fingerprint_forgery",
        question="Explain this result",
        context={
            "screen": "scenario",
            "scenario_snapshot": answer["context"]["scenario_snapshot"],
        },
    )
    if forged.is_success:
        assert forged.json()["context"]["scenario_snapshot"] is None
        assert not any(ref.startswith("scenario:") for ref in result_figures(forged.json()))
    else:
        assert forged.status_code == 422


def test_incomplete_explore_does_not_answer_from_historical_draft(tmp_path):
    client = TestClient(create_app(tmp_path / "fictional-book"))
    state = approve(client, sampled(client))
    before = ask(
        client,
        state,
        question="Explain this result",
        context={"screen": "scenario"},
        scenario_draft=preview_input(state),
    )
    before.raise_for_status()
    for request_id, current in [
        ("k01_pending_draft", {"context": {"screen": "scenario"}, "scenario_pending": True}),
        ("k01_history_no_draft", {}),
    ]:
        response = ask(
            client,
            state,
            request_id=request_id,
            question="Explain this result",
            parent_answer_id=before.json()["id"],
            use_model=True,
            **current,
        )
        response.raise_for_status()
        answer = response.json()
        assert answer["context"]["scenario_snapshot"] is None
        assert answer["model"] is None and not result_figures(answer)
        assert all(read["name"] == "get_scenario" for read in answer["tools"])
        assert all(not block["numeric_refs"] for block in answer["blocks"])
        assert any("current result" in block["text"] for block in answer["blocks"])


def test_explicit_scope_overrides_draft_and_route_changes_clear_fingerprint(tmp_path):
    client = TestClient(create_app(tmp_path / "fictional-book"))
    state = approve(client, sampled(client))
    selection = {"context": {"screen": "scenario"}, "scenario_draft": preview_input(state)}
    result = ask(client, state, question="Explain this result", **selection)
    result.raise_for_status()
    parent = result.json()["id"]
    moved = ask(
        client,
        state,
        request_id="k01_moved_workspace",
        question="Why is it lower?",
        context={"screen": "lab"},
        parent_answer_id=parent,
    )
    moved.raise_for_status()
    assert moved.json()["context"]["screen"] == "lab"
    assert moved.json()["context"]["scenario_snapshot"] is None
    assert not any(ref.startswith("scenario:") for ref in result_figures(moved.json()))

    explicit = ask(
        client,
        state,
        request_id="k01_portfolio_from_explore",
        question="How is my portfolio performing?",
        parent_answer_id=parent,
        **selection,
    )
    explicit.raise_for_status()
    answer = explicit.json()
    assert answer["context"]["scenario_snapshot"] is None
    assert [read["name"] for read in answer["tools"]] == ["get_holdings"]
    assert (
        result_figures(answer)["portfolio:scope"]["value"] == state["portfolio"]["equity"]["value"]
    )
    assert any("return is unavailable" in block["text"].lower() for block in answer["blocks"])
    for i, question in enumerate(("Go into more detail", "Why is it lower?")):
        ambiguous = ask(
            client,
            state,
            request_id=f"k01_ambiguous_followup_{i}",
            question=question,
            parent_answer_id=answer["id"],
            **selection,
        )
        assert ambiguous.status_code == 422, ambiguous.text
        assert "compare the current result" in ambiguous.json()["error"].lower()

    earnings = ask(
        client,
        state,
        request_id="k01_snapshot_has_no_earned_return",
        question="How much have I earned?",
        context={"screen": "overview"},
    )
    earnings.raise_for_status()
    earning_answer = earnings.json()
    assert earning_answer["context"]["scenario_snapshot"] is None
    assert [read["name"] for read in earning_answer["tools"]] == ["get_holdings"]
    assert any(
        "return is unavailable" in block["text"].lower() for block in earning_answer["blocks"]
    )


def test_draft_and_journal_stay_local_when_cloud_is_configured(tmp_path, monkeypatch, mock_groq):
    for name, value in {
        "KOSH_OLLAMA_ENABLED": "0",
        "KOSH_FREE_MODEL_ENABLED": "1",
        "KOSH_FREE_MODEL_PLAN": "free-no-billing",
        "KOSH_FREE_MODEL_CONSENT": "synthetic-only",
        "GROQ_API_KEY": "synthetic-http-double",
    }.items():
        monkeypatch.setenv(name, value)
    requests = []

    def provider_fixture(request):
        requests.append(request.content)
        return httpx.Response(429)

    mock_groq(lambda request: provider_fixture(request))
    client = TestClient(create_app(tmp_path / "fictional-book"))
    state = approve(client, sampled(client))
    private_note = "K01 journal sentinel extraordinary bluebird"
    note = post(client, "/journal", {"title": "Private synthetic note", "text": private_note})
    note.raise_for_status()
    draft = preview_input(state)
    draft["plan"]["monthly"] = "7432.93"
    captured = ask(
        client,
        state,
        question="Explain this result",
        context={"screen": "scenario"},
        scenario_draft=draft,
        use_model=True,
        consent=True,
    )
    captured.raise_for_status()
    answer = captured.json()
    assert answer["mode"] == "deterministic" and answer["actual_model"] is None
    assert requests == []
    assert private_note not in captured.text
    assert "plan" not in answer["tools"][0]["details"]

    unrelated = ask(
        client,
        state,
        request_id="k01_unrelated_cloud_fixture",
        question="Should I invest in silver now?",
        context={"screen": "overview"},
        parent_answer_id=answer["id"],
        use_model=True,
        consent=True,
    )
    unrelated.raise_for_status()
    assert unrelated.json()["mode"] == "unavailable"
    assert unrelated.json()["actual_model"] is None
    assert len(requests) == 1
    sent = requests[0].decode()
    assert private_note not in sent
    assert "7432.93" not in sent and "7,432.93" not in sent
    assert answer["context"]["scenario_snapshot"] not in sent


def test_explore_chart_point_uses_captured_decimal_result(tmp_path):
    client = TestClient(create_app(tmp_path / "fictional-book"))
    state = approve(client, sampled(client))
    draft = preview_input(state)
    expected = post(client, "/goals/preview", {**draft, "compare_saved": True})
    expected.raise_for_status()
    path = expected.json()
    point = path["points"][len(path["points"]) // 2]
    same_date = next(row for row in path["saved_path"] if row["date"] == point["date"])
    scope = {"screen": "scenario", "chart": "goal-path", "selected_date": point["date"]}

    response = ask(
        client, state, question="Explain this result", context=scope, scenario_draft=draft
    )
    response.raise_for_status()
    answer = response.json()
    assert answer["context"]["selected_date"] == point["date"]
    assert answer["mode"] == "deterministic"
    figures = result_figures(answer)
    assert figures["scenario:selected_point"]["value"] == point["scenario"]
    assert figures["scenario:saved_point"]["value"] == same_date["scenario"]
    assert any("scenario:selected_point" in block["numeric_refs"] for block in answer["blocks"])
    assert not any("scenario:endpoint" in block["numeric_refs"] for block in answer["blocks"])

    comparison = ask(
        client,
        state,
        request_id="pinned_exploration_comparison",
        question="Compare this with my saved plan",
        context=scope,
        scenario_draft=draft,
    )
    comparison.raise_for_status()
    compared = comparison.json()
    assert Decimal(result_figures(compared)["scenario:point_delta"]["value"]) == (
        Decimal(point["scenario"]) - Decimal(same_date["scenario"])
    )
    assert not any("scenario:endpoint" in block["numeric_refs"] for block in compared["blocks"])
    reuse = ask(
        client,
        state,
        request_id=answer["id"],
        question="Explain this result",
        context={**scope, "selected_date": path["points"][-1]["date"]},
        scenario_draft=draft,
    )
    assert reuse.status_code == 422
    wrong_workspace = ask(
        client,
        state,
        request_id=answer["id"],
        question="Explain this result",
        context={**scope, "screen": "overview"},
        scenario_draft=draft,
    )
    assert wrong_workspace.status_code == 422

    for name, extra in [
        ("unplotted", {"selected_date": "2300-01-01"}),
        ("wrong_chart", {"chart": "allocation"}),
        ("foreign_scope", {"instrument": "KOSH-GOLD"}),
    ]:
        response = ask(
            client,
            state,
            request_id=f"invalid_explore_point_{name}",
            question="Explain this result",
            context={**scope, **extra},
            scenario_draft=draft,
        )
        assert response.status_code == 422
    after = client.get("/api/companion").json()
    for key in ("setup", "plan", "portfolio", "goals", "scenarios", "journal"):
        assert after[key] == state[key]


def test_overview_goal_preview_for_ask_is_ephemeral_and_scoped(tmp_path):
    client = TestClient(create_app(tmp_path / "fictional-book"))
    state = approve(client, sampled(client))
    draft = preview_input(state)
    expected = post(client, "/goals/preview", {**draft, "compare_saved": True})
    expected.raise_for_status()
    response = ask(
        client,
        state,
        question="Explain this path",
        context={"screen": "overview", "chart": "goal-path"},
        scenario_draft=draft,
        use_model=True,
    )
    response.raise_for_status()
    answer = response.json()
    assert answer["mode"] == "deterministic"
    assert answer["context"]["screen"] == "overview"
    assert not answer["context"]["scenario_id"]
    assert (
        result_figures(answer)["scenario:endpoint"]["value"]
        == expected.json()["calculation"]["scenario_value"]
    )
    pending = ask(
        client,
        state,
        request_id="pending_overview_goal_preview",
        question="Explain this path",
        context={"screen": "overview", "chart": "goal-path"},
        scenario_pending=True,
    )
    pending.raise_for_status()
    assert not result_figures(pending.json())
    assert pending.json()["tools"][0]["category"] == "unknown"
    override = ask(
        client,
        state,
        request_id="override_overview_goal_preview",
        question="Explain this path",
        context={"screen": "overview", "chart": "allocation"},
        scenario_draft=draft,
    )
    assert override.status_code == 422
    after = client.get("/api/companion").json()
    assert after["plan"] == state["plan"]
    assert after["scenarios"] == state["scenarios"]
