import json
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from kosh.common import DomainError
from kosh.iq_quota import CAPS, IQQuota, estimate_tokens, fixture_digest, proof_digest
from kosh.provider_config import GROQ_CHALLENGER, GROQ_CHAT, GROQ_MODEL, GROQ_RESPONSES

PAYLOAD = json.dumps({"model": GROQ_MODEL, "max_output_tokens": 32}).encode()
HEADERS = {"x-ratelimit-remaining-requests": "990", "x-ratelimit-remaining-tokens": "7000"}
USAGE = {"model": GROQ_MODEL, "usage": {"input_tokens": 30, "output_tokens": 7}}


def test_reservation_rejects_ambiguous_output_limits() -> None:
    payload = json.dumps(
        {"model": GROQ_MODEL, "max_output_tokens": 32, "max_completion_tokens": 8000}
    ).encode()
    with pytest.raises(DomainError, match="unbounded completion"):
        estimate_tokens(payload)


def test_interactive_plan_reports_an_intrinsic_window_limit_without_dispatch(session) -> None:
    manifest, _ = session
    quota = IQQuota(manifest)
    planning = json.dumps(
        {
            "model": GROQ_MODEL,
            "max_output_tokens": 420,
            "input": [{"role": "user", "content": "Compare a saved plan and an alternative"}],
            "tools": [{"type": "function", "name": "compare_contribution"}],
        }
    ).encode()
    before = quota.remaining("development")
    with pytest.raises(DomainError, match="two AI requests.*within 30 seconds"):
        quota.hold_turn(
            "development", "user-turn:digest", planning, synthesis_tokens=3800, interactive=True
        )
    assert quota.remaining("development") == before
    with sqlite3.connect(quota.ledger) as db:
        assert db.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0


@pytest.fixture
def session(tmp_path: Path) -> tuple[Path, dict]:
    now = datetime.now(UTC)
    proofs = {}
    for name in ("account.json", "project.json"):
        path = tmp_path / name
        path.write_text(
            json.dumps(
                {
                    "provider": "groq-free",
                    "scope": "organization" if name == "account.json" else "project",
                    "account_binding": "synthetic-test",
                    "model": GROQ_MODEL,
                    "plan": "free",
                    "billing_enabled": False,
                    "model_access_verified": True,
                    "quotas_verified": True,
                    "data_controls_reviewed": True,
                    "verified_at_utc": now.isoformat(),
                    "limits": {"rpm": 30, "rpd": 1000, "tpm": 8000, "tpd": 200000},
                }
            )
        )
        path.chmod(0o600)
        proofs[str(path)] = proof_digest(path)
    path = tmp_path / "run.json"
    state = {
        "sample": True,
        "setup": {"book_id": "demo"},
        "portfolio": {},
        "active_goal": None,
        "plan": {},
        "profiles": [],
    }
    path.write_text(
        json.dumps(
            {
                "policy": "kosh-iq-synthetic-v1",
                "model": GROQ_MODEL,
                "run_id": "synthetic-test",
                "expires_at": (now + timedelta(hours=1)).isoformat(),
                "usage_observed_at": now.isoformat(),
                "no_other_workloads": True,
                "inference_zdr": True,
                "scope": "synthetic-only",
                "proofs": proofs,
                "prior_probe": {
                    "at": (now - timedelta(hours=1)).isoformat(),
                    "reserved": 800,
                    "input": 77,
                    "output": 19,
                },
                "fixtures": {
                    "arena": {
                        "path": str(tmp_path),
                        "book": "demo",
                        "digest": fixture_digest(state),
                    }
                },
            }
        )
    )
    path.chmod(0o600)
    return path, state


def bind_profile(path: Path, monkeypatch) -> None:
    from kosh.provider_config import GROQ_POLICY

    run = json.loads(path.read_text())
    run["session_caps"] = {"calls": 30, "reserved_tokens": 48000}
    run["headroom"] = {"rpm": 10, "rpd": 90, "tpm": 7900, "tpd": 195000}
    path.write_text(json.dumps(run))
    env = path.parent / "free.env"
    env.write_text(
        "\n".join(f"{k}={v}" for k, v in GROQ_POLICY.items()) + "\nGROQ_API_KEY=fictional\n"
    )
    env.chmod(0o600)
    for key in (*GROQ_POLICY, "GROQ_API_KEY"):
        monkeypatch.setenv(key, "")


