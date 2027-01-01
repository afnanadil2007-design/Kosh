"""Production HTTP assistant on disposable SQLite books, with outbound socket denial."""

from copy import deepcopy

from fastapi.testclient import TestClient
from kosh.common import today
from kosh.main import create_app

HEADERS = {"x-kosh-local": "1"}


def post(client: TestClient, path: str, body: dict):
    return client.post("/api/companion" + path, json=body, headers=HEADERS)


def sampled(client: TestClient, persona: str = "regular") -> dict:
    state = client.get("/api/companion").json()
    response = post(
        client,
        "/sample",
        {"persona": persona, "example_plan": True, "expected_revision": state["setup"]["revision"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def approve(client: TestClient, state: dict) -> dict:
    setup = state["setup"]
    for step in range(setup["step"] + 1, 6):
        response = post(
            client,
            "/setup",
            {
                "expected_revision": setup["revision"],
                "step": step,
                "profile": setup["profile"],
                "draft": setup["draft"],
            },
        )
        assert response.status_code == 200, response.text
        setup = response.json()
    response = post(
        client,
        "/goals/approve",
        {
            "expected_revision": setup["revision"],
            "plan": setup["draft"],
            "profile": setup["profile"],
            "acknowledge_stale": True,
            "request_id": "approval_question_1",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def ask(client: TestClient, state: dict, **values):
    return post(
        client,
        "/ask",
        {
            "book_id": state["setup"]["book_id"],
            "request_id": "production_question_1",
            "question": "How does my SIP relate to my goal?",
            "as_of": today().isoformat(),
            "confirm_synthetic_cloud_context": bool(values.get("consent")),
            **values,
        },
    )


def test_production_tools_education_goal_and_persistent_followup(tmp_path):
    directory = tmp_path / "disposable"
    client = TestClient(create_app(directory))
    state = approve(client, sampled(client))
    assert post(client, "/education", {}).status_code == 200
    assert post(client, "/education", {}).status_code == 200  # idempotent reference install
    response = ask(
        client, state, context={"instrument": "KOSH-EQUITY", "goal_id": state["active_goal"]["id"]}
    )
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["mode"] == "deterministic"
    assert "no generative model" in answer["label"]
    tools = {read["name"]: read for read in answer["tools"]}
    assert {"get_holdings", "inspect_coverage", "get_goal"} <= tools.keys()
    figures = {f["ref"]: f for read in tools.values() for f in read["figures"]}
    assert figures["holding:KOSH-EQUITY"]["value"] == "180000.00"
    assert figures["goal:assigned"]["value"] == "180000.00"
    assert (
        figures["goal:endpoint"]["value"] == state["goal_status"]["calculation"]["scenario_value"]
    )
    assert figures["goal:gap"]["value"] == state["goal_status"]["gap"]
    assert all(f["unit"] == "INR" for f in figures.values())
    assert any(
        block["category"] == "education" and block["citation_ids"] for block in answer["blocks"]
    )
    assert answer["citations"] and all(c["rights"] == "CC0" for c in answer["citations"])
    assert all(c["published"] <= today().isoformat() for c in answer["citations"])
    assert answer["model"] is None and answer["estimated_cost_usd"] == "0"
    assert client.get("/api/companion/answers").json()[0]["id"] == answer["id"]

    restarted = TestClient(create_app(directory))
    follow = ask(
        restarted,
        state,
        request_id="production_question_2",
        question="What about that?",
        parent_answer_id=answer["id"],
        conversation_id=answer["conversation_id"],
    )
    assert follow.status_code == 200, follow.text
    assert follow.json()["context"] == answer["context"]
    assert follow.json()["conversation_id"] == answer["conversation_id"]
    assert len(restarted.get("/api/companion/answers").json()) == 2
    assert client.get("/api/companion").json()["active_goal"] == state["active_goal"]


def test_production_no_false_education_refusal_and_disabled_model(tmp_path):
    client = TestClient(create_app(tmp_path / "disposable"))
    state = sampled(client)
    for i, question in enumerate(["What is an SIP?", "Explain why returns are not guaranteed"]):
        response = ask(client, state, request_id=f"education_question_{i}", question=question)
        assert response.status_code == 200, response.text
        assert response.json()["mode"] == "deterministic"
        assert any(b["category"] == "education" for b in response.json()["blocks"])
    response = ask(client, state, use_model=True, consent=True)
    assert response.status_code == 200, response.text
    assert response.json()["mode"] == "unavailable"
    assert response.json()["tools"]
    assert response.json()["model"] is None
    assert response.json()["estimated_cost_usd"] == "0"
    unconsented = ask(client, state, request_id="no_consent_question", use_model=True)
    assert unconsented.status_code == 200
    assert "consent" in unconsented.json()["warnings"][0]


def test_production_crossbook_missing_context_bad_intervals_and_tool_boundary(tmp_path):
    first = TestClient(create_app(tmp_path / "first"))
    second = TestClient(create_app(tmp_path / "second"))
    state = sampled(first)
    other = sampled(second)
    before = first.get("/api/companion").json()
    for values in [
        {"book_id": other["setup"]["book_id"]},
        {"context": {"instrument": "NOT-HELD"}},
        {"context": {"goal_id": "not-owned"}},
        {"context": {"scenario_id": "not-owned"}},
        {"context": {"experiment_id": "not-owned"}},
        {"parent_answer_id": "not-owned"},
        {"context": {"period_start": "2026-10-01"}},
        {"context": {"period_start": "2026-10-20", "period_end": "2026-10-01"}},
    ]:
        response = ask(first, state, **values)
        assert response.status_code == 422, response.text
    response = ask(first, state, question="Execute an order", tool_names=["execute_trade"])
    assert response.status_code == 200, response.text
    assert response.json()["mode"] == "unavailable"
    assert not response.json()["tools"]
    assert "allowlist" in response.json()["warnings"][0]
    after = first.get("/api/companion").json()
    assert before["portfolio"] == after["portfolio"]
    assert before["goals"] == after["goals"]
    assert before["profiles"] == after["profiles"]
    assert second.get("/api/companion/answers").json() == []


def test_production_idempotence_and_no_rewrite_of_saved_answer(tmp_path):
    client = TestClient(create_app(tmp_path / "disposable"))
    state = sampled(client)
    first = ask(client, state)
    assert first.status_code == 200, first.text
    second = ask(client, state)
    assert second.json() == first.json()
    assert len(client.get("/api/companion/answers").json()) == 1
    response = ask(client, state, question="A different question")
    assert response.status_code == 422
    assert client.get("/api/companion/answers").json()[0] == first.json()


def test_production_stale_holdings_do_not_become_zero_or_fresh(tmp_path):
    client = TestClient(create_app(tmp_path / "disposable"))
    state = sampled(client, "irregular")
    response = ask(client, state, context={"instrument": "KOSH-GOLD"}, tool_names=["get_holdings"])
    assert response.status_code == 200, response.text
    answer = response.json()
    figure = answer["tools"][0]["figures"][0]
    assert figure["value"] == "260000.00"
    assert figure["status"] == "stale"
    assert figure["as_of"] <= today().isoformat()
    assert any("stale" in block["text"] for block in answer["blocks"])
    assert state["portfolio"]["performance"]["value"] is None


def test_production_historical_question_does_not_return_current_holdings_as_past(tmp_path):
    client = TestClient(create_app(tmp_path / "disposable"))
    state = sampled(client)
    response = ask(client, state, as_of="2026-10-01", tool_names=["get_holdings"])
    assert response.status_code == 200, response.text
    assert response.json()["mode"] == "unavailable"
    assert not response.json()["tools"]
    assert "future-dated" in response.json()["warnings"][0]


def test_production_empty_book_exposes_unknowns_without_inventing_goal(tmp_path):
    client = TestClient(create_app(tmp_path / "empty"))
    state = client.get("/api/companion").json()
    response = ask(client, state, question="What information are you missing?")
    assert response.status_code == 200, response.text
    answer = response.json()
    assert not state["active_goal"]
    assert any(block["category"] == "unknown" for block in answer["blocks"])
    assert not any(f["ref"].startswith("goal:") for r in answer["tools"] for f in r["figures"])
    assert client.get("/api/companion").json()["active_goal"] is None


def test_production_prior_goal_context_uses_original_approved_snapshot(tmp_path):
    client = TestClient(create_app(tmp_path / "disposable"))
    state = approve(client, sampled(client))
    original = deepcopy(state["active_goal"])
    plan = deepcopy(state["plan"])
    plan["monthly"] = "20000"
    response = post(
        client,
        "/goals/approve",
        {
            "expected_revision": state["setup"]["revision"],
            "plan": plan,
            "profile": state["setup"]["profile"],
            "acknowledge_stale": True,
            "request_id": "approval_question_2",
        },
    )
    assert response.status_code == 200, response.text
    revised = response.json()
    assert revised["active_goal"]["version"] == 2
    response = ask(client, revised, context={"goal_id": original["id"]}, tool_names=["get_goal"])
    assert response.status_code == 200, response.text
    tool = response.json()["tools"][0]
    assert "prior goal approval snapshot" in tool["summary"]
    assert tool["figures"][0]["value"] == original["valuation"]["value"]
    assert client.get("/api/companion").json()["goals"][-1] == original


def test_production_saved_scenario_and_experiment_have_checked_numeric_references(tmp_path):
    client = TestClient(create_app(tmp_path / "disposable"))
    state = approve(client, sampled(client))
    plan = deepcopy(state["plan"])
    plan["monthly"] = "20000"
    response = post(
        client,
        "/scenarios",
        {
            "plan": plan,
            "weights": {"KOSH-EQUITY": "70", "KOSH-GOLD": "20", "Cash": "10"},
            "name": "Contribution review",
        },
    )
    assert response.status_code == 200, response.text
    state = response.json()
    scenario = state["scenarios"][0]
    response = ask(
        client,
        state,
        request_id="scenario_question_1",
        question="Explain this proposal",
        context={"scenario_id": scenario["id"]},
        tool_names=["get_scenario"],
    )
    assert response.status_code == 200, response.text
    tool = response.json()["tools"][0]
    figures = {f["ref"]: f for f in tool["figures"]}
    assert figures["scenario:monthly"]["value"] == "20000"
    assert (
        figures["scenario:endpoint"]["value"] == scenario["result"]["calculation"]["scenario_value"]
    )
    assert (
        figures["scenario:allocation:0:proposed"]["value"]
        == scenario["result"]["allocation"][0]["proposed"]
    )
    assert all(f["category"] == "scenario_assumption" for f in figures.values())
    assert "points" not in tool["details"]
    assert state["active_goal"]["monthly"] == "15000"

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
            "request_id": "experiment_for_explanation",
        },
    )
    assert response.status_code == 200, response.text
    run = response.json()
    assert run["status"] == "completed", run
    state = client.get("/api/companion").json()
    response = ask(
        client,
        state,
        request_id="experiment_question_1",
        question="Explain this run",
        context={
            "experiment_id": run["id"],
            "period_start": "2026-03-30",
            "period_end": "2026-03-31",
        },
        tool_names=["get_experiment"],
    )
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["mode"] == "deterministic", answer
    tool = answer["tools"][0]
    figures = {f["ref"]: f for f in tool["figures"]}
    for family in ("sma", "rebalance", "buy_hold"):
        result = (
            run["result"]["baseline"] if family == "buy_hold" else run["result"]["families"][family]
        )
        assert figures[f"experiment:{family}:final"]["value"] == result["final"]
        assert figures[f"experiment:{family}:total_costs"]["value"] == result["total_costs"]
        assert (
            figures[f"experiment:{family}:selected_value"]["value"] == result["curve"][-1]["equity"]
        )
        assert tool["details"]["selected_points"][family]["date"] == "2026-03-31"
        assert "curve" not in tool["details"]["selected_points"][family]
    assert tool["details"]["dataset"]["synthetic"] is True
    assert "dataset_snapshot" not in tool["details"]["specification"]
    assert "Synthetic" in tool["warnings"][0]
    assert client.get("/api/companion").json()["portfolio"] == state["portfolio"]


def test_production_profile_depth_changes_explanation_without_changing_goal(tmp_path):
    client = TestClient(create_app(tmp_path / "disposable"))
    state = approve(client, sampled(client))
    beginner = ask(
        client, state, request_id="depth_beginner_question", tool_names=["get_holdings", "get_goal"]
    ).json()
    profile = deepcopy(state["setup"]["profile"])
    profile["depth"] = "detailed"
    response = post(
        client, "/profile", {"profile": profile, "expected_revision": state["setup"]["revision"]}
    )
    assert response.status_code == 200, response.text
    revised = response.json()
    detailed = ask(
        client,
        revised,
        request_id="depth_detailed_question",
        tool_names=["get_holdings", "get_goal"],
    ).json()
    assert detailed["tools"][0]["summary"] != beginner["tools"][0]["summary"]
    assert "historical holdings" in detailed["tools"][0]["summary"]
    assert detailed["tools"][1]["summary"] != beginner["tools"][1]["summary"]
    assert detailed["tools"][0]["details"]["explanation_style"] == "detailed"
    assert revised["active_goal"] == state["active_goal"]
    assert detailed["tools"][1]["figures"] == beginner["tools"][1]["figures"]


def test_production_prior_goal_snapshot_survives_unavailable_current_progress(
    tmp_path, monkeypatch
):
    client = TestClient(create_app(tmp_path / "disposable"))
    state = approve(client, sampled(client))
    original = state["active_goal"]
    plan = deepcopy(state["plan"])
    plan["monthly"] = "20000"
    revised = post(
        client,
        "/goals/approve",
        {
            "expected_revision": state["setup"]["revision"],
            "plan": plan,
            "profile": state["setup"]["profile"],
            "acknowledge_stale": True,
            "request_id": "approve_revised_for_missing",
        },
    )
    assert revised.status_code == 200, revised.text
    state = revised.json()
    from kosh import companion_service

    monkeypatch.setattr(
        companion_service,
        "preview",
        lambda *_: {
            "calculation": None,
            "current": None,
            "warnings": ["Current price is missing"],
            "points": [],
            "gap": None,
            "state": "needs_review",
        },
    )
    response = ask(
        client,
        state,
        request_id="prior_during_missing_question",
        context={"goal_id": original["id"]},
        tool_names=["get_goal"],
    )
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["mode"] == "deterministic"
    assert answer["tools"][0]["figures"][0]["value"] == original["valuation"]["value"]
    assert "prior goal approval snapshot" in answer["tools"][0]["summary"]


def test_production_question_cancellation_and_duplicate_concurrency(tmp_path, monkeypatch):
    import asyncio
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from kosh.assistant_runtime import AssistantRuntime

    entered = threading.Event()
    original_read = AssistantRuntime._read

    async def slow(self, name, arguments, ctx):
        if name == "get_holdings":
            entered.set()
            await asyncio.sleep(30)
        return await original_read(self, name, arguments, ctx)

    monkeypatch.setattr(AssistantRuntime, "_read", slow)
    with TestClient(create_app(tmp_path / "disposable")) as client:
        state = sampled(client)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(ask, client, state, tool_names=["get_holdings"])
            assert entered.wait(timeout=5)
            duplicate = ask(client, state, tool_names=["get_holdings"])
            assert duplicate.status_code == 422, duplicate.text
            assert "already running" in duplicate.json()["error"]
            wrong = post(client, "/ask/production_question_1/cancel", {"book_id": "another-book"})
            assert wrong.status_code == 422
            cancelled = post(
                client, "/ask/production_question_1/cancel", {"book_id": state["setup"]["book_id"]}
            )
            assert cancelled.status_code == 200, cancelled.text
            assert cancelled.json() == {"cancelled": True}
            answer = pending.result(timeout=5)
        assert answer.status_code == 200, answer.text
        assert answer.json()["mode"] == "cancelled"
        assert not answer.json()["tools"]
        assert client.get("/api/companion/answers").json()[0]["mode"] == "cancelled"
        completed = post(
            client, "/ask/production_question_1/cancel", {"book_id": state["setup"]["book_id"]}
        )
        assert completed.json() == {"cancelled": False}


def test_production_concurrent_contexts_keep_independent_frozen_snapshots(tmp_path, monkeypatch):
    import asyncio
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from kosh.assistant_runtime import AssistantRuntime

    entered, release = threading.Event(), threading.Event()
    original_read = AssistantRuntime._read

    async def slow_selected(self, name, arguments, ctx):
        if ctx.selection.instrument == "KOSH-EQUITY":
            entered.set()
            while not release.is_set():
                await asyncio.sleep(0.005)
        return await original_read(self, name, arguments, ctx)

    monkeypatch.setattr(AssistantRuntime, "_read", slow_selected)
    with TestClient(create_app(tmp_path / "disposable")) as client:
        state = sampled(client)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                ask,
                client,
                state,
                request_id="concurrent_equity_question",
                context={"instrument": "KOSH-EQUITY"},
                tool_names=["get_holdings"],
            )
            assert entered.wait(timeout=5)
            try:
                second = ask(
                    client,
                    state,
                    request_id="concurrent_gold_question",
                    context={"instrument": "KOSH-GOLD"},
                    tool_names=["get_holdings"],
                )
                assert second.status_code == 200, second.text
            finally:
                release.set()
            first = pending.result(timeout=5)
        assert first.status_code == 200, first.text
        assert first.json()["tools"][0]["figures"][0]["ref"] == "holding:KOSH-EQUITY"
        assert second.json()["tools"][0]["figures"][0]["ref"] == "holding:KOSH-GOLD"
        assert first.json()["context"]["instrument"] == "KOSH-EQUITY"
        assert second.json()["context"]["instrument"] == "KOSH-GOLD"


def test_experiment_middle_session_family_survives_followup(tmp_path):
    client = TestClient(create_app(tmp_path / "selected-experiment"))
    current = approve(client, sampled(client))
    result = post(
        client,
        "/experiments",
        {
            "goal_id": current["active_goal"]["id"],
            "dataset_id": "sample",
            "start": "2025-04-01",
            "end": "2026-03-31",
            "initial_cash": "100000",
            "target_weights": {"KOSH-EQUITY": "0.7", "KOSH-GOLD": "0.3"},
            "request_id": "middle_selection_run",
        },
    )
    assert result.status_code == 200
    run = result.json()
    point = run["result"]["families"]["rebalance"]["curve"][50]
    response = ask(
        client,
        current,
        request_id="middle_selection_question",
        question="Explain this selected session",
        context={
            "experiment_id": run["id"],
            "strategy_family": "rebalance",
            "period_start": point["date"],
            "period_end": point["date"],
        },
        tool_names=["get_experiment"],
    )
    assert response.status_code == 200, response.text
    answer = response.json()
    details = answer["tools"][0]["details"]
    assert set(details["selected_points"]) == {"rebalance"}
    assert details["selected_points"]["rebalance"]["date"] == point["date"]
    selected = [f for f in answer["tools"][0]["figures"] if f["ref"].endswith(":selected_value")]
    assert selected[0]["value"] == point["equity"]
    follow = ask(
        client,
        current,
        request_id="middle_selection_followup",
        question="Why did that happen?",
        parent_answer_id=answer["id"],
        tool_names=["get_experiment"],
    )
    assert follow.status_code == 200, follow.text
    assert follow.json()["context"] == answer["context"]
    drawdown = ask(
        client,
        current,
        request_id="middle_selection_drawdown",
        question="What does the drawdown tell me?",
        context={**response.json()["context"], "strategy_view": "equity"},
    )
    assert drawdown.status_code == 200, drawdown.text
    assert drawdown.json()["context"]["strategy_view"] == "drawdown"
    assert "Drawdown measures" in drawdown.json()["blocks"][0]["text"]


def test_model_identity_stays_local_and_conversations_delete_independently(tmp_path, monkeypatch):
    monkeypatch.setenv("KOSH_OLLAMA_ENABLED", "0")
    monkeypatch.setenv("KOSH_FREE_MODEL_ENABLED", "0")
    with TestClient(create_app(tmp_path / "identity")) as client:
        book = sampled(client)
        first = ask(
            client,
            book,
            request_id="identity-first",
            question="Which AI are you using?",
            use_model=True,
        )
        first.raise_for_status()
        answer = first.json()
        assert answer["mode"] == "deterministic" and answer["actual_model"] is None
        assert "No generative model is configured" in answer["blocks"][0]["text"]
        questions = []
        for identity in ("independent-one", "independent-two"):
            turn = ask(client, book, request_id=identity, question="Explain my portfolio.")
            turn.raise_for_status()
            assert turn.json()["conversation_id"] == identity
            questions.append(identity)
        for _ in range(2):
            reply = post(
                client, f"/answers/{questions[0]}/delete", {"book_id": book["setup"]["book_id"]}
            )
            assert reply.status_code == 200
        remaining = client.get("/api/companion/answers").json()
        assert {entry["conversation_id"] for entry in remaining} == {questions[1], "identity-first"}
