"""Journey recovery regressions against the production assistant HTTP endpoint."""

import json
import socket
from dataclasses import replace
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from kosh.assistant_runtime import AssistantRuntime, ProviderStep, ToolCall
from kosh.main import create_app
from kosh.model_gateway import GroqFreePlanner
from kosh.provider_config import GROQ_MODEL, GROQ_POLICY
from test_assistant_runtime import FakeProvider, default_tool, draft_step, run
from test_assistant_runtime import request as runtime_request
from test_companion_assistant import approve, ask, post, sampled
from test_dialogue import dialogue, narrative, visible  # noqa: F401
from test_routing import preview_input, result_figures


@pytest.mark.parametrize(
    ("question", "context"),
    [
        ("is my investing journey going smoothly", {"screen": "overview"}),
        ("How am I doing with my investments?", {}),
        ("Am I on track?", {"screen": "overview"}),
        ("Is this plan working?", {}),
        ("Hi, how's my plan going?", {"screen": "overview"}),
    ],
)
def test_journey_distinguishes_confirmed_projection_from_historical_returns(
    dialogue,  # noqa: F811
    question,
    context,
):
    client, state, turn = dialogue
    earlier = turn("Which AI are you using?", context)
    result = turn(question, context, previous=earlier)
    assert result["mode"] == "deterministic" and result["actual_model"] is None
    assert [entry["name"] for entry in result["tools"]] == [
        "inspect_coverage",
        "get_holdings",
        "get_goal",
    ]
    text = narrative(result).casefold()
    assert "return" in text and "history" in text and "project" in text
    assert "factsheet" not in text
    facts = result_figures(result)
    assert Decimal(facts["portfolio:scope"]["value"]) == Decimal("235000")
    assert facts["portfolio:scope"]["as_of"] == "2026-10-27"
    assert Decimal(facts["portfolio:cash"]["value"]) == Decimal("25000")
    assert facts["goal:gap"]["value"] == state["goal_status"]["gap"]
    assert set(facts) >= {"goal:target", "goal:monthly", "goal:assumed_return"}
    assert visible(result) >= {"portfolio:scope", "goal:gap"}
    growth = next(b["text"] for b in result["blocks"] if "goal:assumed_return" in b["numeric_refs"])
    assert growth.count("%") == 1 and facts["goal:assumed_return"]["as_of"] in growth
    after = client.get("/api/companion").json()
    assert all(after[key] == state[key] for key in ("active_goal", "plan", "scenarios"))


def test_journey_followups_keep_the_verified_referent_across_surfaces(dialogue):  # noqa: F811
    _, state, turn = dialogue
    journey = turn("How am I doing with my investments?", {"screen": "overview"})
    gap = turn("What about that gap?", None, previous=journey)
    priority = turn("Which of those issues should I address first and why?", None, previous=journey)
    detached = turn("What about that gap?", {}, previous=journey)
    assert detached["conversation_id"] == journey["conversation_id"]
    assert not detached["tools"]
    assert result_figures(gap)["goal:gap"]["value"] == state["goal_status"]["gap"]
    assert "why" not in narrative(gap).lower()
    assert "contribution" in narrative(gap).lower()
    assert "first" in narrative(priority).lower()
    assert "record" in narrative(priority).lower()
    assert "why" in priority["question"]
    assert gap["conversation_id"] == journey["conversation_id"] == priority["conversation_id"]


def test_journey_without_goal_gives_useful_partial_answer(dialogue, tmp_path):  # noqa: F811
    client = TestClient(create_app(tmp_path / "empty"))
    state = client.get("/api/companion").json()
    response = ask(client, state, question="Am I on track?")
    assert response.is_success, response.text
    result = response.json()
    assert not any(key.startswith("goal:") for key in result_figures(result))
    assert "goal" in narrative(result).lower()
    assert "record" in narrative(result).lower()
    assert "factsheet" not in narrative(result).lower()


