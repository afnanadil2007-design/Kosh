"""Fictional Marketaux Free proof and in-process transport only."""

import asyncio
import json
from datetime import UTC, datetime

import httpx
import pytest
from kosh import news_budget as budget
from kosh.common import DomainError
from kosh.marketaux import Marketaux, marketaux_view
from kosh.provider import MarketauxTransport
from test_news_sources import public_news_profile

ISSUER = budget.ISSUER
LISTING = {
    "name": "Infosys Limited",
    "symbol": "INFY.NS",
    "country": "in",
    "exchange": "NSE",
    "type": "equity",
}
STORY = {
    "uuid": "fixture",
    "title": "Infosys announces a fictional project",
    "source": "Fictional Publisher",
    "url": "https://publisher.example.com/news",
    "published_at": "2026-10-28T12:00:00Z",
    "entities": [LISTING],
}


def reply(request):
    assert set(request.url.params) <= {
        "symbols",
        "countries",
        "filter_entities",
        "limit",
        "api_token",
    }
    assert request.url.params["symbols"] in {"INFY.NS,INFY.BO", "INFY.NS"}
    return httpx.Response(
        200, json={"data": [LISTING if request.url.path.endswith("/search") else STORY]}
    )


def client(handler=reply):
    return Marketaux(MarketauxTransport(httpx.MockTransport(handler)))


def refresh(handler=reply, **options):
    return asyncio.run(client(handler).refresh(ISSUER, confirmed=True, **options))


@pytest.fixture
def profile(monkeypatch, tmp_path):
    root = tmp_path / "account"
    proof = public_news_profile(monkeypatch, root, authorized_refreshes=6)
    clock = [datetime.now(UTC).timestamp()]
    monkeypatch.setattr(budget, "time", lambda: clock[0])
    return root, proof, clock


@pytest.mark.parametrize(
    "changes",
    [
        {"remaining": None},
        {"remaining": 1},
        {"remaining": True},
        {"endpoints": ["news/all"]},
        {"exclusive_use": False},
        {"rights": "unknown"},
        {"reset_at": "not known"},
        {"expires_at": "2000-01-01T00:00:00Z"},
        {"plan": "paid"},
        {"issuer": "unknown"},
    ],
)
def test_invalid_or_insufficient_proof_never_dispatches(profile, changes):
    root, proof, _ = profile
    (root / "account.json").write_text(json.dumps({**proof, **changes}))
    with pytest.raises(DomainError):
        refresh(lambda _: pytest.fail("invalid proof sent a request"))
    assert not marketaux_view()[0].can_refresh


def test_no_consent_offline_missing_or_insecure_token_and_debug_never_dispatch(
    profile, monkeypatch, caplog
):
    root, _, _ = profile
    blocked = client(lambda _: pytest.fail("unexpected dispatch"))
    with pytest.raises(DomainError):
        asyncio.run(blocked.refresh(ISSUER))
    with pytest.raises(DomainError):
        asyncio.run(blocked.refresh("Cash", confirmed=True))
    monkeypatch.setenv("KOSH_OFFLINE", "1")
    with pytest.raises(DomainError):
        asyncio.run(blocked.refresh(ISSUER, confirmed=True))
    monkeypatch.delenv("KOSH_OFFLINE")
    with caplog.at_level("DEBUG", logger="httpcore"):
        with pytest.raises(DomainError, match="wire logging"):
            asyncio.run(blocked.refresh(ISSUER, confirmed=True))
    token = root / "token"
    token.chmod(0o644)
    with pytest.raises(DomainError):
        asyncio.run(blocked.refresh(ISSUER, confirmed=True))
    token.rename(root / "elsewhere")
    monkeypatch.setenv("KOSH_MARKETAUX_API_TOKEN", "synthetic-token")
    with pytest.raises(DomainError):
        asyncio.run(blocked.refresh(ISSUER, confirmed=True))
    token.symlink_to(root / "elsewhere")
    with pytest.raises(DomainError):
        asyncio.run(blocked.refresh(ISSUER, confirmed=True))
    assert "synthetic-token" not in caplog.text


def test_single_reservation_cache_restart_recheck_and_verified_reset(profile):
    root, proof, clock = profile

    async def simultaneous():
        pending, release = asyncio.Event(), asyncio.Event()

        async def hold(request):
            pending.set()
            await release.wait()
            return reply(request)

        first = asyncio.create_task(client(hold).refresh(ISSUER, confirmed=True))
        await pending.wait()
        assert marketaux_view()[0].remaining == 6
        with pytest.raises(DomainError, match="busy"):
            await client().refresh(ISSUER, confirmed=True)
        release.set()
        await first

    asyncio.run(simultaneous())
    saved = marketaux_view()[1][0]
    assert refresh(lambda _: pytest.fail("duplicate call"))[0][0]["title"] == STORY["title"]
    assert marketaux_view()[1][0].fetched_at == saved.fetched_at
    clock[0] += 901
    (root / "token").write_text("rotated-synthetic")
    refresh()
    assert marketaux_view()[0].remaining == 5
    clock[0] += 7201
    assert not marketaux_view()[1]
    assert STORY["title"].encode() not in (root / "ledger.sqlite3").read_bytes()
    changed = {**proof, "remaining": 25, "reset_at": budget.utc(clock[0] + 86400)}
    (root / "account.json").write_text(json.dumps(changed))
    with pytest.raises(DomainError):
        refresh()
    clock[0] += 86400
    with pytest.raises(DomainError):
        refresh()
    changed.update(
        verified_at=budget.utc(clock[0]),
        reset_at=budget.utc(clock[0] + 86400),
        expires_at=budget.utc(clock[0] + 3600),
    )
    (root / "account.json").write_text(json.dumps(changed))
    refresh()
    assert marketaux_view()[0].remaining == 23


