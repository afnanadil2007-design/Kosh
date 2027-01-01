"""Synthetic IQ proof, fake account, no real profile, DNS, or provider requests."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from kosh.assistant_runtime import IQTransport
from kosh.common import DomainError
from kosh.iq_quota import IQQuota, estimate_tokens, proof_digest
from kosh.provider_config import GROQ_MODEL, GROQ_POLICY, GROQ_RESPONSES
from test_iq_quota import HEADERS, PAYLOAD, USAGE, bind_profile, session  # noqa: F401


def test_expiry_in_final_callback_stops_before_dispatch(session, monkeypatch):  # noqa: F811
    import time

    bind_profile(session[0], monkeypatch)
    quota = IQQuota(session[0])
    quota.pin_profile(session[0].parent)

    def expire():
        monkeypatch.setattr(time, "time", lambda: quota.deadline + 1)

    async def denied(*args):
        pytest.fail("unexpected request after deadline")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", denied)
    transport = IQTransport(quota, "arena", lambda _: "probe", probe=True, before_send=expire)
    with pytest.raises(DomainError):
        asyncio.run(
            transport.handle_async_request(
                httpx.Request(
                    "POST",
                    GROQ_RESPONSES,
                    content=PAYLOAD,
                    headers={"Authorization": "Bearer fictional"},
                )
            )
        )
    assert quota.stopped()


@pytest.fixture
def private_run(session, monkeypatch):  # noqa: F811
    path, _ = session
    root = path.parent
    run = json.loads(path.read_text())
    account = root / "account.json"
    project = root / "project.json"
    for scope, dest in (("organization", account), ("project", project)):
        proof = json.loads((root / "account.json").read_text()) | {
            "scope": scope,
            "account_binding": "test-only",
        }
        dest.write_text(json.dumps(proof))
        dest.chmod(0o600)
    run["proofs"] = {str(p): proof_digest(p) for p in (account, project)}
    run["primary_probe"] = True
    run["session_caps"] = {"calls": 5, "reserved_tokens": 12000}
    run["headroom"] = {"rpm": 10, "tpm": 7000, "rpd": 88, "tpd": 175000}
    path.write_text(json.dumps(run))
    env = root / "free.env"
    env.write_text(
        "\n".join(f"{k}={v}" for k, v in GROQ_POLICY.items()) + "\nGROQ_API_KEY=fictional\n"
    )
    env.chmod(0o600)
    for k in (*GROQ_POLICY, "GROQ_API_KEY"):
        monkeypatch.setenv(k, "")
    return path


def test_explicit_primary_probe_is_one_bounded_call(private_run, monkeypatch):
    from kosh.primary_probe import run_probe

    calls = []

    async def respond(_self, request):
        assert str(request.url) == GROQ_RESPONSES
        content = await request.aread()
        calls.append(json.loads(content))
        assert estimate_tokens(content) <= 800
        assert not calls[-1].keys() & {"tools", "stream", "tool_choice"}
        assert calls[-1]["model"] == GROQ_MODEL
        assert calls[-1]["input"] == [{"role": "user", "content": "Reply OK."}]
        return httpx.Response(
            200, headers=HEADERS, json=USAGE | {"status": "completed", "output": []}
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    with pytest.raises(DomainError):
        asyncio.run(run_probe(private_run, private_run.parent, confirm=False))
    assert not calls
    receipt = asyncio.run(run_probe(private_run, private_run.parent, confirm=True))
    assert receipt["remaining_requests"] == 990 and receipt["remaining_tokens"] == 7000
    assert "fictional" not in str(receipt)
    assert IQQuota(private_run).remaining("qualification")[0] == 3
    with pytest.raises(DomainError):
        asyncio.run(run_probe(private_run, private_run.parent, confirm=True))
    assert len(calls) == 1


@pytest.mark.parametrize(
    "change",
    ["disabled", "foreign", "headroom", "too_big", "different_scope", "offline", "replaced"],
)
def test_bad_probe_permission_never_dispatches(private_run: Path, monkeypatch, change):
    from kosh.primary_probe import run_probe

    run = json.loads(private_run.read_text())
    profile = private_run.parent
    if change == "disabled":
        run.pop("primary_probe")
    elif change == "foreign":
        profile = profile / "foreign"
    elif change == "headroom":
        run["headroom"]["tpm"] = 500
    elif change == "too_big":
        run["session_caps"]["calls"] = 200
    elif change == "different_scope":
        second = profile / "project.json"
        second.write_text((profile / "account.json").read_text())
        run["proofs"][str(second)] = proof_digest(second)
    elif change == "offline":
        monkeypatch.setenv("KOSH_OFFLINE", "1")
    else:
        (profile / "account.json").write_text("{}")
    private_run.write_text(json.dumps(run))

    async def denied(*args):
        pytest.fail("invalid grant")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", denied)
    with pytest.raises((DomainError, ValueError)):
        asyncio.run(run_probe(private_run, profile, confirm=True))
    assert not private_run.with_suffix(".sqlite3").exists()


@pytest.mark.parametrize("change", ["unbound", "environment", "keyfile", "policy", "wrong_token"])
def test_profile_must_remain_pinned_through_dispatch(private_run, monkeypatch, change):
    from kosh.provider_config import load_groq_profile

    profile = private_run.parent
    quota = IQQuota(private_run)
    load_groq_profile(profile)
    if change != "unbound":
        quota.pin_profile(profile)
    row = quota.reserve("arena", "probe", PAYLOAD, probe=True)
    if change == "environment":
        monkeypatch.setenv("GROQ_API_KEY", "replaced")
    if change == "keyfile":
        with (profile / "free.env").open("a") as fd:
            fd.write("\n")
    if change == "policy":
        monkeypatch.setenv("KOSH_FREE_MODEL_ENABLED", "0")
    token = "unapproved" if change == "wrong_token" else "fictional"
    with pytest.raises(DomainError):
        quota.require_dispatch(row, "probe", "Bearer " + token)
    assert quota.remaining("arena") == (0, 0)


@pytest.mark.parametrize("issue", ["missing", "timeout", "400", "429", "incomplete"])
def test_probe_stops_without_repair_or_fallback(private_run, monkeypatch, issue):
    from kosh.primary_probe import run_probe

    calls = []

    async def respond(_self, request):
        calls.append(request.url)
        if issue == "timeout":
            raise httpx.ReadTimeout("simulated")
        return httpx.Response(
            int(issue) if issue.isdigit() else 200,
            headers={} if issue == "missing" else HEADERS,
            json=USAGE | {"status": "incomplete" if issue == "incomplete" else "completed"},
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    with pytest.raises((DomainError, httpx.ReadTimeout)):
        asyncio.run(run_probe(private_run, private_run.parent, confirm=True))
    assert IQQuota(private_run).stopped()
    with pytest.raises(DomainError):
        asyncio.run(run_probe(private_run, private_run.parent, confirm=True))
    assert len(calls) == 1
