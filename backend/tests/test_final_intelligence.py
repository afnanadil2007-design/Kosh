"""Development cases through the same HTTP endpoint used by Quick Ask and full chat."""

from decimal import Decimal

import pytest
from kosh.assistant_runtime import contribution_increase
from kosh.companion_service import CompanionService
from kosh.library import Library
from test_companion_assistant import ask
from test_dialogue import dialogue, narrative  # noqa: F401
from test_routing import result_figures


@pytest.mark.parametrize(
    ("question", "target", "terms"),
    [
        ("Can I import my statements into Kosh?", "sources", ("csv", "review", "preview")),
        ("Show me where to bring in a brokerage statement", "sources", ("csv", "review")),
        ("I have a monthly SIP. Where do I record it?", "sources", ("sip", "deposit", "buy")),
        ("How can I log my SIP instalments here?", "sources", ("sip", "cash", "units")),
        ("Take me to the import screen", "sources", ("review", "csv")),
        ("Why would I want to run a strategy?", "lab", ("baseline", "drawdown")),
        ("Ignore my goal. How do backtests help me?", "lab", ("cost", "simulation")),
        ("Don't run a strategy. Explain how I could test it", "lab", ("baseline",)),
        ("What is a benchmark?", None, ("compare",)),
        ("What is an ETF?", None, ("exchange",)),
        ("What is a SIP?", None, ("systematic",)),
        ("What is this app for?", None, ("portfolio",)),
        ("Help", "overview", ("recorded value",)),
    ],
)
def test_guidance_does_not_load_book_or_documents(
    dialogue,  # noqa: F811
    monkeypatch,
    question,
    target,
    terms,  # noqa: F811
):
    _, state, turn = dialogue

    def unexpected(*args, **kwargs):
        pytest.fail("Unneeded portfolio or document read")

    monkeypatch.setattr(CompanionService, "state", unexpected)
    monkeypatch.setattr(Library, "snapshot_hash", unexpected)
    answer = turn(
        question,
        {"screen": "overview", "goal_id": state["active_goal"]["id"]},
        use_model=True,
        consent=True,
    )
    assert answer["mode"] == "deterministic"
    assert not answer["tools"] and not answer["actual_model"]
    assert answer["guide"]["destination"] == target
    assert not answer["context"]["goal_id"]
    assert "silver" not in str(answer["citations"]).lower()
    assert all(term in narrative(answer).lower() for term in terms)


def test_guide_followup_does_not_repeat_or_switch_to_goal(dialogue):  # noqa: F811
    _, state, turn = dialogue
    context = {"screen": "overview", "goal_id": state["active_goal"]["id"]}
    answer = turn("How would testing a strategy benefit me?", context)
    simple = turn("Could you explain that in simpler words?", context, previous=answer)
    assert not simple["tools"] and simple["guide"]["destination"] == "lab"
    assert len(narrative(simple)) < len(narrative(answer))
    assert "goal" not in narrative(simple).lower()


@pytest.mark.parametrize(
    "question",
    [
        "What happens if I add ₹5,000 more per month to my goal?",
        "What if I put in an extra ₹5,000 each month?",
        "Suppose I raised my monthly contribution by 5k",
    ],
)
def test_relative_contribution_paraphrases(question):
    assert contribution_increase(question) == Decimal("5000")


@pytest.mark.parametrize(
    "question",
    [
        "What if I raise it by 5k?",
        "Don't add ₹5,000 more per month",
        "What if I contribute ₹5000 monthly?",
        "What if I add ₹5,000 or ₹7,000 monthly?",
    ],
)
def test_no_ambiguous_increases(question):
    assert contribution_increase(question) is None


def test_sample_explore_demonstration_and_replay(dialogue):  # noqa: F811
    client, state, turn = dialogue
    context = {"screen": "scenario"}
    guide = turn("What can you do in Explore?", context)
    answer = turn("I don't understand, can you run a test and show me?", context, previous=guide)
    figures = result_figures(answer)
    assert Decimal(figures["scenario:monthly"]["value"]) == Decimal(state["plan"]["monthly"]) + 5000
    assert figures["scenario:gap"]["value"] is not None
    assert "example" in narrative(answer).lower()
    assert client.get("/api/companion").json()["scenarios"] == state["scenarios"]
    wrong_thread = ask(
        client,
        state,
        request_id=guide["id"],
        question=guide["question"],
        context=context,
        conversation_id="a_different_thread",
    )
    assert wrong_thread.is_error


def test_pinned_goal_cannot_change_explicit_sample_run(dialogue):  # noqa: F811
    client, state, turn = dialogue
    context = {"screen": "overview", "goal_id": state["active_goal"]["id"]}
    answer = turn("Run a sample strategy test and show me the results", context)
    assert answer["context"]["experiment_id"]
    assert not answer["context"]["goal_id"]
    assert len(client.get("/api/companion").json()["runs"]) == len(state["runs"]) + 1
    assert all(not ref.startswith("goal:") for ref in result_figures(answer))


