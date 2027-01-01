"""One status for the AI and news connections, with fictional keys and no network."""

import asyncio
import contextlib
import json
import os
import sqlite3
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from kosh import connections
from kosh.common import DomainError
from kosh.companion_service import CompanionService
from kosh.desk import DeskService
from kosh.main import create_app
from kosh.news_budget import ISSUER
from kosh.portfolio_research import PortfolioResearch, RefreshInput
from kosh.provider import MarketauxTransport
from kosh.storage import SQLiteStore
from test_news_budget import STORY, reply
from test_news_sources import public_news_profile

HEADERS = {"X-Kosh-Local": "1"}
SECRET = "synthetic-test-secret"
URL = "/api/companion/connections"


@pytest.fixture(autouse=True)
def plain(monkeypatch):
    for name in (
        "GROQ_API_KEY",
        "KOSH_OFFLINE",
        "KOSH_OLLAMA_ENABLED",
        "KOSH_FREE_MODEL_ENABLED",
        "KOSH_FREE_MODEL_PLAN",
        "KOSH_FREE_MODEL_CONSENT",
        "KOSH_SEC_USER_AGENT",
    ):
        monkeypatch.delenv(name, raising=False)
    # Set, then removed, so the test's own changes are undone afterwards.
    for name in ("KOSH_MARKETAUX_PROFILE", "KOSH_NEWS_ENABLED"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


@pytest.fixture
def ai_profile(tmp_path):
    folder = tmp_path / "ai"
    folder.mkdir(mode=0o700)
    connections.write_private(folder / "free.env", f"GROQ_API_KEY={SECRET}\n")
    connections.save(connections.Saved(ai_profile=str(folder)))
    return folder


def app(directory):
    return TestClient(create_app(directory), headers=HEADERS)


def sample(directory):
    service = CompanionService(DeskService(SQLiteStore(directory)))
    service.sample("regular", 0)
    return service


# AI --------------------------------------------------------------------------


def test_nothing_set_up_is_said_plainly(tmp_path):
    found = app(tmp_path / "book").get(URL).json()
    assert found["ai"]["state"] == found["news"]["state"] == "not_configured"
    assert found["mode"] is None


def test_a_stored_key_is_reported_but_never_as_connected(tmp_path, ai_profile):
    ledger = ai_profile / ".iq-quota/account.sqlite3"
    ledger.parent.mkdir(mode=0o700)
    with sqlite3.connect(ledger) as db:
        db.execute("CREATE TABLE charges(at REAL)")
        db.execute("INSERT INTO charges VALUES(1767000000)")
    before = ledger.read_bytes()
    client = app(tmp_path / "book")
    answer = client.get(URL)
    assert answer.json()["ai"]["state"] == "needs_approval"
    assert answer.json()["ai"]["last_used_at"].startswith("2025-12-29")
    status = client.get("/api/companion/model-status").json()
    assert status["connection"] == answer.json()["ai"]
    assert status["available"] is False
    assert SECRET not in answer.text and str(tmp_path) not in answer.text
    assert "GROQ_API_KEY" not in os.environ and ledger.read_bytes() == before


@pytest.mark.parametrize("problem", ["missing", "readable by others", "empty"])
def test_an_unusable_key_file_is_named_as_the_problem(tmp_path, ai_profile, problem):
    key = ai_profile / "free.env"
    if problem == "missing":
        key.unlink()
    elif problem == "empty":
        key.write_text("GROQ_API_KEY=\n")
    else:
        key.chmod(0o644)
    assert app(tmp_path / "book").get(URL).json()["ai"]["state"] == "missing_key"


@pytest.mark.parametrize(
    ("status", "state"),
    [
        ("ready", "on"),
        ("invalid_key", "invalid_key"),
        ("model_not_allowed", "model_unavailable"),
        ("quota_exhausted", "limited"),
        ("provider_timeout", "unreachable"),
        ("provider_error", "unreachable"),
        ("generation_disabled", "blocked"),
    ],
)
def test_an_approved_session_reports_what_happened(ai_profile, status, state):
    later = time.time() + 600
    assert connections.ai(status, session=True, scoped=True, ends=later).state == state


def test_a_refused_key_asks_for_a_new_one(ai_profile):
    refused = connections.ai("invalid_key", session=True, scoped=True, ends=time.time() + 600)
    assert refused.next_step and "working key" in refused.next_step
    assert "already stored" not in refused.next_step


def test_an_ended_session_and_another_book_never_read_as_on(ai_profile):
    assert connections.ai("ready", session=True, scoped=True, ends=1).state == "ended"
    later = time.time() + 600
    assert connections.ai("ready", session=True, scoped=False, ends=later).state == "blocked"


def test_starting_offline_wins_over_everything_stored(tmp_path, ai_profile, monkeypatch):
    monkeypatch.setenv("KOSH_OFFLINE", "1")
    found = app(tmp_path / "book").get(URL).json()
    assert found["ai"]["state"] == found["news"]["state"] == "offline"


def test_choices_survive_a_restart_and_a_new_book(tmp_path, ai_profile):
    client = app(tmp_path / "first")
    assert client.post(URL, json={"mode": "local"}).json()["ai"]["state"] == "local_only"
    place = connections.place()
    assert place.stat().st_mode & 0o777 == 0o600
    assert not list(place.parent.glob(".*"))
    again = app(tmp_path / "second")
    assert again.get(URL).json()["mode"] == "local"
    assert again.post(URL, json={"mode": "auto"}).json()["ai"]["state"] == "needs_approval"
    assert connections.load().ai_profile == str(ai_profile)


@pytest.mark.parametrize("damage", ["not json", '{"version": 2}', "readable by others"])
def test_a_damaged_choice_never_becomes_permission(tmp_path, ai_profile, damage):
    if damage == "readable by others":
        connections.place().chmod(0o644)
    else:
        connections.place().write_text(damage)
    assert connections.keeps_local() and not connections.load().news


def test_local_only_is_enforced_by_the_server(tmp_path, monkeypatch, mock_groq):
    from kosh.provider_config import GROQ_POLICY

    def never(request):
        raise AssertionError("Nothing may be sent in Local only")

    mock_groq(never)
    for name, value in GROQ_POLICY.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("GROQ_API_KEY", SECRET)
    connections.save(connections.Saved(mode="local"))
    sample(tmp_path / "book")
    client = app(tmp_path / "book")
    book = client.get("/api/companion").json()
    answer = client.post(
        "/api/companion/ask",
        json={
            "book_id": book["setup"]["book_id"],
            "request_id": "local-only-1",
            "question": "Tell me something thoughtful about patience",
            "as_of": book["as_of"],
            "use_model": True,
            "consent": True,
            "confirm_synthetic_cloud_context": True,
        },
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["mode"] != "model"


def test_a_book_never_holds_or_resets_a_connection(tmp_path, ai_profile):
    app(tmp_path / "book").post(URL, json={"mode": "auto", "news": False})
    kept = connections.place().read_bytes()
    book = tmp_path / "book/kosh.sqlite3"
    assert SECRET.encode() not in book.read_bytes()
    book.unlink()
    app(tmp_path / "book").get("/api/companion")
    assert connections.place().read_bytes() == kept


# News ------------------------------------------------------------------------


@pytest.fixture
def news_folder(tmp_path):
    folder = tmp_path / "news"
    folder.mkdir(mode=0o700)
    connections.write_private(folder / "token", "synthetic-token")
    connections.save(connections.Saved(news_profile=str(folder)))
    connections.start()
    return folder


AGREED = {"free_plan": True, "only_kosh_uses_it": True, "terms_allow_private_display": True}


def allow_news():
    connections.allow_news(connections.NewsPermission.model_validate(AGREED))


def test_news_is_allowed_once_and_stays_allowed(tmp_path, news_folder):
    client = app(tmp_path / "book")
    before = client.get(URL).json()["news"]
    assert (before["state"], before["permission"]) == ("needs_approval", "needed")
    refused = client.post(f"{URL}/allow-news", json=AGREED | {"free_plan": False})
    assert refused.status_code == 422 and not (news_folder / "permission.json").exists()
    found = client.post(f"{URL}/allow-news", json=AGREED).json()
    assert found["news"]["state"] == "ready" and found["ai"]["state"] == "not_configured"
    assert "synthetic-token" not in json.dumps(found)
    kept = (news_folder / "permission.json").read_text()
    assert "synthetic-token" not in kept
    assert (news_folder / "permission.json").stat().st_mode & 0o777 == 0o600
    off = client.post(URL, json={"news": False}).json()["news"]
    assert (off["state"], off["permission"]) == ("off", "given")
    assert client.post(URL, json={"news": True}).json()["news"]["state"] == "ready"
    # Another book, as after a reset or a restart.
    assert app(tmp_path / "another").get(URL).json()["news"]["state"] == "ready"
    gone = client.post(f"{URL}/withdraw", json={"which": "news"}).json()["news"]
    assert gone["state"] == "needs_approval" and (news_folder / "token").exists()


def test_a_replaced_token_needs_a_new_permission(news_folder):
    allow_news()
    assert connections.news_connection().state == "ready"
    connections.write_private(news_folder / "token", "another-token")
    assert connections.news_connection().state == "needs_approval"


def test_news_turned_off_counts_in_every_running_copy(news_folder):
    from kosh.news_budget import news_enabled

    allow_news()
    assert news_enabled()
    # Another process saved the choice. This one's own setting still says on.
    connections.save(connections.load().model_copy(update={"news": False}))
    assert os.environ["KOSH_NEWS_ENABLED"] == "1" and not news_enabled()


def test_start_up_respects_the_owner_and_the_operator(news_folder, monkeypatch):
    assert os.environ["KOSH_NEWS_ENABLED"] == "1"
    monkeypatch.setenv("KOSH_NEWS_ENABLED", "0")
    connections.start()
    assert os.environ["KOSH_NEWS_ENABLED"] == "0"
    assert connections.news_connection().state == "off"
    monkeypatch.delenv("KOSH_NEWS_ENABLED")
    connections.save(connections.load().model_copy(update={"news": False}))
    connections.start()
    assert os.environ["KOSH_NEWS_ENABLED"] == "0"


def transport(monkeypatch, handler):
    def mocked(self):
        self.transport = httpx.MockTransport(handler)
        self.statuses = []

    monkeypatch.setattr(MarketauxTransport, "__init__", mocked)


def look(research, **choice):
    async def run():
        task = research.start(
            RefreshInput(kind="news", instrument=ISSUER, confirm_issuer=True, **choice)
        )
        if task["status"] == "refreshing":
            await research.run(task["id"])
        return task

    return asyncio.run(run())


def test_a_public_company_can_be_read_without_touching_the_fictional_book(
    tmp_path, news_folder, monkeypatch
):
    sent = []

    def handler(request):
        sent.append(request.url)
        recent = STORY | {"published_at": datetime.now(UTC).isoformat()}
        answer = reply(request)
        return (
            answer
            if request.url.path.endswith("/search")
            else httpx.Response(200, json={"data": [recent]})
        )

    transport(monkeypatch, handler)
    service = sample(tmp_path / "book")
    research = PortfolioResearch(service)
    allow_news()
    before = research.overview()
    assert before["public_company"]["articles"] == [] and not before["supported_instruments"]
    assert not sent, "opening the page never asks the provider"
    with pytest.raises(DomainError, match="verified issuer news mapping"):
        research.start(RefreshInput(kind="news", confirm_issuer=True))
    with pytest.raises(DomainError, match="Confirm"):
        research.start(RefreshInput(kind="news", instrument=ISSUER))

    look(research)
    after = research.overview()
    [found] = after["public_company"]["articles"]
    assert "Infosys" in found.title and len(sent) == 2
    assert all(item["category"] != "news" for item in after["articles"])
    assert "KOSH-EQUITY" not in str(sent) and "180000" not in str(sent)

    # The same check again within fifteen minutes uses the saved reply.
    look(research)
    assert len(sent) == 2
    # Turned off, the saved headlines stay but nothing can be sent.
    monkeypatch.setenv("KOSH_NEWS_ENABLED", "0")
    assert research.overview()["public_company"]["articles"]


def test_checks_go_on_the_next_day_and_keep_to_a_daily_limit(tmp_path, news_folder, monkeypatch):
    from kosh import news_budget, permission

    noon = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
    clock = [noon.timestamp()]
    monkeypatch.setattr(news_budget, "time", lambda: clock[0])
    monkeypatch.setattr(permission, "datetime", at_noon(noon))
    sent = []

    def handler(request):
        sent.append(request.url.path)
        return reply(request) if "search" in request.url.path else httpx.Response(200, json=NONE)

    transport(monkeypatch, handler)
    allow_news()
    budget = lambda: news_budget.NewsBudget()  # noqa: E731
    assert budget().proof.daily_limit == news_budget.DAILY == 12
    research = PortfolioResearch(sample(tmp_path / "book"))
    for _ in range(14):
        with contextlib.suppress(DomainError):
            look(research)
        clock[0] += 901
    assert len(sent) <= news_budget.DAILY
    used = len(sent)
    clock[0] = (noon + timedelta(days=1)).timestamp()
    assert connections.news_connection().state == "ready", "the next day needs no new permission"
    with contextlib.suppress(DomainError):
        look(PortfolioResearch(sample(tmp_path / "next")))
    assert len(sent) > used


NONE = {"data": []}


def at_noon(noon):
    class Noon(datetime):
        @classmethod
        def now(cls, tz=None):
            return noon - timedelta(minutes=1)

    return Noon


def test_a_refused_token_stays_refused_the_next_day_until_allowed_again(
    tmp_path, news_folder, monkeypatch
):
    from kosh import news_budget

    ahead = [0]
    monkeypatch.setattr(news_budget, "time", lambda: time.time() + ahead[0])
    transport(monkeypatch, lambda request: httpx.Response(401))
    allow_news()
    look(PortfolioResearch(sample(tmp_path / "book")))
    ahead[0] = 86400
    found = connections.news_connection()
    assert (found.state, found.permission) == ("invalid_key", "needed")
    ahead[0] = 0
    allow_news()
    assert connections.news_connection().state == "ready"


@pytest.mark.parametrize(
    ("response", "state"),
    [
        (httpx.Response(401), "invalid_key"),
        (httpx.Response(403), "invalid_key"),
        (httpx.Response(429, headers={"retry-after": "600"}), "limited"),
        (httpx.Response(503), "limited"),
    ],
)
def test_a_refused_check_is_named_and_not_repeated(
    tmp_path, news_folder, monkeypatch, response, state
):
    sent = []

    def handler(request):
        sent.append(request.url.path)
        return response

    transport(monkeypatch, handler)
    research = PortfolioResearch(sample(tmp_path / "book"))
    allow_news()
    look(research)
    assert len(sent) == 1
    assert connections.news_connection().state == state


def test_a_book_that_holds_the_company_has_no_separate_list(tmp_path, monkeypatch):
    public_news_profile(monkeypatch, tmp_path / "news")
    service = CompanionService(DeskService(SQLiteStore(tmp_path / "book")))
    service.sample("combined", 0, example_plan=False, open_overview=True)
    assert PortfolioResearch(service).overview()["public_company"] is None
