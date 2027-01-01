"""Dated chart questions must use their exact signed-in book and plotted point."""

import pytest
from kosh.library import Library
from test_dialogue import dialogue, visible  # noqa: F401


@pytest.mark.parametrize(
    "text",
    [
        "How much will I have on the selected date?",
        "What will my balance be at this point?",
        "Can you explain this path?",
        "What does this point mean?",
        "Show my projected value here",
    ],
)
def test_goal_path_replies_at_pinned_point(dialogue, text):  # noqa: F811
    _, state, turn = dialogue
    point = state["goal_status"]["points"][14]
    answer = turn(
        text,
        {
            "screen": "overview",
            "chart": "goal-path",
            "goal_id": state["active_goal"]["id"],
            "selected_date": point["date"],
        },
    )
    assert [t["name"] for t in answer["tools"]] == ["get_goal"]
    assert answer["context"]["selected_date"] == point["date"]
    assert "goal:selected_point" in visible(answer)
    assert answer["blocks"][0]["numeric_refs"] == ["goal:selected_point"]
    chosen = next(f for f in answer["tools"][0]["figures"] if f["ref"] == "goal:selected_point")
    assert chosen["value"] == point["scenario"]
    assert answer["view"]["points"][14]["scenario"] == point["scenario"]


def test_explicit_portfolio_request_does_not_open_unrelated_library(dialogue, monkeypatch):  # noqa: F811
    _, _, turn = dialogue

    def forbidden(*args, **kwargs):
        raise AssertionError("No document retrieval is needed to inspect holdings")

    monkeypatch.setattr(Library, "documents", forbidden)
    answer = turn("How is my portfolio performing?", {"screen": "overview"})
    assert [t["name"] for t in answer["tools"]] == ["get_holdings"]
    assert not answer["citations"]