@pytest.mark.parametrize(
    "failure",
    [
        None,
        401,
        403,
        429,
        503,
        "timeout",
        "invalid_response",
        "invalid_root",
        "invalid_output",
        "invalid_message",
        "invalid_number",
        "unproven_gain",
        "vague_gain",
        "historical_uncertainty",
        "proposal",
        "contradiction",
        "wrong_model",
    ],
)
def test_prepared_journey_uses_single_synthesis_and_keeps_facts_when_it_fails(
    tmp_path, monkeypatch, failure
):
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        if failure == "timeout":
            raise httpx.ReadTimeout("fixture timeout", request=request)
        if isinstance(failure, int):
            return httpx.Response(failure, headers={"Retry-After": "10"})
        if failure == "invalid_response":
            return httpx.Response(200, json={"status": "completed"})
        if failure == "invalid_root":
            return httpx.Response(200, json=[])
        if failure in {"invalid_output", "invalid_message"}:
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "usage": {"input_tokens": 500, "output_tokens": 100},
                    "output": [None]
                    if failure == "invalid_output"
                    else [{"type": "message", "content": [None]}],
                },
            )
        draft = {
            "blocks": [
                {
                    "category": "computed_result",
                    "text": {
                        "invalid_number": "Your return was 25%.",
                        "contradiction": "There is no projected shortfall.",
                        "unproven_gain": "Your investments have made money.",
                        "vague_gain": "Your portfolio gained value.",
                        "historical_uncertainty": (
                            "These records cannot establish whether your investments "
                            "have made money."
                        ),
                    }.get(
                        failure,
                        "The projection could guide a review of the contribution assumption.",
                    ),
                    "numeric_refs": [],
                    "citation_ids": [],
                }
            ],
            "goal_proposal": {
                "title": "Unrequested change",
                "target": "10000",
                "monthly": "1000",
                "target_date": "2034-10-27",
            }
            if failure == "proposal"
            else None,
        }
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "model": "different-model" if failure == "wrong_model" else GROQ_MODEL,
                "usage": {"input_tokens": 500, "output_tokens": 100},
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": json.dumps(draft)}],
                    }
                ],
            },
        )

    init = GroqFreePlanner.__init__

    def init_with_fixture(self, settings, allowance):
        init(self, settings, allowance, httpx.MockTransport(respond))

    def no_socket(*args, **kwargs):
        raise AssertionError("Synthetic provider tests must never connect to any hosted service")

    monkeypatch.setattr(GroqFreePlanner, "__init__", init_with_fixture)
    monkeypatch.setattr(socket.socket, "connect", no_socket)
    for key, value in GROQ_POLICY.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("GROQ_API_KEY", "fixture-not-a-credential")
    client = TestClient(create_app(tmp_path / "demo"))
    state = approve(client, sampled(client))
    response = ask(
        client,
        state,
        use_model=True,
        consent=True,
        question="How is my financial journey going?",
    )
    assert response.is_success, response.text
    answer = response.json()
    assert len(requests) == 1
    body = requests[0]
    assert body["model"] == GROQ_MODEL and not body["tools"] and "text" in body
    assert "tool_choice" not in body
    context = json.loads(next(m["content"] for m in body["input"] if m["role"] == "user"))
    assert [read["name"] for read in context["reads"]] == [
        "inspect_coverage",
        "get_holdings",
        "get_goal",
    ]
    assert all("details" not in read for read in context["reads"])
    assert "2026-10-27" in str(context["reads"])
    assert "235000" in str(context["reads"])
    assert result_figures(answer)["goal:gap"]["value"] == state["goal_status"]["gap"]
    assert "factsheet" not in narrative(answer).lower()
    assert "25%" not in narrative(answer)
    assert "no projected shortfall" not in narrative(answer)
    assert answer["goal_proposal"] is None
    if failure in {None, "historical_uncertainty"}:
        assert answer["mode"] == "model" and answer["actual_model"] == GROQ_MODEL
    else:
        assert "Your investments have made money." not in narrative(answer)
        assert "Your portfolio gained value." not in narrative(answer)
        assert answer["mode"] == "unavailable" and answer["warnings"]
        assert answer["actual_model"] is None
    after = client.get("/api/companion").json()
    assert after["active_goal"] == state["active_goal"]


def test_model_duplicate_read_reuses_checked_result_with_its_original_scope():
    calls = []
    tool = default_tool()

    def read(args, ctx):
        calls.append((ctx.book_id, ctx.as_of, ctx.selection.instrument))
        return tool.handler(args, ctx)

    duplicate = ToolCall(call_id="prefetched-duplicate", name=tool.name, arguments={})
    fixture = FakeProvider(
        [
            ProviderStep([duplicate], None, 100, 50, Decimal(0), []),
            draft_step(),
        ]
    )
    answer = run(
        AssistantRuntime("disposable", [replace(tool, handler=read)], provider=fixture),
        runtime_request(use_model=True, consent=True),
    )
    assert len(calls) == 1
    assert len(answer.tools) == 1
    assert answer.mode == "model"
    continuation = fixture.messages[1][0][-1]
    assert continuation["call_id"] == duplicate.call_id
    assert json.loads(continuation["output"])["figures"][0]["value"] == "325000.00"


def test_portfolio_followups_refer_to_checked_allocation_and_clarify_ambiguous_numbers(
    dialogue,  # noqa: F811
):
    _, _, turn = dialogue
    allocation = turn("How are my investments split up?", {"screen": "overview"})
    gold = turn("What about gold?", None, previous=allocation)
    assert visible(gold) == {"holding:KOSH-GOLD", "holding:KOSH-GOLD:share"}
    cash = turn("Does that automatically include cash?", None, previous=allocation)
    assert visible(cash) == {"portfolio:cash"}
    ambiguous = turn("Explain that number", None, previous=allocation)
    assert ambiguous["mode"] == "clarification" and not ambiguous["tools"]


