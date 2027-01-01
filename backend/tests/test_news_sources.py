import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from kosh.common import DomainError
from kosh.news_sources import filing_editions, news_window
from kosh.provider import MarketauxTransport, SECSubmissionsFetcher


def test_recent_is_publication_time_inclusive_24h_not_fetch_time():
    instant = datetime(2026, 10, 31, 12, tzinfo=UTC)
    assert news_window("2026-10-30T17:30:00+05:30", instant) == "recent"
    assert news_window("2026-10-30T11:59:59Z", instant) == "earlier"
    assert news_window("2026-10-31T12:00:01Z", instant) == "future"
    for missing in [None, "", "2026-10-31", "2026-10-31T12:00:00", "bad"]:
        assert news_window(missing, instant) == "unknown-time"


def filings():
    return {
        "cik": "1067491",
        "filings": {
            "recent": {
                "accessionNumber": ["0001193125-26-270520"],
                "primaryDocument": ["infy-20260331.htm"],
                "form": ["20-F"],
                "filingDate": ["2026-06-15"],
                "acceptanceDateTime": ["2026-06-15T12:30:00Z"],
            }
        },
    }


def test_verified_issuer_identity_canonical_link_and_missing_future_time_policy():
    data = filings()
    rows, rejected = filing_editions(data, "ISIN:INE009A01021")
    assert rejected == 0 and rows[0]["relationship"] == "direct-issuer"
    assert (
        rows[0]["url"]
        == "https://www.sec.gov/Archives/edgar/data/1067491/000119312526270520/infy-20260331.htm"
    )
    data["filings"]["recent"]["primaryDocument"][0] = "../../private.htm"
    assert filing_editions(data, "ISIN:INE009A01021") == ([], 1)
    data = filings()
    data["filings"]["recent"]["acceptanceDateTime"] = []
    assert filing_editions(data, "ISIN:INE009A01021")[0][0]["published_at"] is None
    data["filings"]["recent"]["acceptanceDateTime"] = [
        (datetime.now(UTC) + timedelta(days=1)).isoformat()
    ]
    assert filing_editions(data, "ISIN:INE009A01021") == ([], 1)
    data["cik"] = "320193"
    with pytest.raises(DomainError, match="issuer differs"):
        filing_editions(data, "ISIN:INE009A01021")


def test_runtime_news_fixed_destination_no_private_context_and_refused_redirect(monkeypatch):
    monkeypatch.setenv("KOSH_NEWS_ENABLED", "1")
    monkeypatch.setenv("KOSH_SEC_USER_AGENT", "Kosh test contact@example.invalid")
    real = httpx.AsyncClient
    requests = []

    def handler(request):
        requests.append(request)
        assert str(request.url) == "https://data.sec.gov/submissions/CIK0001067491.json"
        assert "authorization" not in request.headers
        return httpx.Response(302, headers={"Location": "http://127.0.0.1/private"})

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real(**{**kw, "transport": httpx.MockTransport(handler)})
    )
    with pytest.raises(DomainError, match="not a no-news"):
        asyncio.run(SECSubmissionsFetcher().read("0001067491"))
    assert len(requests) == 1
    with pytest.raises(DomainError, match="outside"):
        asyncio.run(SECSubmissionsFetcher().read("http://127.0.0.1"))


