from fastapi.testclient import TestClient
from kosh.main import create_app
from test_companion_assistant import approve, post, sampled


def test_actions_reconcile_and_reviews_ignore_unrelated_preferences(tmp_path):
    client = TestClient(create_app(tmp_path / "one"))
    state = approve(client, sampled(client))
    result = client.get("/api/companion/actions").json()
    gap = next(a for a in result["actions"] if a["category"] == "scenario")
    assert "₹" in gap["observation"]
    assert state["goal_status"]["gap"] in gap["observation"].replace(",", "")
    assert "," in gap["observation"].split("₹")[1]
    assert gap["context"]["goal_id"] == state["active_goal"]["id"]
    assert post(client, f"/actions/{gap['id']}", {"status": "dismissed"}).status_code == 200
    reopened = TestClient(create_app(tmp_path / "one"))
    assert (
        next(
            a
            for a in reopened.get("/api/companion/actions").json()["actions"]
            if a["id"] == gap["id"]
        )["status"]
        == "dismissed"
    )
    other = TestClient(create_app(tmp_path / "two"))
    assert post(other, f"/actions/{gap['id']}", {"status": "reviewed"}).status_code == 422
    post(
        client,
        "/profile",
        {
            "expected_revision": state["setup"]["revision"],
            "profile": {**state["setup"]["profile"], "depth": "detailed"},
        },
    )
    after = reopened.get("/api/companion/actions").json()
    assert after["stale_reviews"] == 0
    assert next(a for a in after["actions"] if a["id"] == gap["id"])["status"] == "dismissed"
    assert post(client, f"/actions/{gap['id']}", {"status": "reviewed"}).status_code == 200


def test_goal_revision_changes_gap_action_not_unchanged_holding_issue(tmp_path):
    client = TestClient(create_app(tmp_path / "one"))
    state = approve(client, sampled(client))
    before = client.get("/api/companion/actions").json()
    coverage = next(a for a in before["actions"] if a["category"] == "data")
    concentration = next(a for a in before["actions"] if a["category"] == "analysis")
    gap = next(a for a in before["actions"] if a["category"] == "scenario")
    for action in [coverage, concentration, gap]:
        assert post(client, f"/actions/{action['id']}", {"status": "dismissed"}).status_code == 200
    revised = post(
        client,
        "/goals/approve",
        {
            "expected_revision": state["setup"]["revision"],
            "plan": {**state["plan"], "monthly": "1000"},
            "profile": state["setup"]["profile"],
            "request_id": "action-new-goal-version",
            "acknowledge_stale": True,
        },
    )
    assert revised.status_code == 200, revised.text
    after = client.get("/api/companion/actions").json()
    actions = {a["category"]: a for a in after["actions"]}
    for previous in [coverage, concentration]:
        assert actions[previous["category"]]["id"] == previous["id"]
        assert actions[previous["category"]]["status"] == "dismissed"
    assert actions["scenario"]["id"] != gap["id"]
    assert actions["scenario"]["status"] == "open"
    assert after["stale_reviews"] == 1
    assert post(client, f"/actions/{gap['id']}", {"status": "reviewed"}).status_code == 422


def test_changed_holding_evidence_changes_only_its_action_identity(tmp_path):
    from copy import deepcopy
    from types import SimpleNamespace

    from kosh.portfolio_actions import action_snapshot

    client = TestClient(create_app(tmp_path / "one"))
    state = approve(client, sampled(client))
    store = client.app.state.service.store
    service = SimpleNamespace(store=store, state=lambda: state)
    before = {a.category: a.id for a in action_snapshot(service).actions}
    changed = deepcopy(state)
    changed["portfolio"]["holdings"][0]["basis"]["value"] = "1234.00"
    service.state = lambda: changed
    after = {a.category: a.id for a in action_snapshot(service).actions}
    assert after["data"] != before["data"]
    assert after["analysis"] == before["analysis"]
    assert after["scenario"] == before["scenario"]


def test_empty_book_has_no_unconditional_strategy_recommendation(tmp_path):
    client = TestClient(create_app(tmp_path / "empty"))
    assert client.get("/api/companion/actions").json()["actions"] == []
