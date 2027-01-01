"""Gateway regressions use disposable proofs, ledgers and HTTP doubles only."""

import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from kosh.assistant_runtime import Budget, IQTransport
from kosh.common import DomainError
from kosh.iq_quota import IQQuota, estimate_tokens, proof_digest
from kosh.model_gateway import (
    ACTIVE_RESERVATION,
    GroqFreePlanner,
    ModelAllowance,
    ModelSettings,
    groq_configuration_status,
)
from kosh.provider_config import GROQ_MODEL, GROQ_POLICY, GROQ_RESPONSES, load_groq_profile
from kosh.storage import SQLiteStore
from test_iq_quota import HEADERS, PAYLOAD, USAGE, bind_profile, warm_pair
from test_iq_quota import backup_manifest as backup_manifest
from test_iq_quota import session as session


def test_offline_rechecks_configured_adapters_before_generation(tmp_path, monkeypatch):
    for name, value in GROQ_POLICY.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-http-double")
    settings = ModelSettings.environment()
    meter = ModelAllowance(SQLiteStore(tmp_path), settings)
    adapter = GroqFreePlanner(settings, meter, httpx.MockTransport(lambda _: pytest.fail("sent")))
    assert adapter.available
    monkeypatch.setenv("KOSH_OFFLINE", "1")
    assert groq_configuration_status() == "provider_off"
    assert not adapter.available and ModelSettings.environment() is None
    with pytest.raises(DomainError, match="Offline"):
        asyncio.run(adapter.step([], [], Budget(usd=Decimal(0))))
    with pytest.raises(ValueError, match="Offline"):
        load_groq_profile(tmp_path / "absent")
    monkeypatch.setenv("KOSH_OLLAMA_ENABLED", "1")
    assert ModelSettings.environment() is None


def test_book_allowance_cannot_redispatch_uncertain_or_settled_request(tmp_path):
    meter = ModelAllowance(
        SQLiteStore(tmp_path), ModelSettings(GROQ_MODEL, "", *([Decimal(0)] * 4))
    )
    token = ACTIVE_RESERVATION.set("single")
    try:
        meter.reserve("single", 1000)
        meter.attempted()
        with pytest.raises(DomainError, match="unspent"):
            meter.attempted()
        meter.record(20, 5, Decimal(0))
        meter.finish("single")
        with pytest.raises(DomainError, match="unspent"):
            meter.attempted()
        with pytest.raises(DomainError, match="reservation"):
            meter.record(20, 5, Decimal(0))
        assert meter.status()["remaining_tokens"] == 99975
    finally:
        ACTIVE_RESERVATION.reset(token)


@pytest.mark.parametrize(
    "field", ["expires_at", "usage_observed_at", "inference_zdr", "prior_probe"]
)
def test_primary_policy_requires_a_bounded_session(session, field):
    path, _ = session
    run = json.loads(path.read_text())
    observed = datetime.fromisoformat(run["usage_observed_at"])
    run[field] = {
        "expires_at": (observed + timedelta(hours=5, seconds=1)).isoformat(),
        "usage_observed_at": observed.replace(tzinfo=None).isoformat(),
        "inference_zdr": False,
        "prior_probe": run["prior_probe"] | {"reserved": -1},
    }[field]
    path.write_text(json.dumps(run))
    with pytest.raises(DomainError):
        IQQuota(path)


@pytest.mark.parametrize("scope", ["account", "model"])
def test_lower_limit_rejects_entire_turn_before_planning(session, scope):
    path, _ = session
    run = json.loads(path.read_text())
    proof = Path(next(iter(run["proofs"])))
    account = json.loads(proof.read_text())
    if scope == "account":
        account["limits"]["rpd"] = 3
    else:
        account["verified_model_project_rpm"] = 1
    proof.write_text(json.dumps(account))
    run["proofs"][str(proof)] = proof_digest(proof)
    path.write_text(json.dumps(run))
    quota = IQQuota(path)
    probe = quota.reserve("arena", "probe", PAYLOAD, probe=True)
    quota.settle(probe, status=200, headers=HEADERS, data=USAGE)
    expected = "allowance is exhausted" if scope == "account" else "model-specific"
    with pytest.raises(DomainError, match=expected):
        if scope == "model":
            quota.reserve("development", "turn:direct", PAYLOAD, interactive=True)
        else:
            quota.hold_turn("development", "turn:plan", PAYLOAD, synthesis_tokens=500)
    assert quota.remaining("development")[0] == (1 if scope == "account" else 12)


