import asyncio
import csv
import io

import httpx
import pytest
from kosh.common import DomainError, now
from kosh.companion_contracts import SourceImport
from kosh.companion_service import CompanionService
from kosh.desk import DeskService
from kosh.portfolio_research import Article, PortfolioResearch, RefreshInput, ResearchOverview
from kosh.provider import MarketauxTransport
from kosh.sources import CSV_FIELDS
from kosh.storage import SQLiteStore
from test_news_budget import STORY, reply
from test_news_sources import public_news_profile

ISSUER = "ISIN:INE009A01021"


@pytest.mark.parametrize(
    ("title", "relationship"),
    [
        ("Infosys announces a new contract", "company-subject"),
        ("IT stocks decline as Infosys and peers fall", "sector-context"),
        ("Crude oil weighs on D-Street: Sensex plunges", "market-context"),
        ("Reports mention Infosys in passing", "issuer-mention"),
        ("Infosys, other stocks to watch in the market", "market-context"),
    ],
)
def test_headline_classifies_subject_separately_from_issuer_match(title, relationship):
    from kosh.marketaux import headline_relationship

    assert headline_relationship(ISSUER, title) == relationship


def stored_market_news(service: CompanionService) -> Article:
    article = Article(
        id="a" * 64,
        title="Stock Markets Today: Sensex and Nifty back in red",
        url="https://publisher.example.com/markets",
        publisher="Fixture Publisher",
        published="2026-10-28",
        published_at="2026-10-28T12:00:00+00:00",
        available_at="2026-10-29T12:00:00+00:00",
        fetched_at="2026-10-29T12:00:00+00:00",
        quote="",
        summary="Publisher link",
        why="Issuer match",
        interests=[],
        exposures=[ISSUER],
        mode="issuer-news",
        category="news",
        relationship="direct-issuer",
    )
    with service.store.transaction() as database:
        for item in (
            article,
            article.model_copy(update={"id": "b" * 64, "url": "javascript:alert(1)"}),
        ):
            database.execute(
                "INSERT INTO portfolio_articles VALUES (?, ?)",
                (item.id, item.model_dump_json()),
            )
    return article


def issuer_book(directory):
    service = CompanionService(DeskService(SQLiteStore(directory)))
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
    writer.writeheader()
    writer.writerow(
        {
            "version": "kosh-observation-v1",
            "original_id": "fixture-holding",
            "account_id": "synthetic-only",
            "effective_at": "2026-10-27",
            "kind": "holding",
            "currency": "INR",
            "instrument": ISSUER,
            "quantity": "1",
        }
    )
    source = service.stage(
        SourceImport(
            text=stream.getvalue(),
            source_id="K09 synthesis development fixture",
            account_id="synthetic-only",
            captured_at=now(),
        ),
        sample=False,
    )
    service.approve_source(source["id"], True)
    return service


def test_selected_metadata_stays_in_book_and_never_becomes_an_article_body(tmp_path):
    service = issuer_book(tmp_path / "current")
    article = stored_market_news(service)
    research = PortfolioResearch(service)
    result = research.selected_news_metadata(ISSUER, "2026-10-30", article.id)
    assert result is not None
    assert result.title == article.title
    assert result.publisher == "Fixture Publisher"
    assert result.relationship == "market-context"
    assert research.source_spans(ISSUER, "2026-10-30", article.id) == []
    with pytest.raises(DomainError, match="available"):
        research.selected_news_metadata(ISSUER, "2026-10-28", article.id)
    with pytest.raises(DomainError, match="scope"):
        research.selected_news_metadata("Cash", "2026-10-30", article.id)
    with pytest.raises(DomainError):
        research.selected_news_metadata(ISSUER, "2026-10-30", "b" * 64)
    other = PortfolioResearch(CompanionService(DeskService(SQLiteStore(tmp_path / "other"))))
    with pytest.raises(DomainError, match="scope"):
        other.selected_news_metadata(None, "2026-10-30", article.id)


def test_public_cache_isolation_confirmation_and_book_limits(tmp_path, monkeypatch):
    root = tmp_path / "account"
    public_news_profile(monkeypatch, root)
    first = PortfolioResearch(issuer_book(tmp_path / "first"))
    other = PortfolioResearch(issuer_book(tmp_path / "other"))
    calls = []

    def intercept(request):
        calls.append(request.url.path)
        response = reply(request)
        if request.url.path.endswith("news/all"):
            response = httpx.Response(200, json={"data": [STORY, {"invalid": True}]})
        return response

    def transport(self):
        self.transport = httpx.MockTransport(intercept)
        self.statuses = []

    monkeypatch.setattr(MarketauxTransport, "__init__", transport)
    confirm = RefreshInput(kind="news", instrument=ISSUER, confirm_issuer=True)
    with pytest.raises(DomainError):
        first.start(RefreshInput(kind="news", instrument=ISSUER))
    with pytest.raises(DomainError):
        first.start(RefreshInput(kind="news", confirm_issuer=True))
    assert first.overview()["tasks"] == []
    task = first.start(confirm)
    assert first.start(confirm)["status"] == "pending"
    asyncio.run(first.run(task["id"]))
    view = ResearchOverview.model_validate(first.overview())
    assert view.marketaux.remaining == 6
    assert view.tasks[0].status == "partial" and view.tasks[0].calls == 2
    headline = view.articles[0]
    assert headline.title == STORY["title"] and headline.fetched_at == view.last_news_success
    assert not other.overview()["articles"]
    with pytest.raises(DomainError, match="scope"):
        other.selected_news_metadata(ISSUER, "2026-12-31", headline.id)
    with pytest.raises(DomainError, match="citation"):
        first.selected_news_metadata(ISSUER, "2026-12-31", headline.id)
    task = other.start(confirm)
    asyncio.run(other.run(task["id"]))
    second = ResearchOverview.model_validate(other.overview())
    assert second.articles[0] == headline
    assert second.tasks[0].calls == 0 and second.last_news_success == view.last_news_success
    assert calls == ["/v1/entity/search", "/v1/news/all"]
    assert STORY["title"].encode() not in first.store.path.read_bytes()
    assert b"synthetic-only" not in (root / "ledger.sqlite3").read_bytes()
    monkeypatch.setenv("KOSH_OFFLINE", "1")
    assert not first.overview()["news_configured"]
    assert first.overview()["articles"][0]["title"] == STORY["title"]
    with pytest.raises(DomainError):
        first.start(confirm)
    asyncio.run(first.run(first.start(RefreshInput())["id"]))
    with pytest.raises(DomainError, match="exhausted"):
        first.start(RefreshInput(use_cache=False))


def test_cancel_from_another_instance_stops_unsent_news(tmp_path, monkeypatch):
    public_news_profile(monkeypatch, tmp_path / "account")
    first = PortfolioResearch(issuer_book(tmp_path / "book"))
    second = PortfolioResearch(first.service)
    payload = RefreshInput(kind="news", instrument=ISSUER, confirm_issuer=True)
    task = first.start(payload)

    def revoke(request):
        assert request.url.path.endswith("/entity/search")
        assert second.cancel(task["id"])
        return reply(request)

    def transport(self):
        self.transport = httpx.MockTransport(revoke)
        self.statuses = []

    monkeypatch.setattr(MarketauxTransport, "__init__", transport)
    asyncio.run(first.run(task["id"]))
    view = ResearchOverview.model_validate(first.overview())
    assert view.tasks[0].status == "cancelled"
    assert view.tasks[0].calls == 1 and view.marketaux.remaining == 7
    assert not view.articles