def test_quota_enforces_probe_book_restart_dedup_and_rolling_cap(session) -> None:
    path, state = session
    quota = IQQuota(path)
    quota.authorize_book("arena", path.parent, state)
    with pytest.raises(DomainError, match="synthetic fixture"):
        quota.authorize_book("arena", path.parent, {**state, "sample": False})
    with pytest.raises(DomainError, match="requires observed"):
        quota.reserve("arena", "too-soon", PAYLOAD)
    first = quota.reserve("arena", "new-probe", PAYLOAD, probe=True)
    with pytest.raises(DomainError, match="still in flight"):
        IQQuota(path).reserve("arena", "another", PAYLOAD)
    quota.settle(first, status=200, headers=HEADERS, data=USAGE)
    resumed = IQQuota(path)
    with pytest.raises(DomainError, match="already"):
        resumed.reserve("arena", "new-probe", PAYLOAD)
    second = resumed.reserve("arena", "analytical", PAYLOAD)
    resumed.settle(second, status=200, headers=HEADERS, data=USAGE)
    with pytest.raises(DomainError, match="pacing"):
        resumed.reserve("arena", "excess", PAYLOAD)


@pytest.mark.parametrize(
    ("status", "headers", "data", "reason"),
    [
        (400, HEADERS, None, "http-400"),
        (401, HEADERS, USAGE, "http-401"),
        (403, HEADERS, USAGE, "http-403"),
        (429, HEADERS, USAGE, "http-429"),
        (0, {}, None, "transport-outcome-unknown"),
        (200, {}, USAGE, "headroom-unverified"),
        (200, HEADERS, {}, "model-unverified"),
        (200, HEADERS, {"model": GROQ_MODEL}, "usage-unverified"),
    ],
)
def test_quota_stops_and_stays_closed_after_unverified_outcome(
    session, status, headers, data, reason
) -> None:
    path, _ = session
    quota = IQQuota(path)
    row = quota.reserve("arena", "new-probe", PAYLOAD, probe=True)
    with pytest.raises(DomainError, match=reason):
        quota.settle(row, status=status, headers=headers, data=data)
    with pytest.raises(DomainError, match="stopped"):
        IQQuota(path).reserve("arena", "another", PAYLOAD, probe=True)


def test_quota_refuses_changed_proof_before_next_call(session) -> None:
    path, _ = session
    quota = IQQuota(path)
    proof = Path(next(iter(quota.config["proofs"])))
    proof.write_text(proof.read_text() + "\n")
    with pytest.raises(DomainError, match="proofs changed"):
        quota.reserve("arena", "new-probe", PAYLOAD, probe=True)


def test_quota_stops_if_reported_output_exceeds_completion_cap(session) -> None:
    path, _ = session
    quota = IQQuota(path)
    probe = quota.reserve("arena", "new-probe", PAYLOAD, probe=True)
    with pytest.raises(DomainError, match="usage-unverified"):
        quota.settle(
            probe, status=200, headers=HEADERS, data=USAGE, diagnostic={"completion_cap": 6}
        )
    assert quota.stopped() == "usage-unverified"


def test_turn_envelopes_survive_restart_and_release_only_unspent_capacity(session) -> None:
    path, _ = session
    quota = IQQuota(path)
    probe = quota.reserve("arena", "new-probe", PAYLOAD, probe=True)
    quota.settle(probe, status=200, headers=HEADERS, data=USAGE)
    calls, tokens = quota.remaining("arena")
    turn = quota.hold_turn("arena", "test-turn:planning", PAYLOAD, synthesis_tokens=1000)

    resumed = IQQuota(path)
    planning_tokens = estimate_tokens(PAYLOAD)
    assert resumed.remaining("arena") == (calls - 2, tokens - planning_tokens - 1000)
    with pytest.raises(DomainError, match="analytical turn"):
        resumed.reserve("arena", "unrelated", PAYLOAD)
    with pytest.raises(DomainError, match="identity"):
        resumed.reserve("arena", "test-turn:different", PAYLOAD, turn=turn)
    plan = resumed.reserve("arena", "test-turn:planning", PAYLOAD, turn=turn)
    resumed.settle(plan, status=200, headers=HEADERS, data=USAGE)
    resumed.release_turn(turn)
    assert resumed.remaining("arena") == (calls - 1, tokens - planning_tokens)
    with pytest.raises(DomainError, match="already"):
        resumed.hold_turn("arena", "test-turn:planning", PAYLOAD, synthesis_tokens=1000)


