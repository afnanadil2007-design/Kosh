"""Server-owned response components and bindings. No writes on re-render."""

import copy

import pytest
from kosh.companion_assistant import stored_answer
from kosh.storage import encode
from test_companion_assistant import post
from test_dialogue import dialogue  # noqa: F401
from test_routing import result_figures


@pytest.mark.parametrize(
    ("question", "kind", "action"),
    [
        ("How am I doing with my investments?", "goal", "scenario"),
        ("What if I add ₹5,000 more per month?", "goal", "scenario"),
        ("How is my portfolio performing?", "portfolio", "sources"),
        ("How is my portfolio allocated?", "portfolio", "overview"),
        ("Run a sample strategy", "strategy", "lab"),
    ],
)
def test_checked_view_and_inspection_bindings(dialogue, question, kind, action):  # noqa: F811
    client, state, turn = dialogue
    answer = turn(question, {"screen": "overview"})
    view = answer["view"]
    assert (view["kind"], view["action"], view["version"]) == (kind, action, 1)
    assert view["turn_id"] == answer["id"] and view["book_id"] == state["setup"]["book_id"]
    assert view["revision"] == answer["book_revision"] == state["setup"]["revision"]
    assert view["as_of"] == answer["as_of"] and view["currency"] == "INR"
    assert len(answer["receipts"]) == len(answer["tools"])
    assert len({r["key"] for r in answer["receipts"]}) == len(answer["tools"])
    assert all(r["elapsed_ms"] >= 0 and r["turn_id"] == answer["id"] for r in answer["receipts"])
    if kind == "goal":
        assert view["goal_id"] == state["active_goal"]["id"]
        if "5,000" in question:
            preview = post(
                client,
                "/goals/preview",
                {
                    "plan": {**state["plan"], "monthly": "20000"},
                    "kind": "goal",
                    "compare_saved": True,
                    "base_revision": state["setup"]["revision"],
                },
            ).json()
            figures = result_figures(answer)
            assert view["points"] == preview["points"]
            assert view["baseline"] == preview["saved_path"]
            assert view["gap"] == preview["gap"] == figures["scenario:gap"]["value"]
            assert (
                view["baseline_gap"]
                == state["goal_status"]["gap"]
                == figures["scenario:saved_gap"]["value"]
            )
            assert view["result_id"] == answer["context"]["scenario_snapshot"]
    if kind == "strategy":
        assert view["result_id"] == answer["context"]["experiment_id"]
    again = client.get("/api/companion/answers").json()[0]
    assert again["view"] == view
    assert client.get("/api/companion").json()["plan"] == state["plan"]


def test_corrupt_or_unsupported_view_never_breaks_text_history(dialogue):  # noqa: F811
    _, _, turn = dialogue
    original = turn("What if I add ₹5,000 more per month?", {"screen": "overview"})
    for damaged in (
        {"kind": "unknown"},
        {"action": "save"},
        {"action": "https://example.org/"},
        {"book_id": "other"},
        {"as_of": "2026-01-01"},
        {"currency": "USD"},
        {"monthly": "NaN"},
        {"gap": "Infinity"},
        {"gap": "1.00"},
        {"version": 2},
        {"turn_id": "other_turn"},
        {"script": "<b>untrusted</b>"},
        {"points": [{"date": "2026-01-01", "scenario": "1", "contributions": "0"}] * 603},
    ):
        bad = copy.deepcopy(original)
        bad["view"].update(damaged)
        restored = stored_answer(encode(bad))
        assert restored.view is None
        assert restored.blocks[0].text == original["blocks"][0]["text"]


def test_canonical_preview_rejects_stale_recalculation(dialogue):  # noqa: F811
    client, state, _ = dialogue
    r = post(
        client,
        "/goals/preview",
        {
            "kind": "goal",
            "plan": state["plan"],
            "compare_saved": True,
            "base_revision": state["setup"]["revision"] - 1,
        },
    )
    assert r.status_code == 422
