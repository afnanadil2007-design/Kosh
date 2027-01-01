"""Assistant context, research provenance and cloud privacy regressions."""

import pytest
from fastapi.testclient import TestClient
from kosh.companion_service import CompanionService
from kosh.main import create_app
from test_companion_assistant import approve, ask, post, sampled


@pytest.mark.parametrize(
    "question", ["what can you do for me", "What can I do here?", "what are my options?"]
)
def test_fresh_explore_guide_uses_available_controls(tmp_path, question):
    client = TestClient(create_app(tmp_path))
    book = sampled(client)
    response = ask(client, book, question=question, context={"screen": "scenario"}, use_model=True)
    response.raise_for_status()
    answer = response.json()
    assert answer["mode"] == "deterministic" and answer["label"] == "Local Kosh guide"
    assert "Open Mix in Explore" in answer["blocks"][0]["text"]
    assert "monthly contribution" not in answer["blocks"][0]["text"]
    assert not answer["tools"] and not answer["citations"] and answer["model"] is None

    date = ask(
        client,
        book,
        request_id="explore_no_goal_date",
        question="how do I change the date?",
        context={"screen": "scenario"},
    ).json()
    assert "Approve a goal in Overview" in date["blocks"][0]["text"]
    assert "pick another date" not in date["blocks"][0]["text"]

    book = approve(client, book)
    scoped = ask(
        client,
        book,
        request_id="explore_approved_guide",
        question=question,
        context={"screen": "scenario"},
    ).json()
    assert "monthly amount" in scoped["blocks"][0]["text"]
    assert "Use Goal path" in scoped["blocks"][0]["text"]

    moved = ask(
        client,
        book,
        request_id="guide_on_new_screen",
        question=question,
        context={"screen": "lab"},
        parent_answer_id=scoped["id"],
    ).json()
    assert moved["context"]["screen"] == "lab"
    assert "Strategy Studio" in moved["blocks"][0]["text"]
    assert not moved["tools"]

    domain = ask(
        client,
        book,
        request_id="guide_with_domain",
        question="What are my options for gold ETFs?",
        context={"screen": "scenario"},
    ).json()
    assert domain["label"] != "Local Kosh guide"


def test_explore_capabilities_and_comparison_work_locally(tmp_path):
    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    answer = ask(
        client,
        state,
        question="what can i do here?",
        context={"screen": "scenario"},
        use_model=True,
    ).json()
    assert answer["mode"] == "deterministic"
    assert "monthly amount" in answer["blocks"][0]["text"]
    assert "saved plan" in answer["blocks"][0]["text"]
    assert not answer["tools"] and not answer["citations"] and answer["model"] is None

    follow = ask(
        client,
        state,
        request_id="explore_comparison",
        question="How do I compare with my saved plan?",
        parent_answer_id=answer["id"],
    ).json()
    assert follow["mode"] == "deterministic"
    assert follow["context"]["screen"] == "scenario"
    assert "What if with Saved plan" in follow["blocks"][0]["text"]
    date_follow = ask(
        client,
        state,
        request_id="explore_date_followup",
        question="which of those changes the date?",
        parent_answer_id=answer["id"],
    ).json()
    assert date_follow["mode"] == "deterministic"
    assert "pick another date" in date_follow["blocks"][0]["text"]
    assert client.get("/api/companion").json()["active_goal"] == state["active_goal"]


