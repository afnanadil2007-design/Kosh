import asyncio
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from kosh.common import DomainError
from kosh.companion_service import CompanionService
from kosh.desk import DeskService
from kosh.main import create_app
from kosh.portfolio_research import REGISTRY, PortfolioResearch, RefreshInput, checked_url, edition
from kosh.storage import SQLiteStore
from test_companion_assistant import approve, ask, post, sampled


def test_confirmed_preferences_change_research_and_next_read_after_reload(tmp_path):
    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    research = client.get("/api/companion/research").json()
    assert research["articles"][0]["id"] == edition(REGISTRY[1]).id
    profile = {**state["setup"]["profile"], "interests": "liquidity", "depth": "detailed"}
    proposal = post(
        client,
        "/memory/proposals",
        {"expected_revision": state["setup"]["revision"], "profile": profile},
    ).json()
    assert (
        client.get("/api/companion/research").json()["articles"][0]["id"] == edition(REGISTRY[1]).id
    )
    assert (
        post(
            client,
            f"/memory/proposals/{proposal['id']}/approve",
            {"expected_revision": state["setup"]["revision"]},
        ).status_code
        == 200
    )
    client = TestClient(create_app(tmp_path))
    assert client.get("/api/companion/research").json()["articles"][0]["interests"] == ["liquidity"]
    answer = ask(
        client,
        state,
        question="What matters to my portfolio?",
        request_id="updated_memory_read",
        tool_names=["get_investor_memory", "get_portfolio_research"],
    ).json()
    assert any("detailed" in b["text"] and "liquidity" in b["text"] for b in answer["blocks"])
    assert answer["context"]["profile_version"] is not None
    assert answer["context"]["goal_version"] == state["active_goal"]["id"]
    selected = client.get("/api/companion/research?instrument=KOSH-GOLD").json()["articles"]
    assert all("gold" in a["exposures"] for a in selected)
    assert all(a["url"].startswith("https://www.investor.gov/") for a in selected)
    assert "no look-through" in selected[0]["why"]


def test_refresh_success_cache_limit_and_immutable_editions(tmp_path):
    service = CompanionService(DeskService(SQLiteStore(tmp_path)))
    service.sample("regular", service.state()["setup"]["revision"])
    research = PortfolioResearch(service)

    async def run():
        first = research.start(RefreshInput())
        with pytest.raises(DomainError, match="already running"):
            research.start(RefreshInput())
        await research.run(first["id"])
        assert research.overview()["tasks"][0]["status"] == "completed"
        assert research.start(RefreshInput())["status"] == "cached"
        second = research.start(RefreshInput(use_cache=False))
        await research.run(second["id"])
        with pytest.raises(DomainError, match="exhausted"):
            research.start(RefreshInput(use_cache=False))

    asyncio.run(run())
    with closing(service.store.connect()) as db:
        assert db.execute("SELECT count(*) FROM portfolio_articles").fetchone()[0] == 3
    assert research.overview()["allowance"]["remaining_refreshes"] == 0
    assert all(t["calls"] == 0 for t in research.overview()["tasks"])


def test_real_cancel_partial_error_and_link_ssrf_bounds(tmp_path, monkeypatch):
    service = CompanionService(DeskService(SQLiteStore(tmp_path)))
    service.sample("regular", service.state()["setup"]["revision"])
    research = PortfolioResearch(service)
    monkeypatch.setenv("KOSH_RESEARCH_LIVE", "1")

    async def run():
        reached = asyncio.Event()

        async def blocked(record):
            reached.set()
            await asyncio.Future()

        monkeypatch.setattr(research, "fetch", blocked)
        first = research.start(RefreshInput(use_cache=False))
        research.launch(first["id"])
        await reached.wait()
        assert research.cancel(first["id"])
        await research.running[first["id"]]
        assert research.overview()["tasks"][0]["status"] == "cancelled"

        async def partial(record):
            if record["key"] != REGISTRY[0]["key"]:
                raise DomainError("Source unavailable")
            return edition(record, live=True)

        monkeypatch.setattr(research, "fetch", partial)
        task = research.start(RefreshInput(use_cache=False))
        await research.run(task["id"])
        assert research.overview()["tasks"][0]["status"] == "partial"
        assert research.overview()["tasks"][0]["calls"] == 3

    asyncio.run(run())
    for url in [
        "http://127.0.0.1/a",
        "https://www.investor.gov@127.0.0.1/a",
        "https://example.com/a",
        "https://www.sec.gov/a?target=http://localhost",
        "https://www.sec.gov:8080/a",
    ]:
        with pytest.raises(DomainError):
            checked_url(url)


