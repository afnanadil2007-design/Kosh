"""Follow-up questions through the production Ask endpoint."""

from decimal import Decimal

import pytest
from kosh.assistant_runtime import contribution_increase
from test_companion_assistant import ask, post
from test_dialogue import dialogue, narrative  # noqa: F401
from test_routing import preview_input, result_figures


@pytest.mark.parametrize(
    ("screen", "question", "expected"),
    [
        ("overview", "hi, what is this app about", ("portfolio", "Explore", "Strategy Studio")),
        ("scenario", "Could you tell me what Kosh does?", ("portfolio", "Explore", "Journal")),
        ("overview", "Where do I import my holdings?", ("Sources", "preview")),
        ("overview", "Are you connected to my bank?", ("bank", "import")),
        ("overview", "Hello!", ("portfolio", "goal")),
        ("overview", "What is an expense ratio?", ("annual", "fee")),
        ("lab", "Explain drawdown in plain language", ("peak", "decline")),
        ("overview", "Can you search my journal?", ("private entries", "local reflection")),
        (
            "overview",
            "Hi, what does Kosh do and what can it tell me about my investments?",
            ("portfolio", "risks", "holdings"),
        ),
    ],
)
def test_general_questions_have_a_useful_local_answer(dialogue, screen, question, expected):  # noqa: F811
    _, _, turn = dialogue
    previous = turn("Which AI are you using?", {"screen": screen})
    answer = turn(question, {"screen": screen}, previous=previous, use_model=True)
    assert answer["conversation_id"] == previous["conversation_id"]
    assert answer["mode"] == "deterministic", narrative(answer)
    assert not answer["tools"] and not answer["actual_model"]
    text = narrative(answer).casefold()
    assert all(term.casefold() in text for term in expected), text
    assert "share a fund name" not in text


def test_fictional_holdings_do_not_return_portfolio_values_as_news(dialogue):  # noqa: F811
    _, _, turn = dialogue
    answer = turn("What news do you have for my demo holdings?", {"screen": "overview"})
    assert "no holdings with a verified issuer" in narrative(answer)
    assert [entry["name"] for entry in answer["tools"]] == ["get_portfolio_research"]
    assert not answer["citations"] and not result_figures(answer)


@pytest.mark.parametrize("phrase", ["What if I add 5000?", "What if I contribute 5000 monthly?"])
def test_ambiguous_amount_is_not_treated_as_an_increase(phrase):
    assert contribution_increase(phrase) is None


def test_increase_uses_decimal_engine_and_changes_no_saved_state(dialogue):  # noqa: F811
    client, state, turn = dialogue
    draft = preview_input(state)
    expected_monthly = Decimal(draft["plan"]["monthly"]) + 5000
    answer = turn(
        "What if I increase my monthly contribution by ₹5,000?",
        {"screen": "scenario"},
        scenario_draft=draft,
    )
    draft["plan"]["monthly"] = str(expected_monthly)
    preview = post(client, "/goals/preview", {**draft, "compare_saved": True}).json()
    figures = result_figures(answer)
    assert figures["scenario:endpoint"]["value"] == preview["calculation"]["scenario_value"]
    assert {"scenario:monthly", "scenario:gap"} <= figures.keys()
    assert answer["context"]["scenario_snapshot"] and answer["mode"] == "deterministic"
    persisted = client.get("/api/companion").json()
    assert persisted["active_goal"] == state["active_goal"]
    assert persisted["scenarios"] == state["scenarios"]

    stale = ask(
        client,
        state,
        request_id="k09_stale_contribution",
        question="What if I add ₹5,000 more per month?",
        parent_answer_id=answer["id"],
    )
    assert stale.is_error and "current goal draft" in stale.text


def test_concentration_followup_inherits_the_question_without_new_advice(dialogue):  # noqa: F811
    _, _, turn = dialogue
    context = {"screen": "overview"}
    opening = turn("What is my biggest investment exposure?", context)
    assert "largest part" in narrative(opening)
    assert result_figures(opening)["holding:KOSH-EQUITY:share"]["value"] == "76.60"
    answer = turn("Which of those should I address first and why?", context, previous=opening)
    assert "coverage and dates first" in narrative(answer)
    earlier = turn("What did I ask earlier?", context, previous=answer)
    assert answer["question"] in narrative(earlier)
    assert not earlier["tools"]


def test_rename_and_delete_scopes_the_title_and_history_to_its_book(dialogue):  # noqa: F811
    client, state, turn = dialogue
    selected = turn("What is Kosh about?", {"screen": "overview"})
    other = turn("What is Kosh for?", {"screen": "overview"})
    thread = selected["conversation_id"]
    path = f"/answers/{thread}"
    book = state["setup"]["book_id"]
    assert post(client, path + "/rename", {"book_id": "other", "title": "Blocked"}).is_error
    assert post(client, path + "/rename", {"book_id": book, "title": " \t "}).is_error
    renamed = post(client, path + "/rename", {"book_id": book, "title": " Portfolio  review "})
    assert renamed.json() == {"title": "Portfolio review"}
    assert client.get("/api/companion/conversation-titles").json() == {thread: "Portfolio review"}
    assert post(client, path + "/delete", {"book_id": book}).json() == {"deleted": True}
    assert client.get("/api/companion/conversation-titles").json() == {}
    assert [row["id"] for row in client.get("/api/companion/answers").json()] == [other["id"]]