def test_portfolio_performance_answers_with_dated_value_and_return_requirements(tmp_path):
    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    answer = ask(
        client,
        state,
        question="hows my portfolio performing?",
        context={"screen": "overview"},
    ).json()
    assert answer["mode"] == "deterministic"
    assert [read["name"] for read in answer["tools"]] == ["get_holdings"]
    assert answer["blocks"][0]["numeric_refs"] == ["portfolio:scope"]
    assert "return is unavailable" in answer["blocks"][1]["text"]
    value = answer["tools"][0]["figures"][0]
    assert value["value"] == state["portfolio"]["equity"]["value"]
    assert value["as_of"] == min(row["as_of"] for row in state["allocation"])
    assert value["status"] == state["portfolio"]["equity"]["status"]
    assert value["as_of"] in answer["blocks"][0]["text"]
    assert not answer["citations"]

    follow = ask(
        client,
        state,
        request_id="portfolio_return_followup",
        question="Why?",
        parent_answer_id=answer["id"],
    ).json()
    assert follow["conversation_id"] == answer["conversation_id"]
    assert "deposits and withdrawals" in follow["blocks"][0]["text"]
    assert not follow["tools"][0]["figures"]

    cash = ask(
        client,
        state,
        request_id="portfolio_cash_followup",
        question="how much of that is cash?",
        context={"screen": "overview"},
        parent_answer_id=answer["id"],
    ).json()
    assert cash["mode"] == "deterministic"
    assert cash["blocks"][0]["numeric_refs"] == ["portfolio:cash"]
    assert cash["tools"][0]["figures"][0]["value"] == state["portfolio"]["cash"]["value"]

    cash = ask(
        client,
        state,
        request_id="natural_portfolio_cash_followup",
        question="how much cash is that?",
        context={"screen": "overview"},
        parent_answer_id=answer["id"],
        use_model=True,
    ).json()
    assert cash["mode"] == "deterministic" and cash["model"] is None
    assert cash["blocks"][0]["numeric_refs"] == ["portfolio:cash"]
    assert cash["tools"][0]["figures"][0]["value"] == state["portfolio"]["cash"]["value"]
    assert cash["tools"][0]["figures"][0]["as_of"] == state["portfolio"]["cash"]["as_of"]

    ambiguous = ask(
        client,
        state,
        request_id="cash_after_return_requirements",
        question="how much cash is that?",
        parent_answer_id=follow["id"],
    ).json()
    assert ambiguous["mode"] == "unavailable" and not ambiguous["tools"]

    cleared = ask(
        client,
        state,
        request_id="portfolio_cash_clear_context",
        question="how much of that is cash?",
        context={},
        parent_answer_id=answer["id"],
    ).json()
    assert cleared["mode"] == "unavailable"
    assert not cleared["tools"]

    moved = ask(
        client,
        state,
        request_id="cash_after_route_change",
        question="how much cash is that?",
        context={"screen": "scenario", "goal_id": state["active_goal"]["id"]},
        parent_answer_id=answer["id"],
        use_model=True,
    ).json()
    assert moved["mode"] == "unavailable"
    assert not moved["tools"] and moved["model"] is None
    assert "portfolio cash" in moved["blocks"][0]["text"]

    historical = ask(
        client,
        state,
        request_id="portfolio_old_performance",
        question="hows my portfolio performing?",
        as_of="2026-10-01",
        context={"screen": "overview"},
    ).json()
    assert historical["mode"] == "unavailable"
    assert not historical["tools"]


def test_local_gold_etf_research_uses_only_dated_issuer_evidence(tmp_path):
    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    answer = ask(
        client,
        state,
        question="Research gold ETF",
        context={"screen": "overview", "instrument": "KOSH-EQUITY"},
    ).json()
    assert answer["mode"] == "deterministic"
    assert not answer["tools"]
    assert answer["context"]["instrument"] is None
    assert len(answer["citations"]) == 1
    citation = answer["citations"][0]
    assert citation["publisher"] == "Axis Mutual Fund"
    assert citation["published"] == "2025-08-07"
    assert citation["source_url"].endswith(".pdf#page=1")
    assert answer["blocks"][0]["citation_ids"] == [citation["passage_id"]]
    assert "today’s fees" in answer["blocks"][1]["text"]


def test_strategy_explanation_compares_only_saved_comparable_costs(tmp_path, monkeypatch):
    client = TestClient(create_app(tmp_path))
    book = approve(client, sampled(client))
    response = post(
        client,
        "/experiments",
        {
            "dataset_id": "sample",
            "start": "2025-04-01",
            "end": "2026-03-31",
            "initial_cash": "100000",
            "target_weights": {"KOSH-EQUITY": "0.7", "KOSH-GOLD": "0.3"},
            "commission_bps": "10",
            "slippage_bps": "10",
            "request_id": "explain_strategy_costs_run",
        },
    )
    response.raise_for_status()
    run = response.json()
    context = {"screen": "lab", "experiment_id": run["id"], "strategy_family": "sma"}
    result = ask(
        client,
        book,
        request_id="interpret_selected_result",
        question="explain this result",
        context=context,
        use_model=True,
    )
    result.raise_for_status()
    answer = result.json()
    assert answer["mode"] == "deterministic" and answer["model"] is None
    assert [tool["name"] for tool in answer["tools"]] == ["get_experiment"]
    assert "SMA trend following" in answer["blocks"][0]["text"]
    assert "synthetic weekday prices" in answer["blocks"][0]["text"]

    fee_change = ask(
        client,
        book,
        request_id="compare_edited_fee_with_one_run",
        parent_answer_id=answer["id"],
        question="what changed when I increased the fee?",
        use_model=True,
    ).json()
    assert fee_change["mode"] == "deterministic" and fee_change["model"] is None
    assert fee_change["context"]["experiment_id"] == run["id"]
    assert "one set of cost assumptions" in fee_change["blocks"][0]["text"]
    assert not fee_change["tools"][0]["figures"]

    comparison = ask(
        client,
        book,
        request_id="compare_selected_fees",
        parent_answer_id=answer["id"],
        question="compare the fees",
        use_model=True,
    ).json()
    assert comparison["mode"] == "deterministic" and comparison["model"] is None
    assert "same dates and starting resources" in comparison["blocks"][0]["text"]
    assert {f["ref"]: f["value"] for f in comparison["tools"][0]["figures"]} == {
        "experiment:sma:total_costs": run["result"]["families"]["sma"]["total_costs"],
        "experiment:buy_hold:total_costs": run["result"]["baseline"]["total_costs"],
    }

    unavailable = ask(
        client,
        book,
        request_id="explain_unavailable_family",
        question="explain this result",
        context={**context, "strategy_family": "rules"},
    ).json()
    assert "selection has no completed result" in unavailable["blocks"][0]["text"]
    assert not unavailable["tools"][0]["figures"]

    original = CompanionService.state

    def legacy_run(self, **options):
        current = original(self, **options)
        current["runs"][0]["result"]["baseline"] = {}
        return current

    monkeypatch.setattr(CompanionService, "state", legacy_run)
    missing = ask(
        client,
        book,
        request_id="compare_missing_baseline",
        question="How did the fees compare?",
        context=context,
    ).json()
    assert "verified buy-and-hold cost comparison is unavailable" in missing["blocks"][0]["text"]
    assert not missing["tools"][0]["figures"]


