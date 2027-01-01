"""Read persisted paper fills without changing paper or observed-account authority."""

from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from kosh.common import DomainError, today
from kosh.main import create_app
from kosh.paper_adapter import LocalPaperAdapter
from kosh.paper_service import PaperService
from test_companion_assistant import ask, sampled


def partial_book(tmp_path: Path):
    app = create_app(tmp_path / "book")
    client = TestClient(app)
    state = sampled(client)
    paper = PaperService(app.state.service.store)
    account = paper.create_account(
        "Synthetic paper explanation", "1000", {"KOSH-EQUITY": "100"}, state["as_of"]
    )
    intent = paper.submit(
        account["id"],
        "explain-partial",
        "KOSH-EQUITY",
        "buy",
        "4",
        state["as_of"],
        fixture="partial",
    )
    assert paper.work(LocalPaperAdapter(paper.store), clock=100)
    assert paper.order(intent["id"])["status"] == "partial"
    return client, state, paper, account, intent


def inspect(client, state, identity, request_id="paper_explanation_read"):
    return ask(
        client,
        state,
        request_id=request_id,
        question="Explain the partial paper fill and fees.",
        context={"paper_order_id": identity},
        tool_names=["get_paper_risk"],
    )


def test_partial_paper_read_exposes_exact_fills_fees_and_current_resources(tmp_path):
    client, state, paper, account, intent = partial_book(tmp_path)
    before_account, before_orders = paper.account(account["id"]), paper.orders(account["id"])
    reply = inspect(client, state, intent["id"])
    assert reply.status_code == 200, reply.text
    read = next(r for r in reply.json()["tools"] if r["name"] == "get_paper_risk")
    figures = {f["ref"]: f for f in read["figures"]}
    assert {
        "paper:order:filled_quantity",
        "paper:account:cash",
        "paper:account:held_quantity",
    } <= figures.keys()
    assert figures["paper:order:filled_quantity"]["value"] == "2"
    assert figures["paper:order:filled_quantity"]["unit"] == "units"
    assert figures["paper:account:cash"]["value"] == "799.8"
    assert figures["paper:account:cash"]["unit"] == "INR"
    assert figures["paper:account:held_quantity"]["value"] == "2"
    fill = read["details"]["fills"][0]
    charged = figures[f"paper:fill:{fill['id']}:fee"]
    assert charged["value"] == "0.2" and charged["sources"] == [fill["id"]]
    assert figures["paper:order:modeled_fee"]["value"] == "0.4"
    assert read["details"]["fill_count"] == 1 and not read["details"]["fills_truncated"]
    assert read["details"]["instrument"] == "KOSH-EQUITY"
    assert all(f["category"] == "scenario_assumption" for f in figures.values())
    assert all(f["as_of"] == state["as_of"] for f in figures.values())
    assert paper.account(account["id"]) == before_account
    assert paper.orders(account["id"]) == before_orders
    after = client.get("/api/companion").json()
    assert after["portfolio"] == state["portfolio"] and after["goals"] == state["goals"]


def test_other_order_fill_invalidates_cached_current_paper_resources(tmp_path):
    client, state, paper, account, intent = partial_book(tmp_path)
    first = inspect(client, state, intent["id"])
    assert first.status_code == 200, first.text
    second = inspect(client, state, intent["id"], "paper_same_state_read")
    assert second.status_code == 200 and second.json()["cache_hit"]
    selected_before = paper.order(intent["id"])
    other = paper.submit(
        account["id"], "other-paper-order", "KOSH-EQUITY", "buy", "1", state["as_of"]
    )
    paper.reconcile(other["id"], LocalPaperAdapter(paper.store).submit(other))
    assert paper.order(intent["id"]) == selected_before
    third = inspect(client, state, intent["id"], "paper_new_cash_read")
    assert third.status_code == 200 and not third.json()["cache_hit"]
    read = next(r for r in third.json()["tools"] if r["name"] == "get_paper_risk")
    figures = {f["ref"]: f for f in read["figures"]}
    assert figures["paper:account:cash"]["value"] == "699.7"
    assert figures["paper:account:held_quantity"]["value"] == "3"
    assert read["details"]["fill_count"] == 1


