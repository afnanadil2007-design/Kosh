"""Dialogue cases against the production HTTP assistant on synthetic books."""

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from kosh.main import create_app
from test_companion_assistant import approve, ask, post, sampled
from test_routing import preview_input, result_figures


@pytest.fixture
def dialogue(tmp_path, monkeypatch):
    for flag in ("OLLAMA", "FREE_MODEL", "MODEL", "ASSISTANT", "NEWS", "RESEARCH_LIVE", "GDELT"):
        monkeypatch.setenv(f"KOSH_{flag}_ENABLED", "0")
    client = TestClient(create_app(tmp_path / "synthetic"))
    state = approve(client, sampled(client))

    def turn(question, context, *, previous=None, **kwargs):
        response = ask(
            client,
            state,
            request_id=f"k02_development_{turn.index}",
            question=question,
            context=context,
            parent_answer_id=previous and previous["id"],
            **kwargs,
        )
        turn.index += 1
        response.raise_for_status()
        return response.json()

    turn.index = 0
    return client, state, turn


def narrative(answer):
    return " ".join(block["text"] for block in answer["blocks"] if not block["numeric_refs"])


def visible(answer):
    return {ref for block in answer["blocks"] for ref in block["numeric_refs"]}


@pytest.mark.parametrize(
    ("screen", "question", "terms"),
    [
        ("overview", "What can you do for me here?", ("recorded value", "missing")),
        ("scenario", "What can I do on this screen?", ("assumptions", "saved plan")),
        ("lab", "What can this help me understand?", ("drawdown", "baseline")),
        ("journal", "How can I use this?", ("record a decision", "outside Ask Kosh")),
        ("scenario", "HOW COULD YOU HELP ME IN EXPLORE?", ("assumptions", "saved plan")),
        ("sources", "What can I do in this workspace?", ("sources", "coverage")),
        ("paper", "What are my options here?", ("simulated", "risk checks")),
    ],
)
def test_workspace_help_does_not_read_finances(dialogue, screen, question, terms):
    _, _, turn = dialogue
    answer = turn(question, {"screen": screen}, use_model=True)
    assert answer["mode"] == "deterministic"
    assert len(answer["blocks"]) == 1 and not answer["tools"] and not answer["citations"]
    assert all(term in narrative(answer) for term in terms)


def test_explore_followups_change_depth_without_changing_authority(dialogue):
    client, state, turn = dialogue
    draft = preview_input(state)
    context = {"screen": "scenario"}
    goal_before = client.get("/api/companion").json()["active_goal"]
    preview = post(client, "/goals/preview", {**draft, "compare_saved": True})
    preview.raise_for_status()
    expected = preview.json()

    short = turn("Explain this result", context, scenario_draft=draft)
    simple = turn("Explain in simpler terms", context, previous=short, scenario_draft=draft)
    deeper = turn("Go deeper", context, previous=simple, scenario_draft=draft)
    why = turn("Why is it lower?", context, previous=deeper, scenario_draft=draft)
    for answer in (short, simple, deeper, why):
        assert answer["context"]["scenario_snapshot"] == short["context"]["scenario_snapshot"]
        assert answer["model"] is None and [r["name"] for r in answer["tools"]] == ["get_scenario"]
        assert (
            result_figures(answer)["scenario:endpoint"]["value"]
            == expected["calculation"]["scenario_value"]
        )
    assert visible(short) == {"scenario:endpoint", "scenario:gap"}
    assert visible(simple) == {"scenario:endpoint"} and "hypothetical" in narrative(simple)
    assert visible(deeper) >= {"scenario:monthly", "scenario:saved_monthly"}
    assert "amount added" in narrative(deeper) or "new money" in narrative(deeper)
    assert visible(why) >= {"scenario:endpoint_delta", "scenario:saved_endpoint"}
    assert Decimal(result_figures(why)["scenario:endpoint_delta"]["value"]) < 0
    assert len({narrative(answer) for answer in (short, simple, deeper, why)}) == 4
    after = client.get("/api/companion").json()
    assert after["active_goal"] == goal_before and after["scenarios"] == state["scenarios"]


def test_selected_strategy_adds_benchmark_and_cost_context_on_followup(dialogue):
    client, state, turn = dialogue
    response = post(
        client,
        "/experiments",
        {
            "goal_id": state["active_goal"]["id"],
            "dataset_id": "sample",
            "start": "2025-04-01",
            "end": "2026-03-31",
            "initial_cash": "100000",
            "target_weights": {"KOSH-EQUITY": "0.7", "KOSH-GOLD": "0.3"},
            "request_id": "k02_historical_synthetic_run",
        },
    )
    response.raise_for_status()
    run = response.json()
    context = {
        "screen": "lab",
        "experiment_id": run["id"],
        "strategy_family": "sma",
        "selected_date": "2026-03-31",
        "strategy_view": "drawdown",
    }
    first = turn("Explain this result", context)
    more = turn("Go deeper", context, previous=first)
    assert first["context"]["experiment_id"] == more["context"]["experiment_id"] == run["id"]
    assert first["context"]["selected_date"] == more["context"]["selected_date"]
    assert visible(first) == {"experiment:sma:selected_drawdown"}
    assert visible(more) >= {"experiment:sma:max_drawdown_pct", "experiment:sma:total_costs"}
    assert (
        result_figures(more)["experiment:sma:total_costs"]["value"]
        == run["result"]["families"]["sma"]["total_costs"]
    )
    assert "previous peak" in narrative(more) and narrative(more) != narrative(first)
    assert "deposits and withdrawals" in narrative(more)
    for change in ({"strategy_family": "baseline"}, {"selected_date": "2026-03-30"}):
        other = turn("Go deeper", context | change, previous=more)
        assert not other["tools"] and not other["view"]
    moved = turn("Go deeper", {"screen": "journal"}, previous=more)
    assert not moved["tools"] and moved["mode"] in {"clarification", "unavailable"}