def test_cross_instance_cancel_cannot_be_overwritten_by_replay_completion(tmp_path):
    service = CompanionService(DeskService(SQLiteStore(tmp_path)))
    service.sample("regular", service.state()["setup"]["revision"])
    first, second = PortfolioResearch(service), PortfolioResearch(service)

    async def run():
        task = first.start(RefreshInput())
        worker = asyncio.create_task(first.run(task["id"]))
        await asyncio.sleep(0)
        assert second.cancel(task["id"])
        await worker
        assert first.overview()["tasks"][0]["status"] == "cancelled"

    asyncio.run(run())


def test_historical_research_does_not_leak_later_details(tmp_path):
    client = TestClient(create_app(tmp_path))
    state = sampled(client)
    answer = ask(
        client,
        state,
        as_of="2026-10-30",
        request_id="dated_research_read",
        tool_names=["get_portfolio_research"],
    ).json()
    research = next(t for t in answer["tools"] if t["name"] == "get_portfolio_research")
    assert research["citations"] == []
    assert research["details"]["relevance"] == []


@pytest.mark.parametrize("url", ["https://www.sec.gov:abc/a", "https://www.sec.gov:99999/a"])
def test_malformed_port_is_a_domain_refusal(url):
    with pytest.raises(DomainError):
        checked_url(url)


def test_all_source_errors_and_interrupted_refresh_recover_without_refunding(tmp_path, monkeypatch):
    service = CompanionService(DeskService(SQLiteStore(tmp_path)))
    service.sample("regular", service.state()["setup"]["revision"])
    research = PortfolioResearch(service)
    monkeypatch.setenv("KOSH_RESEARCH_LIVE", "1")

    async def unavailable(record):
        raise DomainError("Source not available")

    monkeypatch.setattr(research, "fetch", unavailable)

    async def run():
        failed = research.start(RefreshInput(use_cache=False))
        await research.run(failed["id"])
        status = research.overview()["tasks"][0]
        assert (
            status["status"] == "error" and status["calls"] == 3 and status["last_success"] is None
        )
        interrupted = research.start(RefreshInput(use_cache=False))
        with service.store.transaction() as db:
            db.execute(
                "UPDATE research_refreshes SET created_at='2020-01-01' WHERE id=?",
                (interrupted["id"],),
            )
        statuses = research.overview()
        assert statuses["tasks"][0]["status"] == "interrupted"
        assert statuses["allowance"]["remaining_refreshes"] == 0
        with pytest.raises(DomainError, match="exhausted"):
            research.start(RefreshInput(use_cache=False))

    asyncio.run(run())


def test_unknown_cash_does_not_create_a_cash_research_exposure(tmp_path):
    from test_companion_product import post, stage

    client = TestClient(create_app(tmp_path))
    staged = stage(
        client,
        [
            {
                "kind": "holding",
                "original_id": "unknown-value",
                "instrument": "ISIN:INE002A01018",
                "quantity": "10",
            }
        ],
    ).json()
    accepted = post(client, f"/sources/{staged['id']}/approve", {"acknowledge_partial": True})
    assert accepted.status_code == 200
    assert accepted.json()["portfolio"]["cash"]["value"] is None
    assert client.get("/api/companion/research").json()["articles"] == []