def test_groq_never_reads_imported_experiment_from_sample_book(tmp_path, monkeypatch):
    for key, value in {
        "KOSH_OLLAMA_ENABLED": "0",
        "KOSH_FREE_MODEL_ENABLED": "1",
        "KOSH_FREE_MODEL_PLAN": "free-no-billing",
        "KOSH_FREE_MODEL_CONSENT": "synthetic-only",
        "GROQ_API_KEY": "synthetic-test-key",
    }.items():
        monkeypatch.setenv(key, value)
    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    original = CompanionService.state

    def imported_run(self, **options):
        book = original(self, **options)
        book["runs"] = [{"id": "imported-run", "result": {"dataset": {"synthetic": False}}}]
        return book

    monkeypatch.setattr(CompanionService, "state", imported_run)
    result = ask(
        client,
        state,
        question="Walk me through this result",
        context={"screen": "lab", "experiment_id": "imported-run"},
        use_model=True,
        consent=True,
    )
    assert result.status_code == 422
    assert result.json()["error"] == "Imported strategy results stay local."
    budget = client.get("/api/companion/model-status").json()["budget"]
    assert budget["remaining_calls"] == budget["daily_calls"]


def test_future_projected_point_is_valid_and_future_observation_is_not(tmp_path):
    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    point = state["goal_status"]["points"][-1]["date"]
    assert point > state["as_of"]
    projected = ask(
        client,
        state,
        question="Explain this point",
        context={"screen": "overview", "chart": "goal-path", "selected_date": point},
    )
    assert projected.status_code == 200
    assert projected.json()["tools"][0]["name"] == "get_goal"
    observed = ask(
        client,
        state,
        request_id="future_activity_point",
        question="Explain this point",
        context={"screen": "overview", "chart": "activity", "selected_date": point},
    )
    assert observed.status_code == 422


def test_goal_relationship_keeps_contribution_math_in_local_answer():
    import json

    from kosh.assistant_runtime import VERSION
    from kosh.ollama_explanation import GOAL_RELATIONSHIP_NEXT_STEPS, prepare_explanation

    plan = prepare_explanation(
        {
            "as_of": "2026-11-20",
            "question": "How does that relate to my goal?",
            "runtime_version": VERSION,
            "selection": {"instrument": "KOSH-EQUITY"},
            "reads": [
                {
                    "name": "get_goal",
                    "as_of": "2026-11-20",
                    "category": "computed_result",
                    "summary": "Saved goal",
                    "details": {
                        "goal": {"assignments": {"KOSH-EQUITY": "1"}, "annual_return": "0"}
                    },
                },
            ],
        }
    )
    assert plan is not None
    assert plan.schema()["properties"]["explanation"]["enum"] == list(GOAL_RELATIONSHIP_NEXT_STEPS)
    draft = plan.draft(json.dumps({"explanation": GOAL_RELATIONSHIP_NEXT_STEPS[1], "quotes": []}))
    assert "portion assigned" in draft.blocks[0].text
    assert "adds scheduled contributions" in draft.blocks[0].text
    assert draft.blocks[0].text.endswith(GOAL_RELATIONSHIP_NEXT_STEPS[1])


