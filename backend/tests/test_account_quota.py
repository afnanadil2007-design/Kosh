"""Account-wide synthetic admission, using only disposable attestations and ledgers."""

import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from kosh.common import DomainError
from kosh.iq_quota import IQQuota, estimate_tokens, proof_digest
from test_iq_quota import HEADERS, PAYLOAD, USAGE
from test_iq_quota import session as session


def other_run(path: Path) -> Path:
    other = path.parent / "second" / "run.json"
    other.parent.mkdir(mode=0o700)
    run = json.loads(path.read_text())
    run["run_id"] = "different-session"
    run["fixtures"]["arena"]["path"] = str(other.parent)
    other.write_text(json.dumps(run))
    other.chmod(0o600)
    return other


def test_prior_probe_and_held_calls_reduce_all_stages(session):
    manifest, _ = session
    quota = IQQuota(manifest)
    assert quota.remaining("qualification") == (29, 47_200)
    probe = quota.reserve("arena", "probe", PAYLOAD, probe=True)
    assert quota.remaining("qualification") == (0, 0)
    quota.settle(probe, status=200, headers=HEADERS, data=USAGE)
    quota.hold_turn("development", "question:plan", PAYLOAD, synthesis_tokens=1000)
    assert IQQuota(manifest).remaining("qualification") == (
        26,
        46_200 - 2 * estimate_tokens(PAYLOAD),
    )


@pytest.mark.parametrize(
    "caps", [{"calls": 2}, {"reserved_tokens": 800 + estimate_tokens(PAYLOAD)}]
)
def test_lower_session_cap_binds_admission_and_restart(session, caps):
    manifest, _ = session
    manifest.write_text(json.dumps(json.loads(manifest.read_text()) | {"session_caps": caps}))
    quota = IQQuota(manifest)
    probe = quota.reserve("arena", "probe", PAYLOAD, probe=True)
    quota.settle(probe, status=200, headers=HEADERS, data=USAGE)
    assert 0 in IQQuota(manifest).remaining("development")
    assert not quota.has_observed_headroom()
    with pytest.raises(DomainError, match="exhausted"):
        quota.reserve("development", "another", PAYLOAD)
    with pytest.raises(DomainError, match="exhausted"):
        quota.hold_turn("qualification", "another:plan", PAYLOAD, synthesis_tokens=800)


@pytest.mark.parametrize("caps", [{"calls": True}, {"reserved_tokens": 0}, {"bad": 1}, []])
def test_invalid_session_caps_fail_closed(session, caps):
    manifest, _ = session
    manifest.write_text(json.dumps(json.loads(manifest.read_text()) | {"session_caps": caps}))
    with pytest.raises(DomainError):
        IQQuota(manifest)


def test_profile_admits_only_one_run_across_concurrent_folders(session):
    manifest, _ = session
    other = other_run(manifest)

    def start(path):
        try:
            return IQQuota(path)
        except DomainError:
            return None

    with ThreadPoolExecutor(2) as pool:
        (winner,) = filter(None, pool.map(start, [manifest, other]))
    assert winner.account.parent.stat().st_mode & 0o777 == 0o700
    assert winner.account.stat().st_mode & 0o777 == 0o600
    denied = other if winner.ledger.parent == manifest.parent else manifest
    assert not denied.with_suffix(".sqlite3").exists()
    winner.reserve("arena", "probe", PAYLOAD, probe=True)
    with pytest.raises(DomainError):
        IQQuota(denied)
    with pytest.raises(DomainError, match="still in flight"):
        IQQuota(winner.ledger.with_suffix(".json")).reserve("arena", "later", PAYLOAD, probe=True)


@pytest.mark.parametrize(
    "damage",
    ["delete", "truncate", "rollback", "remove receipt", "profile", "charges", "duplicate"],
)
def test_live_and_reopened_objects_refuse_lost_or_reset_accounting(session, damage):
    manifest, _ = session
    quota = IQQuota(manifest)
    baseline = quota.ledger.read_bytes()
    probe = quota.reserve("arena", "probe", PAYLOAD, probe=True)
    with pytest.raises(DomainError, match="http-429"):
        quota.settle(probe, status=429)
    if damage == "delete":
        quota.ledger.unlink()
    elif damage == "truncate":
        quota.ledger.write_bytes(b"")
    elif damage == "rollback":
        quota.ledger.write_bytes(baseline)
    elif damage == "profile":
        quota.account.unlink()
    elif damage in {"charges", "duplicate"}:
        with sqlite3.connect(quota.account) as db:
            if damage == "charges":
                db.execute("DELETE FROM charges")
            else:
                db.execute("INSERT INTO binding(id) VALUES (2)")
    else:
        with sqlite3.connect(quota.ledger) as db:
            db.execute("DELETE FROM requests WHERE id=?", (probe,))
    assert not quota.has_observed_headroom()
    assert quota.stopped() == "accounting-unverified"
    with pytest.raises(DomainError):
        quota.reserve("arena", "again", PAYLOAD, probe=True)
    with pytest.raises(DomainError):
        IQQuota(manifest)
    with pytest.raises(DomainError):
        IQQuota(other_run(manifest))
    if damage == "delete":
        assert not quota.ledger.exists()