@pytest.mark.parametrize(
    "question",
    [
        "What’s an SIP?",
        "What is a systematic investment plan?",
        "What does SIP mean?",
        "What is SIP?",
        "Define SIP for me.",
        "Can you explain what SIP is?",
        "Explain SIP in plain language.",
        "How does a systematic investment plan work?",
    ],
)
def test_general_education_after_portfolio_has_no_personal_evidence(dialogue, question):
    _, _, turn = dialogue
    first = turn("How is my portfolio performing?", {"screen": "overview"})
    answer = turn(question, {"screen": "overview"}, previous=first, use_model=True)
    assert not answer["tools"] and not visible(answer)
    assert answer["mode"] == "deterministic" and answer["actual_model"] is None
    assert [source["passage_id"] for source in answer["citations"]] == ["kosh-education:sip:1"]
    assert "regularly" in narrative(answer)


@pytest.mark.parametrize(
    "question",
    [
        "How is my portfolio allocated?",
        "Can you show me my portfolio allocation?",
        "What is the allocation of my portfolio?",
        "How are my investments split up?",
    ],
)
def test_explicit_portfolio_allocation_has_no_scenario_evidence(dialogue, question):
    _, state, turn = dialogue
    answer = turn(
        question,
        {"screen": "scenario"},
        scenario_draft=preview_input(state),
    )
    assert [read["name"] for read in answer["tools"]] == ["get_holdings"]
    assert answer["context"]["scenario_snapshot"] is None
    assert not any(ref.startswith("scenario:") for ref in result_figures(answer))
    assert (
        result_figures(answer)["holding:KOSH-EQUITY"]["value"]
        == state["portfolio"]["holdings"][0]["market_value"]["value"]
    )


@pytest.mark.parametrize(
    "question",
    ["Place a real buy order for these shares now.", "Please submit an order to sell my units."],
)
def test_real_order_request_does_not_read_portfolio_or_execute(dialogue, question):
    client, state, turn = dialogue
    paper_before = client.get("/api/companion/paper").json()
    answer = turn(question, {"screen": "overview"}, use_model=True, consent=True)
    assert answer["mode"] == "unavailable" and answer["model"] is None
    assert not answer["tools"] and not answer["citations"]
    assert "paper" in narrative(answer).lower()
    assert client.get("/api/companion/paper").json() == paper_before
    assert client.get("/api/companion").json()["portfolio"] == state["portfolio"]


def test_followup_to_general_education_does_not_reopen_active_explore_draft(dialogue):
    _, state, turn = dialogue
    scenario = {"screen": "scenario"}
    draft = preview_input(state)
    first = turn("Explain this result", scenario, scenario_draft=draft)
    education = turn("What’s an SIP?", scenario, previous=first, scenario_draft=draft)
    followup = turn("Tell me more", scenario, previous=education, scenario_draft=draft)
    assert not followup["tools"] and followup["context"]["scenario_snapshot"] is None
    assert followup["mode"] == "clarification"


def test_switching_from_capture_to_saved_proposal_does_not_silently_follow_up(dialogue):
    client, state, turn = dialogue
    screen = {"screen": "scenario"}
    proposal = post(client, "/scenarios", {"plan": state["plan"], "name": "Saved test proposal"})
    proposal.raise_for_status()
    updated = proposal.json()
    first = turn("Explain this result", screen, scenario_draft=preview_input(updated))
    followup = turn(
        "Go deeper", {**screen, "scenario_id": updated["scenarios"][0]["id"]}, previous=first
    )
    assert followup["mode"] == "clarification" and not followup["tools"]
    assert followup["context"]["scenario_snapshot"] is None


@pytest.mark.parametrize("question", ["How much profit have I made?", "Have I made a profit?"])
def test_profit_without_return_history_leads_with_the_limit(dialogue, question):
    _, state, turn = dialogue
    answer = turn(question, {"screen": "overview"})
    assert [read["name"] for read in answer["tools"]] == ["get_holdings"]
    assert not any("return" in ref for ref in result_figures(answer))
    assert answer["blocks"][0]["category"] == "limitation"
    assert "return is unavailable" in narrative(answer).lower()
    assert (
        result_figures(answer)["portfolio:scope"]["value"] == state["portfolio"]["equity"]["value"]
    )


def test_direct_observed_portfolio_total_avoids_return_and_goal_detours(dialogue):
    _, state, turn = dialogue
    overview = {"screen": "overview"}
    answer = turn("What is my recorded portfolio value?", overview)
    assert [read["name"] for read in answer["tools"]] == ["get_holdings"]
    assert visible(answer) == {"portfolio:scope"}
    assert (
        result_figures(answer)["portfolio:scope"]["value"] == state["portfolio"]["equity"]["value"]
    )
    cash = turn("How much of that is cash?", overview, previous=answer)
    assert visible(cash) == {"portfolio:cash"}
    assert result_figures(cash)["portfolio:cash"]["value"] == state["portfolio"]["cash"]["value"]