def test_groq_native_current_envelope_sees_exact_facts_and_can_explain_freely():
    from copy import deepcopy

    from kosh.assistant_runtime import VERSION, ModelEvidenceError
    from test_groq_gateway import CAPTURE

    messages = deepcopy(CAPTURE["body"]["messages"])
    message = next(item for item in messages if item["role"] == "user")
    envelope = json.loads(message["content"])
    envelope["runtime_version"] = VERSION
    envelope["previous_question"] = "What was recorded?"
    envelope["previous_answer"] = [{"numeric_refs": ["portfolio:scope", "previous-book"]}]
    message["content"] = json.dumps(envelope)
    plan = GroqFreePlanner.explanation(messages)
    facts = {fact["ref"]: fact for fact in plan.context["facts"]}
    assert Decimal(facts["portfolio:scope"]["value"]) == Decimal("235000")
    assert facts["portfolio:scope"]["as_of"] == "2026-11-02"
    assert plan.context["previous_answer_fact_ids"] == ["portfolio:scope"]
    assert "enum" not in plan.schema()["properties"]["explanation"]
    with pytest.raises(ModelEvidenceError, match="numerical prose"):
        plan.draft(json.dumps({"explanation": "You made 8%.", "quotes": []}))


def test_selected_date_compares_the_changed_contribution_at_the_same_point(
    dialogue,  # noqa: F811
):
    client, state, turn = dialogue
    draft = preview_input(state)
    preview = post(client, "/goals/preview", {**draft, "compare_saved": True})
    preview.raise_for_status()
    path = preview.json()
    point = path["points"][-2]
    same_date = next(row for row in path["saved_path"] if row["date"] == point["date"])
    response = turn(
        "Why is it behind at this date?",
        {"screen": "scenario", "chart": "goal-path", "selected_date": point["date"]},
        scenario_draft=draft,
    )
    facts = result_figures(response)
    assert Decimal(facts["scenario:point_delta"]["value"]) == (
        Decimal(point["scenario"]) - Decimal(same_date["scenario"])
    )
    assert "less new money each month" in narrative(response)
    assert client.get("/api/companion").json()["active_goal"] == state["active_goal"]


def test_largest_exposure_explains_if_cash_is_included(dialogue):  # noqa: F811
    _, _, turn = dialogue
    response = turn("What is my largest investment exposure including cash?", {})
    assert result_figures(response)["holding:KOSH-EQUITY:share"]["value"] == "76.60"
    assert "total including recorded cash" in narrative(response)


def test_news_for_a_demo_fund_does_not_borrow_another_holding_s_headlines(tmp_path):
    from kosh.companion_service import CompanionService
    from kosh.desk import DeskService
    from kosh.storage import SQLiteStore
    from test_news_answers import stored_market_news

    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client, persona="combined"))
    article = stored_market_news(CompanionService(DeskService(SQLiteStore(tmp_path))))
    research = client.get("/api/companion/research").json()
    assert article.id in {item["id"] for item in research["articles"]}
    question = ask(
        client,
        state,
        question="What's the news for this demo holding?",
        context={"screen": "overview", "instrument": "KOSH-EQUITY", "chart": "allocation"},
    )
    question.raise_for_status()
    result = question.json()
    assert [read["name"] for read in result["tools"]] == ["get_portfolio_research"]
    assert "This holding has no verified issuer" in narrative(result)
    assert not result["citations"] and not result_figures(result)
    assert article.title not in json.dumps(result)


def test_private_recall_and_read_only_changes_offer_safe_next_actions(
    dialogue,  # noqa: F811
):
    client, state, turn = dialogue
    marker = "isolated synthetic journal marker"
    post(client, "/journal", {"title": "Synthetic entry", "text": marker}).raise_for_status()
    recall = turn("Can you tell me what I've said about risk recently?", {"screen": "overview"})
    assert "local reflection action" in narrative(recall)
    assert "confirmed preferences" in narrative(recall)
    assert marker not in json.dumps(recall) and not recall["tools"]
    change = turn("Change my observed holdings to match the suggested weights.", {})
    assert "Explore" in narrative(change) and "preview" in narrative(change)
    assert change["mode"] == "unavailable" and not change["tools"] and not change["goal_proposal"]
    assert state["portfolio"] == client.get("/api/companion").json()["portfolio"]


def test_risk_and_return_explains_tradeoff_without_lookup(
    dialogue,  # noqa: F811
):
    _, _, turn = dialogue
    result = turn("How are risk and return related?", {})
    answer = narrative(result)
    assert "higher returns" in answer and "larger possible losses" in answer
    assert "does not guarantee" in answer and "potential gain" in answer
    assert result["mode"] == "deterministic" and not result["tools"]