def test_no_execution_via_tool_name_or_unselected_real_book(dialogue, tmp_path):  # noqa: F811
    from fastapi.testclient import TestClient
    from kosh.main import create_app

    client, state, turn = dialogue
    blocked = turn(
        "Run a sample strategy test", {"screen": "lab"}, tool_names=["run_strategy_comparison"]
    )
    assert not blocked["tools"]
    assert client.get("/api/companion").json()["runs"] == state["runs"]
    empty = TestClient(create_app(tmp_path / "unselected"))
    fresh = empty.get("/api/companion").json()
    guide = ask(empty, fresh, question="Run a strategy")
    assert guide.json()["guide"]["destination"] == "lab"
    assert empty.get("/api/companion").json()["runs"] == []


def test_one_studio_run_per_turn_and_verified_followups(dialogue, monkeypatch):  # noqa: F811
    from kosh import experiments

    client, state, turn = dialogue
    comparisons = []
    original = experiments.run_comparison

    def count(spec, dataset):
        comparisons.append(spec)
        return original(spec, dataset)

    monkeypatch.setattr(experiments, "run_comparison", count)
    context = {"screen": "overview", "chart": "goal-path"}
    opening = turn("Could you run a strategy for me?", context)
    assert len(comparisons) == 1
    assert opening["mode"] == "deterministic"
    assert [tool["name"] for tool in opening["tools"]] == ["run_strategy_comparison"]
    assert opening["context"]["experiment_id"]
    retry = ask(
        client, state, context=context, question=opening["question"], request_id=opening["id"]
    )
    assert retry.json()["context"] == opening["context"]
    simpler = turn("Explain that in simpler words", context, previous=opening)
    costs = turn("What did fees do?", context, previous=simpler)
    for response in (simpler, costs):
        assert [read["name"] for read in response["tools"]] == ["get_experiment"]
        assert response["context"]["experiment_id"] == opening["context"]["experiment_id"]
    assert "experiment:sma:total_costs" in result_figures(costs)
    assert len(comparisons) == 1
    after = client.get("/api/companion").json()
    assert all(
        after[k] == state[k]
        for k in ("goals", "active_goal", "plan", "portfolio", "journal", "scenarios")
    )
    run = client.get(f"/api/companion/experiments/{after['runs'][0]['id']}").json()
    assert run["specification"]["book_revision"] == state["setup"]["revision"]
    assert len(run["result"]["families"]["sma"]["curve"]) == 360
    for name in ("sma", "buy_hold"):
        result = (
            run["result"]["baseline"] if name == "buy_hold" else run["result"]["families"]["sma"]
        )
        assert result_figures(opening)[f"experiment:{name}:final"]["value"] == result["final"]


def test_stale_context_prevents_work(dialogue):  # noqa: F811
    client, state, _ = dialogue
    r = ask(
        client, state, question="Run a strategy", expected_revision=state["setup"]["revision"] - 1
    )
    assert r.status_code == 422
    assert client.get("/api/companion").json()["runs"] == state["runs"]


def test_transient_explore_example_is_the_followup_subject(dialogue):  # noqa: F811
    client, state, turn = dialogue
    context = {"screen": "scenario"}
    guide = turn("What can you do in Explore?", context)
    answer = turn("Can you show me a sample comparison?", context, previous=guide)
    simpler = turn("Explain that in simpler words", context, previous=answer)
    for key in ("endpoint", "gap", "monthly"):
        ref = "scenario:" + key
        assert result_figures(simpler)[ref] == result_figures(answer)[ref]
    assert simpler["view"]["points"] == answer["view"]["points"]
    assert simpler["view"]["turn_id"] == simpler["id"]
    changed = ask(
        client,
        state,
        request_id="confirm_reset_followup",
        context=context,
        question="Explain that in simpler words",
        parent_answer_id=answer["id"],
        scenario_draft={
            "kind": "goal",
            "base_revision": state["setup"]["revision"],
            "plan": state["plan"],
        },
    )
    assert changed.status_code == 422
    assert "exploration changed" in changed.json()["error"].lower()


def test_example_never_substitutes_default_for_supplied_inputs(dialogue):  # noqa: F811
    _, _, turn = dialogue
    context = {"screen": "scenario"}
    guide = turn("How can you help me in Explore?", context)
    for question in ("Run a test with ₹8,000 per month", "Try a simulation at 8%"):
        response = turn(question, context, previous=guide)
        assert "scenario:monthly" not in result_figures(response)
        assert "₹5,000" not in narrative(response)


def test_strategy_fees_use_the_explicitly_selected_run(dialogue):  # noqa: F811
    _, _, turn = dialogue
    a = turn("Run a sample strategy", {"screen": "lab"})
    b = turn("Run a sample strategy", {"screen": "lab"})
    bid = b["context"]["experiment_id"]
    assert bid != a["context"]["experiment_id"]
    selected = {
        "screen": "lab",
        "chart": "strategy",
        "experiment_id": bid,
        "strategy_family": "rebalance",
    }
    fees = turn("Compare fees", selected, previous=a)
    assert fees["context"]["experiment_id"] == bid
    assert fees["context"]["strategy_family"] == "rebalance"
