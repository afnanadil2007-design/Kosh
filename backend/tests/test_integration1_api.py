from pathlib import Path

from fastapi.testclient import TestClient
from kosh.main import create_app
from kosh.strategy_dsl import builtins
from test_companion_product import post, sample, state
from test_companion_quant import run_request


def test_confirmed_rules_and_isolated_paper_are_actual_persistent_api_state(tmp_path: Path) -> None:
    directory = tmp_path / "api"
    with TestClient(create_app(directory)) as client:
        sample(client)
        before = state(client)
        definition = builtins()["sma_cross"]
        refused = post(client, "/experiments", run_request(before, strategy=definition))
        assert refused.status_code == 422
        inspected = post(client, "/strategies/inspect", definition)
        assert inspected.status_code == 200
        approval = {
            "name": "Daily crossover",
            "definition": definition,
            "request_id": "strategy-test-1",
        }
        saved = post(client, "/strategies/approve", approval)
        assert saved.status_code == 200, saved.text
        assert post(client, "/strategies/approve", approval).json() == saved.json()
        run = post(client, "/experiments", run_request(before, strategy_id=saved.json()["id"]))
        assert run.status_code == 200, run.text
        run = run.json()
        assert run["status"] == "completed", run.get("error")
        assert run["result"]["families"]["rules"]["fills"]
        funded = post(
            client,
            "/paper",
            {
                "name": "Separate practice",
                "experiment_id": run["id"],
                "family": "rules",
                "cash": "1000",
                "confirmed_simulation": True,
            },
        )
        assert funded.status_code == 200, funded.text
        account = funded.json()
        denied = post(
            client,
            f"/paper/{account['id']}/orders",
            {
                "request_id": "oversell-api",
                "instrument": "KOSH-EQUITY",
                "side": "sell",
                "quantity": "1",
                "as_of": account["market_date"],
            },
        )
        assert denied.json()["status"] == "refused", denied.text
        accepted = post(
            client,
            f"/paper/{account['id']}/orders",
            {
                "request_id": "timeout-api1",
                "instrument": "KOSH-EQUITY",
                "side": "buy",
                "quantity": "2",
                "as_of": account["market_date"],
                "fixture": "timeout_after_accept",
            },
        )
        assert accepted.json()["status"] == "queued", accepted.text
        assert state(client)["portfolio"] == before["portfolio"]
        assert state(client)["goals"] == before["goals"]
        assert post(client, "/paper/update", {}).status_code == 200
        # Explicit updates advance durable retries; no real-account authority changes.
        current = client.get(f"/api/companion/paper/{account['id']}").json()
        assert current["orders"][0]["status"] in {"unknown", "filled"}
        receipt = client.get(f"/api/companion/paper/orders/{accepted.json()['id']}")
        assert receipt.status_code == 200, receipt.text
        assert receipt.json()["order"]["id"] == accepted.json()["id"]
        assert receipt.json()["account"]["id"] == account["id"]
    with TestClient(create_app(directory)) as restarted:
        view = restarted.get(f"/api/companion/paper/{account['id']}").json()
        assert len(view["orders"]) == 2
        assert state(restarted)["portfolio"] == before["portfolio"]
        assert restarted.post(
            "/api/orders", json={}, headers={"X-Kosh-Local": "1"}
        ).status_code in {404, 405}


def test_goal_revision_draft_is_separate_and_revision_checked(tmp_path: Path) -> None:
    from test_companion_product import approve, review

    with TestClient(create_app(tmp_path / "draft")) as client:
        sample(client)
        review(client)
        assert approve(client).status_code == 200
        before = state(client)
        draft = {**before["plan"], "monthly": "4321"}
        payload = {
            "expected_draft_revision": 0,
            "base_goal_id": before["active_goal"]["id"],
            "plan": draft,
        }
        saved = post(client, "/goals/draft", payload)
        assert saved.status_code == 200, saved.text
        assert saved.json()["revision"] == 1
        assert post(client, "/goals/draft", payload).status_code == 422
        assert client.get("/api/companion/goals/draft").json()["plan"] == draft
        after = state(client)
        assert after["goals"] == before["goals"]
        assert after["portfolio"] == before["portfolio"]
        assert after["setup"] == before["setup"]


def test_paper_risk_read_is_book_bound_dated_and_does_not_submit(tmp_path: Path) -> None:
    from kosh.paper_service import PaperService

    app = create_app(tmp_path / "paper-read")
    with TestClient(app) as client:
        sample(client)
        current = state(client)
        service = PaperService(app.state.service.store)
        account = service.create_account(
            "Read-only explanation", "1000", {"A": "100"}, "2026-01-05"
        )
        order = service.submit(account["id"], "paper-read-order", "A", "sell", "1", "2026-01-05")
        question = {
            "book_id": current["setup"]["book_id"],
            "request_id": "paper_read_question",
            "question": "Explain this paper refusal",
            "as_of": current["as_of"],
            "context": {"paper_order_id": order["id"]},
            "tool_names": ["get_paper_risk"],
        }
        answer = post(client, "/ask", question)
        assert answer.status_code == 200, answer.text
        assert "insufficient_held_units" in answer.text
        assert len(service.orders(account["id"])) == 1
        assert (
            post(
                client,
                "/ask",
                {
                    **question,
                    "request_id": "foreign_paper_read",
                    "context": {"paper_order_id": "other-book-order"},
                },
            ).status_code
            == 422
        )
        assert (
            post(
                client,
                "/ask",
                {**question, "request_id": "prior_paper_read", "as_of": "2026-01-01"},
            ).status_code
            == 422
        )