def test_issuer_news_lifecycle_and_separate_educational_category(tmp_path, monkeypatch):
    import csv
    import io

    from kosh.common import now
    from kosh.companion_contracts import SourceImport
    from kosh.companion_service import CompanionService
    from kosh.desk import DeskService
    from kosh.portfolio_research import PortfolioResearch, RefreshInput
    from kosh.sources import CSV_FIELDS
    from kosh.storage import SQLiteStore

    service = CompanionService(DeskService(SQLiteStore(tmp_path)))
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
    writer.writeheader()
    writer.writerow(
        {
            "version": "kosh-observation-v1",
            "original_id": "test-holding",
            "account_id": "synthetic-only",
            "effective_at": "2026-10-27",
            "kind": "holding",
            "currency": "INR",
            "instrument": "ISIN:INE009A01021",
            "quantity": "1",
        }
    )
    batch = service.stage(
        SourceImport(
            text=stream.getvalue(),
            source_id="Synthetic identity test",
            account_id="synthetic-only",
            captured_at=now(),
        ),
        sample=False,
    )
    service.approve_source(batch["id"], True)
    research = PortfolioResearch(service)
    monkeypatch.setenv("KOSH_NEWS_ENABLED", "0")
    monkeypatch.setenv("KOSH_MARKETAUX_API_TOKEN", "synthetic-token")
    assert research.overview()["news_provider"] is None
    assert research.overview()["news_coverage"] == "Live issuer news is disabled."
    with pytest.raises(DomainError, match="issuer news is disabled"):
        research.start(RefreshInput(kind="news"))
    monkeypatch.setenv("KOSH_NEWS_ENABLED", "1")
    monkeypatch.delenv("KOSH_MARKETAUX_API_TOKEN", raising=False)
    monkeypatch.delenv("KOSH_SEC_USER_AGENT", raising=False)
    assert research.overview()["news_provider"] is None
    assert "server-side Marketaux token" in research.overview()["news_coverage"]
    with pytest.raises(DomainError, match="server-side Marketaux token"):
        research.start(RefreshInput(kind="news"))
    monkeypatch.setenv("KOSH_SEC_USER_AGENT", "Kosh test contact@example.invalid")

    async def read(self, cik):
        return filings()

    monkeypatch.setattr(SECSubmissionsFetcher, "read", read)

    async def run():
        task = research.start(RefreshInput(kind="news"))
        await research.run(task["id"])
        data = research.overview()
        assert data["news_provider"] == "sec"
        assert data["tasks"][0]["status"] == "completed"
        assert data["tasks"][0]["calls"] == 1
        assert data["last_news_success"] is not None
        assert research.start(RefreshInput(kind="news"))["status"] == "cached"
        assert data["articles"][0]["category"] == "news"
        assert data["articles"][0]["window"] == "earlier"
        assert data["articles"][0]["exposures"] == ["ISIN:INE009A01021"]
        assert len(research.source_spans(None, now()[:10])) == 1
        assert not research.source_spans(None, "2026-10-30")
        assert not research.overview("Cash")["supported_instruments"]
        assert research.overview("Cash")["last_news_success"] is None

        monkeypatch.setenv("KOSH_NEWS_ENABLED", "0")
        assert research.overview()["news_provider"] is None
        assert research.overview()["articles"][0]["mode"] == "issuer-news"

    asyncio.run(run())


def public_news_profile(monkeypatch, directory, **overrides):
    directory.mkdir(mode=0o700)
    instant = datetime.now(UTC)
    proof = {
        "issuer": "ISIN:INE009A01021",
        "plan": "free-no-billing",
        "endpoints": ["entity/search", "news/all"],
        "rights": "private-attributed-display-and-cache",
        "exclusive_use": True,
        "retention_seconds": 7200,
        "daily_limit": 25,
        "remaining": 8,
        "verified_at": (instant - timedelta(minutes=1)).isoformat(),
        "reset_at": (instant + timedelta(hours=23)).isoformat(),
        "expires_at": (instant + timedelta(hours=20)).isoformat(),
        "authorized_refreshes": 1,
        **overrides,
    }
    for name, value in [("account.json", json.dumps(proof)), ("token", "synthetic-token")]:
        path = directory / name
        path.touch(mode=0o600)
        path.write_text(value)
    monkeypatch.setenv("KOSH_MARKETAUX_PROFILE", str(directory))
    monkeypatch.delenv("KOSH_MARKETAUX_API_TOKEN", raising=False)
    monkeypatch.delenv("KOSH_OFFLINE", raising=False)
    monkeypatch.setenv("KOSH_NEWS_ENABLED", "1")
    return proof


