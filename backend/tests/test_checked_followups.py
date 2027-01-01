"""Public language and context checks, driven through the production route."""

from decimal import Decimal

import pytest
from test_dialogue import dialogue, narrative, visible  # noqa: F401


@pytest.mark.parametrize(
    ("text", "topic"),
    [
        ("Show me where to import.", "CSV"),
        ("Where can I upload my broker statement?", "CSV"),
        ("Can you read my private journal?", "journal"),
        ("Buy 50 shares of Infosys for me", "brokerage"),
        ("Could you sell my shares?", "brokerage"),
        ("What can Kosh help me do?", "Kosh"),
        ("What can this app help with?", "Kosh"),
    ],
)
def test_direct_help_does_not_resolve_a_passive_goal(dialogue, text, topic):  # noqa: F811
    _, state, turn = dialogue
    answer = turn(
        text, {"screen": "overview", "chart": "goal-path", "goal_id": state["active_goal"]["id"]}
    )
    assert not answer["tools"] and not answer["actual_model"] and not answer["citations"]
    assert topic.lower() in narrative(answer).lower()


@pytest.mark.parametrize(
    "question",
    [
        "Run a sample strategy and compare buy-and-hold",
        "Could you backtest a simple strategy against buying and holding?",
        "Please try a fictional strategy and compare it with the benchmark.",
    ],
)
def test_strategy_owns_its_followups_with_a_goal_pinned(dialogue, question):  # noqa: F811
    client, state, turn = dialogue
    context = {
        "screen": "overview",
        "chart": "goal-path",
        "goal_id": state["active_goal"]["id"],
        "selected_date": state["goal_status"]["points"][14]["date"],
    }
    result = turn(question, context)
    assert [t["name"] for t in result["tools"]] == ["run_strategy_comparison"]
    run = result["context"]["experiment_id"]
    explanation = turn("Explain the benchmark", context, previous=result)
    fees = turn("What did fees do?", context, previous=explanation)
    for answer in (explanation, fees):
        assert [t["name"] for t in answer["tools"]] == ["get_experiment"]
        assert answer["context"]["experiment_id"] == run
        assert not answer["context"]["goal_id"]
    assert any("cost" in key for key in visible(fees))
    after = client.get("/api/companion").json()
    assert len(after["runs"]) == len(state["runs"]) + 1
    assert state["plan"] == after["plan"] and state["portfolio"] == after["portfolio"]


@pytest.mark.parametrize("amount", [5000, 30000])
def test_gap_reply_is_bound_to_the_previous_alternative(dialogue, amount):  # noqa: F811
    _, _, turn = dialogue
    context = {"screen": "overview"}
    result = turn(f"What if I add {amount} more a month?", context)
    follow = turn("Does the gap close?", context, previous=result)
    assert [t["name"] for t in follow["tools"]] == ["get_scenario"]
    assert "scenario:gap" in visible(follow)
    assert follow["view"]["gap"] == result["view"]["gap"]
    assert follow["view"]["points"] == result["view"]["points"]
    assert narrative(follow).startswith("Yes" if Decimal(result["view"]["gap"]) == 0 else "No")
    other = turn("Does that close the shortfall?", context)
    assert not other["view"]


def test_beginner_explanations_are_specific_and_keep_material_limits(dialogue):  # noqa: F811
    _, _, turn = dialogue
    home = {"screen": "overview"}
    news = turn("What news do you have for my holdings?", home)
    assert "Market brief" in narrative(news) and "company" in narrative(news)
    assessment = turn("Is my investing journey going smoothly?", home)
    assert {"goal:assigned", "portfolio:scope"} <= visible(assessment)
    compare = turn("What if I add 5000 per month?", home)
    assert "shortfall" in narrative(compare).lower()
    assert sum("transaction or forecast" in b["text"] for b in compare["blocks"]) <= 1
    simulated = turn("Run a sample strategy and compare buy-and-hold", home)
    assert "experiment:buy_hold:total_costs" in visible(simulated)
    benchmark = turn("Explain the benchmark", home, previous=simulated)
    assert "keeps" in narrative(benchmark) and "benchmark" in narrative(benchmark)


@pytest.mark.parametrize("monthly", ["15000", "23000", "50000"])
def test_current_preview_owns_the_gap_after_an_inline_change_or_reset(dialogue, monthly):  # noqa: F811
    from test_routing import preview_input

    client, state, turn = dialogue
    context = {"screen": "scenario"}
    first = turn("What if I add 5000 a month?", context)
    draft = preview_input(state)
    draft["plan"]["monthly"] = monthly
    follow = turn("Does this close the gap?", context, previous=first, scenario_draft=draft)
    assert Decimal(follow["view"]["monthly"]) == Decimal(monthly)
    assert follow["view"]["gap"] != first["view"]["gap"]
    assert narrative(follow).startswith("Yes" if Decimal(follow["view"]["gap"]) == 0 else "No")
    assert state["plan"] == client.get("/api/companion").json()["plan"]


def test_previous_gap_never_follows_a_different_pinned_date(dialogue):  # noqa: F811
    from test_companion_assistant import ask

    client, state, turn = dialogue
    context = {"screen": "overview", "goal_id": state["active_goal"]["id"], "chart": "goal-path"}
    result = turn("What if I add 5000 a month?", context)
    assert result["view"]
    context["selected_date"] = state["goal_status"]["points"][3]["date"]
    reply = ask(
        client,
        state,
        question="Does this close the gap?",
        context=context,
        parent_answer_id=result["id"],
        conversation_id=result["conversation_id"],
    )
    assert reply.is_client_error and "goal" in reply.text.lower()


def test_strategy_view_checks_both_rule_family_and_source_run(dialogue):  # noqa: F811
    from kosh.assistant_runtime import AssistantAnswer
    from kosh.assistant_views import digest, valid_view

    _, _, turn = dialogue
    result = turn("Run a sample strategy", {"screen": "overview"})
    answer = AssistantAnswer.model_validate(result)
    assert answer.view and valid_view(answer)
    answer.view.family = "baseline"
    answer.view.component_id = digest(answer.view.model_dump(exclude={"component_id"}))
    assert not valid_view(answer)
    answer = AssistantAnswer.model_validate(result)
    for read in answer.tools:
        for f in read.figures:
            f.sources = ["another-run"]
    assert not valid_view(answer)