def test_turn_admission_checks_whole_stage_budget(session, monkeypatch) -> None:
    path, _ = session
    quota = IQQuota(path)
    probe = quota.reserve("arena", "new-probe", PAYLOAD, probe=True)
    quota.settle(probe, status=200, headers=HEADERS, data=USAGE)
    monkeypatch.setitem(CAPS, "arena", (3, 24_000))
    before = quota.remaining("arena")
    with pytest.raises(DomainError, match="allowance is exhausted"):
        quota.hold_turn("arena", "two-calls:planning", PAYLOAD, synthesis_tokens=1000)
    assert quota.remaining("arena") == before


def test_turn_admission_checks_whole_provider_budget(session) -> None:
    path, _ = session
    quota = IQQuota(path)
    probe = quota.reserve("arena", "new-probe", PAYLOAD, probe=True)
    quota.settle(
        probe, status=200, headers=HEADERS | {"x-ratelimit-remaining-tokens": "1200"}, data=USAGE
    )
    before = quota.remaining("arena")
    with pytest.raises(DomainError, match="observed headroom"):
        quota.hold_turn("arena", "two-calls:planning", PAYLOAD, synthesis_tokens=1000)
    assert quota.remaining("arena") == before


def test_held_synthesis_checks_actual_size_and_rolling_window(session, monkeypatch) -> None:
    path, _ = session
    quota = IQQuota(path)
    probe = quota.reserve("arena", "new-probe", PAYLOAD, probe=True)
    quota.settle(probe, status=200, headers=HEADERS, data=USAGE)
    turn = quota.hold_turn("arena", "rolling:planning", PAYLOAD, synthesis_tokens=1000)
    plan = quota.reserve("arena", "rolling:planning", PAYLOAD, turn=turn)
    quota.settle(plan, status=200, headers=HEADERS, data=USAGE)
    with pytest.raises(DomainError, match="identity"):
        quota.reserve("arena", "other:final", PAYLOAD, turn=turn)
    oversized = json.dumps({"model": GROQ_MODEL, "max_output_tokens": 1000}).encode()
    with pytest.raises(DomainError, match="reserved envelope"):
        quota.reserve("arena", "rolling:oversized", oversized, turn=turn)
    with pytest.raises(DomainError, match="pacing"):
        quota.reserve("arena", "rolling:final", PAYLOAD, turn=turn)
    later = time.time() + 61
    monkeypatch.setattr("kosh.iq_quota.time", SimpleNamespace(time=lambda: later))
    synthesis = quota.reserve("arena", "rolling:final", PAYLOAD, turn=turn)
    quota.settle(synthesis, status=200, headers=HEADERS, data=USAGE)
    with pytest.raises(DomainError, match="analytical turn"):
        quota.reserve("arena", "rolling:repair", PAYLOAD, turn=turn)


def mq_proofs(root: Path, config: dict) -> None:
    config["policy"] = "kosh-mq-synthetic-v1"
    config["challenger_proofs"] = {}
    for original in config["proofs"]:
        proof = json.loads(Path(original).read_text())
        path = root / (Path(original).name + "-qwen")
        path.write_text(json.dumps(proof | {"model": GROQ_CHALLENGER}))
        path.chmod(0o600)
        config["challenger_proofs"][str(path)] = proof_digest(path)


@pytest.fixture
def backup_manifest(session) -> Path:
    path, _ = session
    config = json.loads(path.read_text())
    mq_proofs(path.parent, config)
    config["evaluation_backup"] = GROQ_CHALLENGER
    for key, rpm in (("proofs", 1), ("challenger_proofs", 2)):
        for name in config[key]:
            proof = Path(name)
            proof.write_text(
                json.dumps(json.loads(proof.read_text()) | {"verified_model_project_rpm": rpm})
            )
            config[key][name] = proof_digest(proof)
    path.write_text(json.dumps(config))
    return path