def test_marketaux_matches_the_public_listing_and_rejects_bad_links(monkeypatch, tmp_path):
    from kosh.marketaux import Marketaux

    public_news_profile(monkeypatch, tmp_path / "account")
    listing = {
        "name": "Infosys Limited",
        "symbol": "INFY.NS",
        "country": "in",
        "exchange": "NSE",
        "type": "equity",
    }
    bse = {**listing, "symbol": "INFY.BO", "exchange": "BSE"}
    calls = []

    async def reply(request):
        assert request.url.host == "api.marketaux.com"
        assert request.url.params["api_token"] == "synthetic-token"
        calls.append(request.url.path)
        if request.url.path.endswith("/entity/search"):
            assert request.url.params["symbols"] == "INFY.NS,INFY.BO"
            return httpx.Response(200, json={"data": [{**listing, "country": "us"}, listing, bse]})
        assert request.url.params["symbols"] == "INFY.BO,INFY.NS"
        assert request.url.params["filter_entities"] == "true"
        article = {
            "uuid": "sample-article",
            "title": "Fictional Infosys headline",
            "url": "https://publisher.example.com/news/item?tracking=removed",
            "source": "Fictional Publisher",
            "published_at": "2026-06-15T12:30:00Z",
            "entities": [{**bse, "exchange": "XBOM"}],
        }
        return httpx.Response(
            200,
            json={
                "data": [
                    article,
                    {**article, "url": "https://127.0.0.1/unsafe"},
                    {**article, "entities": [{**bse, "name": "Another Issuer"}]},
                ]
            },
        )

    async def check():
        client = Marketaux(MarketauxTransport(httpx.MockTransport(reply)))
        issuer = "ISIN:INE009A01021"
        items, rejected = await client.refresh(issuer, confirmed=True)
        assert rejected == 2
        assert len(items) == 1
        assert items[0]["url"] == "https://publisher.example.com/news/item"
        assert items[0]["quote"] == ""
        assert calls == ["/v1/entity/search", "/v1/news/all"]

    asyncio.run(check())


def test_marketaux_quota_and_redirect_never_echo_token(monkeypatch, tmp_path):
    from kosh.marketaux import Marketaux

    for status, message in [
        (401, "access denied"),
        (402, "quota exhausted"),
        (429, "rate limit reached"),
        (302, "unavailable"),
    ]:
        public_news_profile(monkeypatch, tmp_path / str(status))

        async def reply(request, code=status):
            return httpx.Response(code, headers={"Location": "https://unrelated.example.com/"})

        with pytest.raises(DomainError, match=message) as error:
            asyncio.run(
                Marketaux(MarketauxTransport(httpx.MockTransport(reply))).refresh(
                    "ISIN:INE009A01021", confirmed=True
                )
            )
        assert "synthetic-token" not in str(error.value)


def test_marketaux_requires_reviewed_identity_and_rejects_conflicting_exchange():
    from kosh.marketaux import verified_listings

    ordinary = {
        "name": "Infosys Limited",
        "symbol": "INFY.NS",
        "exchange": "XNSE",
        "country": "in",
        "type": "equity",
    }
    instrument = "ISIN:INE009A01021"
    assert not verified_listings(instrument, [])
    assert not verified_listings(
        instrument,
        [
            {**ordinary, "symbol": "INFY", "exchange": None},
            {**ordinary, "symbol": "INFY", "exchange": "NSE"},
            {**ordinary, "symbol": "INFY.OTHER"},
            {**ordinary, "symbol": "INFY.BO", "exchange": "NSE"},
            {**ordinary, "exchange": "NYSE"},
            {**ordinary, "exchange": ""},
            {**ordinary, "name": "Some Other Issuer", "exchange": None},
            {**ordinary, "country": "us", "exchange": None},
            {**ordinary, "country": None, "exchange": None},
            {**ordinary, "type": "index", "exchange": None},
            {**ordinary, "type": None},
            {**ordinary, "exchange": None},
        ],
    )
    assert verified_listings(instrument, [ordinary]) == {"INFY.NS": "NSE"}


def test_marketaux_disabled_even_with_token(monkeypatch):
    from kosh.marketaux import Marketaux

    monkeypatch.setenv("KOSH_NEWS_ENABLED", "0")
    monkeypatch.setenv("KOSH_MARKETAUX_API_TOKEN", "synthetic-token")

    async def reply(request):
        pytest.fail("Disabled news must not make an outbound request")

    with pytest.raises(DomainError, match="disabled"):
        asyncio.run(
            Marketaux(MarketauxTransport(httpx.MockTransport(reply))).refresh(
                "ISIN:INE009A01021", confirmed=True
            )
        )
