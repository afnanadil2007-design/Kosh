from fastapi.testclient import TestClient
from kosh.main import create_app
from test_companion_assistant import approve, post, sampled


def test_proposals_persist_but_apply_only_after_version_checked_approval(tmp_path):
    path = tmp_path / "one"
    client = TestClient(create_app(path))
    state = approve(client, sampled(client))
    revision = state["setup"]["revision"]
    profile = {**state["setup"]["profile"], "interests": "liquidity", "depth": "detailed"}
    proposal = post(
        client, "/memory/proposals", {"expected_revision": revision, "profile": profile}
    ).json()
    client = TestClient(create_app(path))
    assert client.get("/api/companion").json()["setup"]["profile"]["interests"] == "diversification"
    assert client.get("/api/companion/memory").json()["proposals"][0]["id"] == proposal["id"]
    assert (
        post(
            client,
            f"/memory/proposals/{proposal['id']}/approve",
            {"expected_revision": revision + 1},
        ).status_code
        == 422
    )
    assert (
        post(
            client, f"/memory/proposals/{proposal['id']}/approve", {"expected_revision": revision}
        ).status_code
        == 200
    )
    assert (
        post(
            client, f"/memory/proposals/{proposal['id']}/approve", {"expected_revision": revision}
        ).status_code
        == 422
    )
    exported = client.get("/api/companion/memory/export").json()
    assert exported["confirmed"]["interests"] == "liquidity"
    assert len(exported["history"]) == 2
    other = TestClient(create_app(tmp_path / "two"))
    assert other.get("/api/companion/memory").json()["proposals"] == []
    assert other.get("/api/companion/memory").json()["book_id"] != exported["book_id"]


def test_selected_historical_goal_records_its_own_version(tmp_path):
    from test_companion_assistant import ask

    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    older = state["active_goal"]["id"]
    revised = post(
        client,
        "/goals/approve",
        {
            "expected_revision": state["setup"]["revision"],
            "plan": {**state["plan"], "monthly": "18000"},
            "profile": state["setup"]["profile"],
            "request_id": "second-confirmed-goal",
            "acknowledge_stale": True,
        },
    ).json()
    assert revised["active_goal"]["id"] != older
    answer = ask(client, revised, context={"goal_id": older}, tool_names=["get_goal"]).json()
    assert answer["context"]["goal_version"] == older


def test_scenario_delta_keeps_saved_baseline_after_later_goal_approval(tmp_path):
    from decimal import Decimal

    from test_companion_assistant import ask

    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    saved = post(
        client,
        "/scenarios/context",
        {
            "plan": {**state["plan"], "monthly": "20000"},
            "base_revision": state["setup"]["revision"],
        },
    ).json()
    snap = client.get("/api/companion").json()["scenarios"][0]
    expected = Decimal(snap["result"]["calculation"]["scenario_value"]) - Decimal(
        state["goal_status"]["calculation"]["scenario_value"]
    )
    current = post(
        client,
        "/goals/approve",
        {
            "expected_revision": state["setup"]["revision"],
            "plan": {**state["plan"], "monthly": "1000"},
            "profile": state["setup"]["profile"],
            "request_id": "later-confirmed-goal",
            "acknowledge_stale": True,
        },
    ).json()
    answer = ask(
        client, current, tool_names=["get_scenario"], context={"scenario_id": saved["id"]}
    ).json()
    figures = answer["tools"][0]["figures"]
    assert (
        Decimal(next(f["value"] for f in figures if f["ref"] == "scenario:endpoint_delta"))
        == expected
    )
    assert answer["context"]["goal_version"] == state["active_goal"]["id"]
    refused = post(
        client,
        "/scenarios/context",
        {"plan": state["plan"], "base_revision": state["setup"]["revision"]},
    )
    assert refused.status_code == 422