def warm_pair(path: Path, monkeypatch):
    primary = IQQuota(path)
    backup = primary.evaluation_backup()
    assert backup is not None and backup.model == GROQ_CHALLENGER
    qwen = json.dumps({"model": GROQ_CHALLENGER, "max_completion_tokens": 32}).encode()

    first = backup.reserve("arena", "backup-probe", qwen, probe=True)
    backup.settle(first, status=200, headers=HEADERS, data=USAGE | {"model": GROQ_CHALLENGER})
    now = time.time()
    monkeypatch.setattr("kosh.iq_quota.time", SimpleNamespace(time=lambda: now + 61))
    second = primary.reserve("arena", "primary-probe", PAYLOAD, probe=True)
    primary.settle(second, status=200, headers=HEADERS, data=USAGE)
    return primary, backup, qwen, now


def test_model_specific_window_cannot_bypass_shared_window_or_stop(
    backup_manifest, monkeypatch
) -> None:
    primary, backup, qwen, now = warm_pair(backup_manifest, monkeypatch)
    with pytest.raises(DomainError, match="model-specific project window"):
        primary.reserve("development", "primary-turn", PAYLOAD, interactive=True)
    chosen = backup.reserve("development", "backup-turn", qwen, interactive=True)
    backup.settle(chosen, status=200, headers=HEADERS, data=USAGE | {"model": GROQ_CHALLENGER})
    with pytest.raises(DomainError, match="shared Free-tier window"):
        backup.reserve("development", "third-turn", qwen, interactive=True)

    monkeypatch.setattr("kosh.iq_quota.time", SimpleNamespace(time=lambda: now + 122))
    bad = primary.reserve("development", "bad-turn", PAYLOAD, interactive=True)
    with pytest.raises(DomainError, match="http-429"):
        primary.settle(bad, status=429, headers=HEADERS | {"retry-after": "30"})
    with pytest.raises(DomainError, match="IQ is stopped"):
        backup.reserve("development", "after-stop", qwen, interactive=True)


def test_synthetic_walkthrough_uses_backup_only_before_dispatch(
    backup_manifest, monkeypatch
) -> None:
    import httpx
    from fastapi.testclient import TestClient
    from kosh.main import create_app
    from kosh.provider_config import GROQ_POLICY
    from test_companion_assistant import approve, ask, sampled

    manifest = backup_manifest
    book = manifest.parent / "walkthrough"
    with TestClient(create_app(book)) as offline:
        before = approve(offline, sampled(offline, "combined"))
    config = json.loads(manifest.read_text())
    config["fixtures"]["development"] = {
        "path": str(book),
        "book": before["setup"]["book_id"],
        "digest": fixture_digest(before),
    }
    manifest.write_text(json.dumps(config))
    bind_profile(manifest, monkeypatch)
    primary, _, _, _ = warm_pair(manifest, monkeypatch)
    for key, value in GROQ_POLICY.items():
        monkeypatch.setenv(key, value)
    primary.pin_profile(manifest.parent)
    monkeypatch.setenv("KOSH_SYNTHETIC_WALKTHROUGH_RUN", config["run_id"])
    captured = []

    async def transport(_self, request):
        body = json.loads(await request.aread())
        captured.append(body["model"])
        assert str(request.url) == GROQ_CHAT
        assert body["reasoning_effort"] == "none" and not body.get("tools")
        evidence = json.loads(body["messages"][1]["content"])
        sentence = evidence["education"][1].split(". ", 1)[0] + "."
        return httpx.Response(
            200,
            headers=HEADERS,
            json={
                "model": GROQ_CHALLENGER,
                "usage": {"prompt_tokens": 30, "completion_tokens": 7},
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps({"sentences": [sentence]})},
                    }
                ],
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", transport)
    with TestClient(create_app(book, iq=(primary, "development"))) as client:
        status = client.get("/api/companion/model-status").json()
        assert status["synthetic_session_consent"] and status["backup_model"] == GROQ_CHALLENGER
        answer = ask(
            client,
            before,
            question="What is a SIP?",
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=False,
        )
        assert answer.is_success, answer.text
        result = answer.json()
        assert result["mode"] == "model", result
        assert result["model"] == GROQ_MODEL and result["actual_model"] == GROQ_CHALLENGER
        assert "evaluation-only backup" in result["warnings"][0]
        assert not result["tools"] and captured == [GROQ_CHALLENGER]
        ask(
            client, before, request_id="local-test-mode", question="What is a SIP?"
        ).raise_for_status()
        assert captured == [GROQ_CHALLENGER]

        expired = SimpleNamespace(time=lambda: primary.deadline + 1)
        monkeypatch.setattr("kosh.iq_quota.time", expired)
        monkeypatch.setattr("kosh.companion_assistant.time", expired)
        status = client.get("/api/companion/model-status").json()
        assert not status["available"] and status["backup_model"] is None
        assert "session has ended" in status["unavailable_reason"]
        after_expiry = ask(
            client,
            before,
            request_id="expired-session-local-evidence",
            question="Is my investing journey going smoothly?",
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=False,
        )
        assert after_expiry.is_success, after_expiry.text
        checked = after_expiry.json()
        assert checked["mode"] == "deterministic" and checked["tools"]
        assert "session has ended" in checked["warnings"][0]
        assert captured == [GROQ_CHALLENGER]