def test_downward_reconciliation_revocation_and_ambiguous_network_charge(profile, monkeypatch):
    def revoke(request):
        monkeypatch.setenv("KOSH_OFFLINE", "1")
        return httpx.Response(200, json={"data": [LISTING]}, headers={"x-ratelimit-remaining": "4"})

    with pytest.raises(DomainError):
        refresh(revoke)
    assert marketaux_view()[0].remaining == 4
    monkeypatch.delenv("KOSH_OFFLINE")

    def timeout(request):
        raise httpx.ReadTimeout(str(request.url))

    with pytest.raises(DomainError) as exc:
        refresh(timeout)
    assert "synthetic-token" not in str(exc.value)
    assert marketaux_view()[0].remaining == 3

    def empty(request):
        return httpx.Response(200, json={"data": []}, headers={"x-ratelimit-remaining": "0"})

    assert refresh(empty) == ([], 0)
    assert marketaux_view()[0].remaining == 0


def test_rate_limit_auth_and_stale_preservation(profile):
    _, _, clock = profile
    refresh()
    first = marketaux_view()[1][0]
    clock[0] += 1000
    with pytest.raises(DomainError, match="rate limit"):
        refresh(lambda _: httpx.Response(429, headers={"Retry-After": "120"}))
    status, snapshots = marketaux_view()
    assert status.next_eligible_at == budget.utc(clock[0] + 120)
    assert snapshots == [first]
    with pytest.raises(DomainError):
        refresh(lambda _: pytest.fail("ignored retry delay"))
    clock[0] += 121
    with pytest.raises(DomainError, match="access denied"):
        refresh(lambda _: httpx.Response(401))
    with pytest.raises(DomainError, match="access denied"):
        refresh(lambda _: pytest.fail("retried authentication"))


def test_scheduled_requires_independent_authorization_interval_and_manual_headroom(profile):
    root, proof, clock = profile
    with pytest.raises(DomainError):
        refresh(scheduled=True)
    proof.update(allow_schedule=True, authorized_refreshes=2)
    (root / "account.json").write_text(json.dumps(proof))
    refresh(scheduled=True)
    clock[0] += 1800
    with pytest.raises(DomainError):
        refresh(scheduled=True)
    clock[0] += 21600
    with pytest.raises(DomainError):
        refresh(scheduled=True)
    refresh()
    assert marketaux_view()[0].remaining == 4
    assert not marketaux_view()[0].can_refresh


def test_bad_rows_deduplicated_and_never_rendered_or_followed(profile):
    instant = datetime.now(UTC)
    for field, invalid in [
        ("published_at", "bad"),
        ("published_at", "0001-01-01T00:00:00+14:00"),
        ("url", "https://127.0.0.1/x"),
        ("url", "https://localhost/"),
        ("title", "<script>Infosys</script>"),
        ("title", "No company here"),
        ("entities", [{**LISTING, "exchange": "BSE"}]),
    ]:
        articles, rejected = Marketaux._editions(
            ISSUER,
            {"INFY.NS": "NSE"},
            [STORY, {**STORY, field: invalid}, {**STORY, "uuid": "duplicate"}],
            instant,
        )
        assert len(articles) == rejected == 1
    with pytest.raises(DomainError) as exc:
        refresh(lambda _: httpx.Response(200, json={"data": [{"name": "synthetic-token"}]}))
    assert "synthetic-token" not in str(exc.value)


def test_expiry_removes_permitted_metadata_and_stops_on_renewal_boundary(profile):
    root, proof, clock = profile
    proof["expires_at"] = budget.utc(clock[0] + 60)
    (root / "account.json").write_text(json.dumps(proof))
    refresh()
    assert marketaux_view()[1]
    clock[0] += 61
    status, cached = marketaux_view()
    assert not cached and not status.can_refresh
    assert STORY["title"].encode() not in (root / "ledger.sqlite3").read_bytes()
    with pytest.raises(DomainError):
        refresh(lambda _: pytest.fail("expired authorization"))


def test_probe_reuses_one_account_and_never_prints_publisher_or_token(profile, monkeypatch, capsys):
    import runpy
    from pathlib import Path

    probe = runpy.run_path(str(Path(__file__).parents[2] / "scripts/probe_marketaux.py"))["probe"]
    monkeypatch.setattr(
        "kosh.marketaux.MarketauxTransport", lambda: MarketauxTransport(httpx.MockTransport(reply))
    )
    asyncio.run(probe(True))
    refresh(lambda _: pytest.fail("CLI bypassed application ledger"))
    output = capsys.readouterr().out
    assert '"requests": 2' in output and '"http_statuses": [200, 200]' in output
    assert all(value not in output for value in ("synthetic-token", STORY["title"], STORY["url"]))