def test_paper_history_read_is_book_bound_and_cannot_backdate_current_fills(tmp_path):
    client, state, _, _, intent = partial_book(tmp_path)
    other = TestClient(create_app(tmp_path / "other"))
    other_state = sampled(other)
    denied = inspect(other, other_state, intent["id"])
    assert denied.status_code == 422
    denied = ask(
        client,
        state,
        request_id="paper_backdated_read",
        question="Explain the paper fills.",
        context={"paper_order_id": intent["id"]},
        tool_names=["get_paper_risk"],
        as_of=(today() - timedelta(days=1)).isoformat(),
    )
    assert denied.status_code == 422 or denied.json()["mode"] == "unavailable"


def test_paper_inspection_bounds_fill_history_and_uses_the_same_read_snapshot(tmp_path):
    from kosh.storage import SQLiteStore

    paper = PaperService(SQLiteStore(tmp_path / "paper"))
    account = paper.create_account("Bounded history", "1000", {"A": "1"}, "2026-01-05")
    order = paper.submit(account["id"], "many-exact-fills", "A", "buy", "21", "2026-01-05")
    paper.reconcile(
        order["id"],
        {
            "id": order["id"],
            "status": "filled",
            "fills": [
                {"id": f"fill-{index}", "quantity": "1", "price": "1", "fee": "0.001"}
                for index in range(21)
            ],
        },
    )
    view = paper.inspection(order["id"])
    assert len(view["fills"]) == 20 and view["fill_count"] == 21 and view["fills_truncated"]
    assert view["order"]["filled_quantity"] == "21"
    assert view["account"]["positions"] == {"A": "21"}
    assert view["as_of"] == today().isoformat()
    with pytest.raises(DomainError, match="does not belong"):
        paper.inspection("not-owned")


def test_paper_inspection_cannot_mix_cash_from_a_later_commit(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    _, state, paper, account, selected = partial_book(tmp_path)
    other = paper.submit(
        account["id"], "concurrent-fill", "KOSH-EQUITY", "buy", "1", state["as_of"]
    )
    snapshot = LocalPaperAdapter(paper.store).submit(other)
    original = paper._order
    changed = []

    def read_then_commit(db, identity):
        order = original(db, identity)
        if identity == selected["id"] and not changed:
            changed.append(True)
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(paper.reconcile, other["id"], snapshot).result(timeout=5)
        return order

    monkeypatch.setattr(paper, "_order", read_then_commit)
    view = paper.inspection(selected["id"])
    assert view["account"]["cash"] == "799.8"
    assert view["account"]["positions"] == {"KOSH-EQUITY": "2"}
    assert paper.account(account["id"])["cash"] == "699.7"


def test_paper_change_during_generation_cannot_publish_stale_cash(tmp_path, monkeypatch):
    from decimal import Decimal

    from kosh.assistant_runtime import AnswerBlock, ModelDraft, ProviderStep
    from kosh.ollama_gateway import OllamaPlanner

    monkeypatch.setenv("KOSH_OLLAMA_ENABLED", "1")
    monkeypatch.setenv("KOSH_OLLAMA_MODEL", "qwen3:0.6b-kosh4")
    monkeypatch.setenv("KOSH_OLLAMA_DIGEST", "a" * 64)
    client, state, paper, account, selected = partial_book(tmp_path)
    other = paper.submit(
        account["id"], "later-paper-fill", "KOSH-EQUITY", "buy", "1", state["as_of"]
    )

    async def generate(self, messages, definitions, remaining):
        paper.reconcile(other["id"], LocalPaperAdapter(paper.store).submit(other))
        return ProviderStep(
            [],
            ModelDraft(
                blocks=[
                    AnswerBlock(
                        category="computed_result",
                        text="The posted paper fills belong to the isolated simulator.",
                    )
                ]
            ),
            1,
            1,
            Decimal(0),
            [],
        )

    monkeypatch.setattr(OllamaPlanner, "step", generate)
    response = ask(
        client,
        state,
        request_id="late_paper_answer",
        question="Explain this paper account.",
        context={"paper_order_id": selected["id"]},
        tool_names=["get_paper_risk"],
        use_model=True,
        consent=True,
    )
    assert response.status_code == 422, response.text
    assert "paper" in response.json()["error"].lower()
    assert client.get("/api/companion/answers").json() == []
    with paper.store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM explanation_cache").fetchone()[0] == 0