def test_mq_model_requires_explicit_proof_and_shares_the_rolling_cap(session, monkeypatch) -> None:
    path, _ = session
    with pytest.raises(DomainError, match="authorization"):
        IQQuota(path, model=GROQ_CHALLENGER)
    config = json.loads(path.read_text())
    mq_proofs(path.parent, config)
    path.write_text(json.dumps(config))
    baseline = IQQuota(path)
    challenger = IQQuota(path, model=GROQ_CHALLENGER)
    qwen = json.dumps({"model": GROQ_CHALLENGER, "max_completion_tokens": 32}).encode()
    with pytest.raises(DomainError, match="unbounded"):
        baseline.reserve("arena", "qwen-on-baseline", qwen, probe=True)
    first = baseline.reserve("arena", "baseline-probe", PAYLOAD, probe=True)
    with pytest.raises(DomainError, match="in flight"):
        challenger.reserve("arena", "challenger-probe", qwen, probe=True)
    baseline.settle(first, status=200, headers=HEADERS, data=USAGE)
    with pytest.raises(DomainError, match="observed"):
        challenger.reserve("arena", "without-qwen-probe", qwen)
    second = challenger.reserve("arena", "challenger-probe", qwen, probe=True)
    challenger.settle(second, status=200, headers=HEADERS, data=USAGE | {"model": GROQ_CHALLENGER})
    now = time.time()
    assert baseline.remaining("arena") == challenger.remaining("arena")
    with pytest.raises(DomainError, match="pacing"):
        challenger.reserve("arena", "third-call", qwen)
    monkeypatch.setattr("kosh.iq_quota.time", SimpleNamespace(time=lambda: now + 61))
    third = challenger.reserve("arena", "third-call", qwen)
    challenger.settle(
        third,
        status=200,
        headers=HEADERS | {"x-ratelimit-remaining-tokens": "100"},
        data=USAGE | {"model": GROQ_CHALLENGER},
    )
    with pytest.raises(DomainError, match="observed headroom"):
        baseline.reserve("arena", "old-receipt", PAYLOAD)