def test_known_cash_scope_renders_the_whole_allocation_denominator():
    import json

    import pytest
    from kosh.common import DomainError
    from kosh.ollama_explanation import PORTFOLIO_SCOPE_NEXT_STEPS, prepare_explanation

    plan = prepare_explanation(
        {
            "as_of": "2026-11-20",
            "question": "Explain the observed portfolio including known cash.",
            "reads": [
                {
                    "name": "get_holdings",
                    "as_of": "2026-11-20",
                    "category": "observed_fact",
                    "summary": "Recorded balances",
                    "details": {"includes_known_cash": True, "scope_complete": True},
                },
            ],
        }
    )
    assert plan is not None
    choice = PORTFOLIO_SCOPE_NEXT_STEPS[1]
    draft = plan.draft(json.dumps({"explanation": choice, "quotes": []}))
    assert "against that whole total, including cash" in draft.blocks[0].text
    with pytest.raises(DomainError):
        plan.draft(
            json.dumps({"explanation": "Cash cannot change each holding’s weight.", "quotes": []})
        )


def test_concentration_explains_the_holding_without_adding_cash_to_its_value():
    import json

    import pytest
    from kosh.assistant_runtime import VERSION
    from kosh.common import DomainError
    from kosh.ollama_explanation import prepare_explanation

    envelope = {
        "as_of": "2026-11-20",
        "runtime_version": VERSION,
        "question": "Why does this selected holding dominate?",
        "selection": {"instrument": "KOSH-EQUITY"},
        "reads": [
            {
                "name": "get_holdings",
                "as_of": "2026-11-20",
                "category": "observed_fact",
                "summary": "Dated holding observations",
                "details": {"allocation_context": {"majority": True, "largest": True}},
            },
        ],
    }
    plan = prepare_explanation(envelope)
    assert plan is not None
    choices = plan.schema()["properties"]["explanation"]["enum"]
    draft = plan.draft(json.dumps({"explanation": choices[0], "quotes": []}))
    assert "value exceeds the other recorded balances combined" in draft.blocks[0].text
    assert "Cash counts toward the total used for comparison" in draft.blocks[0].text
    with pytest.raises(DomainError):
        plan.draft(
            json.dumps(
                {
                    "explanation": "Its value, combined with cash, makes up the largest share.",
                    "quotes": [],
                }
            )
        )

    envelope["reads"][0]["details"].clear()
    incomplete = prepare_explanation(envelope)
    assert incomplete is not None
    draft = incomplete.draft(json.dumps({"explanation": choices[0], "quotes": []}))
    assert "complete recorded allocation" in draft.blocks[0].text
    assert "exceeds" not in draft.blocks[0].text


def test_goal_gap_cannot_be_recast_as_the_amount_to_contribute():
    import json

    import pytest
    from kosh.assistant_runtime import VERSION
    from kosh.common import DomainError
    from kosh.ollama_explanation import prepare_explanation

    plan = prepare_explanation(
        {
            "as_of": "2026-11-21",
            "runtime_version": VERSION,
            "question": "How much remains before my fixed goal date?",
            "reads": [
                {
                    "name": "get_goal",
                    "as_of": "2026-11-21",
                    "category": "computed_result",
                    "summary": "Saved goal calculation",
                    "figures": [
                        {
                            "ref": "goal:gap",
                            "label": "Gap at the deadline",
                            "category": "computed_result",
                            "value": "10.00",
                            "unit": "INR",
                            "as_of": "2026-11-21",
                            "status": "supported",
                            "reason": "Saved assumptions",
                        }
                    ],
                },
            ],
        }
    )
    assert plan is not None
    with pytest.raises(DomainError):
        plan.draft(
            json.dumps(
                {"explanation": "The gap tells you how much more you have to add.", "quotes": []}
            )
        )
    choice = plan.schema()["properties"]["explanation"]["enum"][0]
    draft = plan.draft(json.dumps({"explanation": choice, "quotes": []}))
    assert "difference at your deadline" in draft.blocks[0].text
    assert "already includes the scheduled contributions" in draft.blocks[0].text


def test_paper_funding_read_explains_next_step_without_creating_an_account(tmp_path):
    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    answer = ask(
        client,
        state,
        question="What do I need before I can fund a practice account?",
        context={"screen": "paper", "chart": "paper-funding"},
    ).json()
    assert answer["mode"] == "deterministic"
    assert answer["tools"][0]["name"] == "get_paper_risk"
    assert "Complete a Strategy Lab experiment first" in answer["blocks"][0]["text"]
    assert client.get("/api/companion/paper").json()["accounts"] == []


def test_paper_receipt_business_date_rolls_over_at_kolkata_midnight():
    from kosh.common import book_date

    assert book_date("2026-11-20T18:29:59+00:00") == "2026-11-20"
    assert book_date("2026-11-20T18:30:00+00:00") == "2026-11-21"
