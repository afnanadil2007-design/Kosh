"""Discovery metadata cannot become publication evidence or private search input."""

import asyncio
import csv
import io
import json

import httpx
import pytest
from kosh.common import DomainError, now
from kosh.companion_contracts import SourceImport
from kosh.companion_service import CompanionService
from kosh.desk import DeskService
from kosh.portfolio_research import PortfolioResearch, RefreshInput
from kosh.provider import GDELTDiscovery, SECSubmissionsFetcher
from kosh.sources import CSV_FIELDS
from kosh.storage import SQLiteStore
from test_news_sources import filings


def test_discovery_contract_only_public_issuer_metadata(monkeypatch):
    real_client = httpx.AsyncClient
    requests = []

    def respond(request):
        requests.append(request)
        assert str(request.url).startswith(GDELTDiscovery.endpoint)
        assert request.url.params["query"] == '"Infosys"'
        assert request.url.params["maxrecords"] == "5"
        assert request.url.params["timespan"] == "24h"
        return httpx.Response(
            200,
            json={
                "articles": [
                    {
                        "title": "Infosys report",
                        "url": "https://www.reuters.com/infosys",
                        "seendate": "20261101T010000Z",
                    },
                    {"title": "Infosys report", "url": "https://www.reuters.com/infosys"},
                    {"title": "Other company", "url": "https://www.reuters.com/other"},
                    {"title": "Infosys secret", "url": "https://169.254.169.254/metadata"},
                    {"title": "Infosys secret", "url": "https://secret@www.reuters.com/x"},
                ]
            },
        )

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real_client(**kw, transport=httpx.MockTransport(respond))
    )
    leads = asyncio.run(GDELTDiscovery().search("Infosys"))
    assert len(leads) == 1 and len(requests) == 1
    assert "published_at" not in leads[0] and "Unverified" in leads[0]["publication_basis"]
    with pytest.raises(DomainError, match="mapping"):
        asyncio.run(GDELTDiscovery().search("private account or holding balance"))
    assert len(requests) == 1


@pytest.fixture
def research(tmp_path):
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
            source_id="Synthetic identity",
            account_id="synthetic-only",
            captured_at=now(),
        ),
        sample=False,
    )
    service.approve_source(batch["id"], True)
    return PortfolioResearch(service)


def test_durable_discovery_separate_from_recent_and_budgeted(research, monkeypatch):
    payload = RefreshInput(kind="discovery", instrument="ISIN:INE009A01021")
    with pytest.raises(DomainError, match="not configured"):
        research.start(payload)
    monkeypatch.setenv("KOSH_GDELT_ENABLED", "1")

    async def search(self, issuer):
        return [
            {
                "url": "https://www.reuters.com/infosys",
                "title": "Infosys report",
                "publisher": "www.reuters.com",
                "discovered_at": "20261101T010000Z",
                "publication_basis": "Unverified",
            }
        ]

    monkeypatch.setattr(GDELTDiscovery, "search", search)

    async def run():
        task = research.start(payload)
        with pytest.raises(DomainError, match="already running"):
            research.start(payload)
        await research.run(task["id"])
        view = research.overview()
        assert view["tasks"][0]["status"] == "completed"
        assert view["tasks"][0]["leads"][0]["title"] == "Infosys report"
        assert view["tasks"][0]["articles"] == []
        assert view["tasks"][0]["calls"] == 1
        assert view["allowance"]["remaining_refreshes"] == 1
        assert not view["last_news_success"]
        assert not any(a["category"] == "news" for a in view["articles"])
        assert research.start(payload)["status"] == "cached"
        # Metadata never enters the answer's evidence bundle.
        assert not research.source_spans("ISIN:INE009A01021", now()[:10])
        json.dumps(view)

    asyncio.run(run())


def test_discovery_failure_finishes_job_preserves_news_and_charges_attempt(research, monkeypatch):
    monkeypatch.setenv("KOSH_GDELT_ENABLED", "1")
    monkeypatch.setenv("KOSH_NEWS_ENABLED", "1")
    monkeypatch.setenv("KOSH_SEC_USER_AGENT", "Kosh test contact@example.invalid")
    searches = []
    message = "News discovery failed; prior evidence remains available."

    async def read(self, cik):
        assert cik == "0001067491"
        return filings()

    async def search(self, issuer):
        searches.append(issuer)
        raise DomainError(message)

    monkeypatch.setattr(SECSubmissionsFetcher, "read", read)
    monkeypatch.setattr(GDELTDiscovery, "search", search)
    payload = RefreshInput(kind="discovery", instrument="ISIN:INE009A01021", use_cache=False)

    async def run():
        news = research.start(RefreshInput(kind="news"))
        await research.run(news["id"])
        before = research.overview()
        assert before["articles"] and before["last_news_success"]
        failed = research.start(payload)
        research.launch(failed["id"])
        await research.running[failed["id"]]
        assert failed["id"] not in research.running
        after = PortfolioResearch(research.service).overview()
        task = next(t for t in after["tasks"] if t["id"] == failed["id"])
        assert task["status"] == "error" and task["calls"] == 1
        assert task["errors"] == [message]
        assert task["articles"] == [] and task["leads"] == []
        assert task["last_success"] is None
        assert after["articles"] == before["articles"]
        assert after["last_news_success"] == before["last_news_success"]
        assert next(t for t in after["tasks"] if t["id"] == news["id"]) == before["tasks"][0]
        assert after["allowance"]["remaining_refreshes"] == 0
        with pytest.raises(DomainError, match="exhausted"):
            research.start(payload)

    asyncio.run(run())
    assert searches == ["Infosys"]


def test_discovery_adapter_wraps_transport_failure_without_private_details(monkeypatch):
    real_client = httpx.AsyncClient
    requests = []

    def fail(request):
        requests.append(request)
        raise httpx.ConnectError("private transport details must not leak", request=request)

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real_client(**kw, transport=httpx.MockTransport(fail))
    )
    with pytest.raises(DomainError) as failure:
        asyncio.run(GDELTDiscovery().search("Infosys"))
    assert str(failure.value) == "News discovery failed; prior evidence remains available."
    assert len(requests) == 1
    assert requests[0].url.params["query"] == '"Infosys"'