def test_offline_revocation_while_waiting_for_writer_keeps_probe_unspent(session, monkeypatch):
    quota = IQQuota(session[0])
    transaction = quota._db

    @contextmanager
    def revoked():
        with transaction() as db:
            monkeypatch.setenv("KOSH_OFFLINE", "1")
            yield db

    monkeypatch.setattr(quota, "_db", revoked)
    with pytest.raises(DomainError, match="Offline"):
        quota.reserve("arena", "probe", PAYLOAD, probe=True)
    with transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 1


def test_two_tabs_cannot_double_charge_or_replay_a_probe(session):
    quota = IQQuota(session[0])

    def attempt(identity):
        try:
            return quota.reserve("arena", identity, PAYLOAD, probe=True)
        except DomainError as exc:
            assert "in flight" in str(exc)
            return None

    with ThreadPoolExecutor(2) as pool:
        (winner,) = filter(None, pool.map(attempt, ["tab1", "tab2"]))
    assert not quota.has_observed_headroom()
    quota.settle(winner, status=200, headers=HEADERS, data=USAGE)
    assert quota.has_observed_headroom()
    with pytest.raises(DomainError, match="no longer pending"):
        quota.settle(winner, status=200, headers=HEADERS, data=USAGE)


def test_cancel_after_dispatch_preserves_uncertain_charge(session, monkeypatch):
    bind_profile(session[0], monkeypatch)
    quota = IQQuota(session[0])
    quota.pin_profile(session[0].parent)

    async def cancelled(_transport, _request):
        raise asyncio.CancelledError

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", cancelled)
    transport = IQTransport(quota, "arena", lambda _: "probe", probe=True)
    request = httpx.Request(
        "POST", GROQ_RESPONSES, content=PAYLOAD, headers={"Authorization": "Bearer fictional"}
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(transport.handle_async_request(request))
    assert quota.stopped() == "transport-outcome-unknown"
    assert IQQuota(session[0]).remaining("arena") == (0, 0)
    with sqlite3.connect(quota.ledger) as db:
        assert db.execute("SELECT reserved, actual FROM requests WHERE id=2").fetchone() == (
            estimate_tokens(PAYLOAD),
            None,
        )


def test_ambiguous_limit_preserves_retry_after_and_stops_both_models(backup_manifest, monkeypatch):
    primary, backup, qwen, _ = warm_pair(backup_manifest, monkeypatch)
    row = backup.reserve("development", "turn", qwen, interactive=True)
    headers = HEADERS | {"retry-after": "90", "x-ratelimit-reset-tokens": "private detail"}
    with pytest.raises(DomainError, match="http-429"):
        backup.settle(row, status=429, headers=headers)
    with sqlite3.connect(primary.ledger) as db:
        stored = db.execute("SELECT headers FROM requests WHERE id=?", (row,)).fetchone()[0]
    assert "private detail" not in stored
    assert json.loads(stored)["retry-after"] == "90"
    assert json.loads(stored)["limit_scope"] == "unknown"
    assert not primary.has_observed_headroom() and not backup.has_observed_headroom()
    with pytest.raises(DomainError, match="stopped"):
        primary.reserve("development", "other", PAYLOAD, interactive=True)


@pytest.mark.parametrize(
    "override",
    [
        {"store": True},
        {"stream": True},
        {"service_tier": "auto"},
        {"max_completion_tokens": 20},
        {"text": {}, "tools": [{"type": "function"}]},
        {"reasoning": {"effort": "high"}},
    ],
)
def test_reject_unsupported_wire_combinations(override):
    with pytest.raises(DomainError, match="nonstandard"):
        estimate_tokens(json.dumps(json.loads(PAYLOAD) | override).encode())


@pytest.mark.parametrize("incoming", [0, 2**100])
def test_unverified_accounting_stops_without_losing_the_reservation(session, incoming):
    quota = IQQuota(session[0])
    row = quota.reserve("arena", "probe", PAYLOAD, probe=True)
    usage = {"input_tokens": incoming, "output_tokens": 0}
    with pytest.raises(DomainError, match="usage-unverified"):
        quota.settle(row, status=200, headers=HEADERS, data=USAGE | {"usage": usage})
    assert IQQuota(session[0]).stopped() == "usage-unverified"


def test_unscoped_rate_limit_stays_stopped_after_the_header_delay(tmp_path):
    settings = ModelSettings(GROQ_MODEL, "", *([Decimal(0)] * 4))
    meter = ModelAllowance(SQLiteStore(tmp_path), settings)
    adapter = GroqFreePlanner(settings, meter, httpx.MockTransport(lambda _: pytest.fail("sent")))
    with pytest.raises(DomainError, match="7200 seconds"):
        adapter.check_response(httpx.Response(429, headers={"retry-after": "7200"}))
    adapter.next_request = 0
    assert adapter.status == "quota_exhausted"
    with pytest.raises(DomainError, match="rate limit"):
        asyncio.run(adapter.step([], [], Budget(usd=Decimal(0))))