@pytest.mark.parametrize("outcome", ["clean", "pending", "stopped", "stale"])
def test_renewal_requires_expiry_fresh_proofs_and_complete_accounting(
    session, monkeypatch, outcome
):
    manifest, _ = session
    now = datetime.now(UTC)
    old = now - timedelta(minutes=3)
    run = json.loads(manifest.read_text())
    run["usage_observed_at"] = old.isoformat()
    run["expires_at"] = (old + timedelta(minutes=2)).isoformat()

    def prove(at):
        for name in run["proofs"]:
            proof = Path(name)
            data = json.loads(proof.read_text())
            data["verified_at_utc"] = at.isoformat()
            data["limits"]["rpd"] = 5
            proof.write_text(json.dumps(data))
            run["proofs"][name] = proof_digest(proof)

    prove(old)
    manifest.write_text(json.dumps(run))
    clock = SimpleNamespace(time=lambda: old.timestamp())
    monkeypatch.setattr("kosh.iq_quota.time", clock)
    quota = IQQuota(manifest)
    probe = quota.reserve("arena", "probe", PAYLOAD, probe=True)
    if outcome == "stopped":
        with pytest.raises(DomainError, match="unknown"):
            quota.settle(probe)
    elif outcome != "pending":
        quota.settle(probe, status=200, headers=HEADERS, data=USAGE)
    clock.time = lambda: now.timestamp()
    other = other_run(manifest)
    if outcome != "stale":
        prove(now)
    next_run = json.loads(other.read_text())
    next_run.update(
        usage_observed_at=now.isoformat(),
        expires_at=(now + timedelta(hours=1)).isoformat(),
        proofs=run["proofs"],
    )
    other.write_text(json.dumps(next_run))
    if outcome != "clean":
        with pytest.raises(DomainError):
            IQQuota(other)
        assert not other.with_suffix(".sqlite3").exists()
    else:
        renewed = IQQuota(other)
        assert renewed.remaining("qualification")[0] == 2
        assert IQQuota(other).remaining("qualification")[0] == 2
        with pytest.raises(DomainError):
            quota.release_turn(1)


@pytest.mark.parametrize("tokens", [False, True])
def test_larger_session_caps_cannot_raise_combined_bound(session, monkeypatch, tokens):
    manifest, _ = session
    run = json.loads(manifest.read_text())
    run["session_caps"] = {"calls": 60, "reserved_tokens": 90_000}
    manifest.write_text(json.dumps(run))
    quota = IQQuota(manifest)
    clock = time.time()
    monkeypatch.setattr("kosh.iq_quota.time", SimpleNamespace(time=lambda: clock))
    probe = quota.reserve("arena", "probe", PAYLOAD, probe=True)
    quota.settle(probe, status=200, headers=HEADERS, data=USAGE)
    stages = ["arena"] * 10 + ["development"] * 12 + ["qualification"] * 6
    body = PAYLOAD
    if tokens:
        stages = ["arena"] * 6 + ["development"] * 5 + ["qualification"] * 2
        body = json.dumps(json.loads(PAYLOAD) | {"input": "x" * 3200}).encode()
    for number, stage in enumerate(stages):
        clock += 61
        row = quota.reserve(stage, f"question-{number}", body)
        quota.settle(row, status=200, headers=HEADERS, data=USAGE)
    assert IQQuota(manifest).remaining("qualification") == (
        28 - len(stages),
        47_200 - estimate_tokens(PAYLOAD) - len(stages) * estimate_tokens(body),
    )
    with pytest.raises(DomainError, match="allowance is exhausted"):
        quota.reserve("qualification", "one-more", body)


def test_unbound_existing_ledger_stays_untouched(session):
    manifest, _ = session
    ledger = manifest.with_suffix(".sqlite3")
    ledger.write_bytes(b"unbound prior accounting")
    ledger.chmod(0o600)
    with pytest.raises(DomainError):
        IQQuota(manifest)
    assert ledger.read_bytes() == b"unbound prior accounting"
    assert not (manifest.parent / ".iq-quota").exists()