@pytest.mark.usefixtures("december")
@pytest.mark.parametrize("provider_outcome", ["complete", "low_tpm", "planning_400", "qwen"])
def test_production_read_only_comparison_with_two_provider_rounds(
    session, monkeypatch, provider_outcome
) -> None:
    import asyncio

    import httpx
    from fastapi.testclient import TestClient
    from kosh import assistant_runtime
    from kosh.main import create_app
    from kosh.provider_config import GROQ_POLICY
    from test_companion_assistant import approve, ask, sampled

    path, _ = session
    book = path.parent / "combined"
    with TestClient(create_app(book)) as offline:
        before = approve(offline, sampled(offline, "combined"))
        paper = offline.get("/api/companion/paper").json()
    config = json.loads(path.read_text())
    qwen = provider_outcome == "qwen"
    model = GROQ_CHALLENGER if qwen else GROQ_MODEL
    if qwen:
        mq_proofs(path.parent, config)
    config["fixtures"]["development"] = {
        "path": str(book),
        "book": before["setup"]["book_id"],
        "digest": fixture_digest(before),
    }
    path.write_text(json.dumps(config))
    clock = time.time()
    waits = []

    class PacingClock:
        def __getattr__(self, name):
            return getattr(asyncio, name)

        async def sleep(self, seconds):
            nonlocal clock
            waits.append(seconds)
            clock += seconds

    monkeypatch.setattr("kosh.iq_quota.time", SimpleNamespace(time=lambda: clock))
    monkeypatch.setattr(assistant_runtime, "asyncio", PacingClock())
    bind_profile(path, monkeypatch)
    quota = IQQuota(path, model=model)
    probe_body = (
        json.dumps({"model": model, "max_completion_tokens": 32}).encode() if qwen else PAYLOAD
    )
    probe = quota.reserve("arena", "admission", probe_body, probe=True)
    quota.settle(probe, status=200, headers=HEADERS, data=USAGE | {"model": model})
    clock += 61
    for key, value in GROQ_POLICY.items():
        monkeypatch.setenv(key, value)
    quota.pin_profile(path.parent)
    captured = []
    synthesis_admitted = provider_outcome in {"complete", "qwen"}
    error_sentinel = "redact-this-synthetic-failed-generation"

    async def provider_transport(_self, request):
        payload = await request.aread()
        body = json.loads(payload)
        assert str(request.url) == (GROQ_CHAT if qwen else GROQ_RESPONSES)
        assert body["model"] == model
        if qwen:
            assert body["reasoning_effort"] == "none"
        captured.append(body)
        with sqlite3.connect(quota.ledger) as db:
            db.row_factory = sqlite3.Row
            hold = db.execute("SELECT * FROM turns").fetchone()
            assert hold is not None, "planning and synthesis must share a durable hold"
            pending = db.execute("SELECT * FROM requests WHERE outcome='pending'").fetchone()
            assert estimate_tokens(payload, model=model) == pending["reserved"]
            field = "planning" if len(captured) == 1 else "synthesis"
            assert pending["id"] == hold[f"{field}_request"]
            assert pending["reserved"] <= hold[field]
        if len(captured) == 1:
            assert body["tool_choice"] == "auto"
            assert not body.keys() & {"text", "parallel_tool_calls", "response_format"}
            assert {tool.get("function", tool)["name"] for tool in body["tools"]} <= {
                "get_goal",
                "get_holdings",
                "inspect_coverage",
                "compare_contribution",
            }
            if provider_outcome == "planning_400":
                return httpx.Response(
                    400,
                    json={
                        "error": {
                            "code": "tool_use_failed",
                            "type": "invalid_request_error",
                            "param": "tools",
                            "message": f"Provider echoed {error_sentinel}",
                            "failed_generation": error_sentinel,
                        }
                    },
                )
            output = [
                {
                    "type": "function_call",
                    "call_id": "call_monthly",
                    "name": "compare_contribution",
                    "arguments": '{"baseline":"confirmed","monthly_delta":"5000"}',
                }
            ]
        else:
            messages = body["messages"] if qwen else body["input"]
            if body.keys() & {"tools", "tool_choice", "parallel_tool_calls"} or any(
                item.get("type") in {"function_call", "function_call_output"} for item in messages
            ):
                return httpx.Response(400, json={"error": {"code": "invalid_request_error"}})
            schema = body["response_format"]["json_schema"] if qwen else body["text"]["format"]
            assert schema["strict"] is True
            assert [item["role"] for item in messages] == [
                "system" if qwen else "developer",
                "user",
            ]
            evidence = json.loads(messages[-1]["content"])
            assert evidence["task"] == "iq_financial"
            checked = next(
                read for read in evidence["reads"] if read["read"] == "compare_contribution"
            )
            reference = next(
                fact[0] for fact in checked["facts"] if fact[0].endswith(":difference")
            )
            output = [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": json.dumps(
                                {
                                    "insights": ["contribution_effect"],
                                    "refs": [reference],
                                }
                            ),
                        }
                    ],
                }
            ]
        headers = (
            HEADERS if synthesis_admitted else HEADERS | {"x-ratelimit-remaining-tokens": "100"}
        )
        if qwen:
            result = output[0]
            call = result["type"] == "function_call"
            message = {"reasoning": error_sentinel}
            if call:
                message["tool_calls"] = [
                    {
                        "type": "function",
                        "id": result["call_id"],
                        "function": {key: result[key] for key in ("name", "arguments")},
                    }
                ]
            else:
                message["content"] = result["content"][0]["text"]
            return httpx.Response(
                200,
                headers=headers,
                json={
                    "model": model,
                    "usage": {"prompt_tokens": 30, "completion_tokens": 7},
                    "choices": [
                        {"finish_reason": "tool_calls" if call else "stop", "message": message}
                    ],
                },
            )
        return httpx.Response(
            200,
            headers=headers,
            json=USAGE
            | {
                "status": "completed",
                "output": output,
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", provider_transport)
    with TestClient(create_app(book, iq=(quota, "development"))) as client:
        denied = ask(
            client,
            before,
            request_id="iq-private-journal",
            question="Can you read my private journal?",
            context={"screen": "journal"},
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=True,
        )
        assert denied.is_success and not captured
        response = ask(
            client,
            before,
            request_id="iq-monthly-projection",
            question="Which issue comes first, and what if I add INR 5,000 per month?",
            context={"screen": "overview"},
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=True,
        )
        assert response.is_success, response.text
        answer = response.json()
        if synthesis_admitted:
            assert answer["mode"] == "model", answer
        else:
            assert answer["mode"] != "model", answer
        assert answer["actual_model"] == (model if synthesis_admitted else None)
        assert error_sentinel not in response.text
        if provider_outcome != "planning_400":
            comparison = next(
                tool for tool in answer["tools"] if tool["name"] == "compare_contribution"
            )
            values = {f["ref"].rsplit(":", 1)[1]: f["value"] for f in comparison["figures"]}
            assert values == {
                "base_monthly": "15000",
                "new_monthly": "20000.00",
                "base_value": "1590000.00",
                "new_value": "2060000.00",
                "difference": "470000.00",
                "growth": "0",
                "target": "2500000",
                "base_gap": "910000.00",
                "new_gap": "440000.00",
            }
            labels = {f["ref"].rsplit(":", 1)[1]: f["label"] for f in comparison["figures"]}
            assert labels["base_gap"] == "Saved plan projected shortfall on 2034-10-27"
            assert labels["new_gap"] == "Hypothetical projected shortfall on 2034-10-27"
        if synthesis_admitted:
            repeat = ask(
                client,
                before,
                request_id="iq-monthly-cached",
                question=answer["question"],
                context={"screen": "overview"},
                use_model=True,
                consent=True,
                confirm_synthetic_cloud_context=True,
            ).json()
            assert repeat["cache_hit"] and repeat["view"] and answer["view"]
            assert repeat["view"]["turn_id"] == repeat["id"]
            for key in ("points", "baseline", "result_id", "monthly", "gap", "basis"):
                assert repeat["view"][key] == answer["view"][key]
            assert repeat["view"]["monthly"] == "20000.00"
        assert len(captured) == (2 if synthesis_admitted else 1)
        with sqlite3.connect(quota.ledger) as db:
            planning, synthesis, released = db.execute(
                "SELECT planning_request, synthesis_request, released FROM turns"
            ).fetchone()
            assert planning is not None and released == 1
            assert (synthesis is not None) == synthesis_admitted
            charged = db.execute(
                "SELECT SUM(reserved) FROM requests WHERE stage='development'"
            ).fetchone()[0]
            diagnostic = db.execute(
                "SELECT shape FROM diagnostics WHERE reservation=?", (planning,)
            ).fetchone()[0]
            if qwen:
                assert db.execute(
                    "SELECT response_status FROM completions WHERE reservation IN (?,?) "
                    "ORDER BY reservation",
                    (planning, synthesis),
                ).fetchall() == [("tool_calls",), ("stop",)]
        if provider_outcome == "planning_400":
            assert quota.stopped() == "http-400"
            assert quota.remaining("development") == (0, 0)
            diagnostic = json.loads(diagnostic)
            assert not waits and charged == diagnostic["bytes"] + 256 + diagnostic["completion_cap"]
            assert diagnostic["error_code"] == "tool_use_failed"
            assert diagnostic["error_type"] == "invalid_request_error"
            assert diagnostic["error_param"] == "tools"
            assert error_sentinel not in response.text
            assert error_sentinel.encode() not in quota.ledger.read_bytes()
        else:
            assert quota.remaining("development") == (12 - len(captured), 18_000 - charged)
            assert len(waits) == 1 and 60 <= waits[0] <= 60.1
        assert "journal" not in json.dumps(captured).lower()
        assert not answer["cache_hit"]
        after = client.get("/api/companion").json()
        assert all(before[k] == after[k] for k in ("plan", "portfolio", "active_goal", "scenarios"))
        assert client.get("/api/companion/paper").json() == paper
