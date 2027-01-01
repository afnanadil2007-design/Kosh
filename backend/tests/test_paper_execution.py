"""Crash boundaries use real disposable SQLite stores and durable simulator state."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from kosh.common import DomainError
from kosh.paper_adapter import LocalPaperAdapter
from kosh.paper_risk import Policy
from kosh.paper_service import PaperService
from kosh.storage import SQLiteStore, decode, encode


def setup(tmp_path: Path) -> tuple[PaperService, LocalPaperAdapter, str]:
    store = SQLiteStore(tmp_path / "book")
    service = PaperService(store)
    account = service.create_account("Practice", "1000", {"A": "100"}, "2026-01-05")
    return service, LocalPaperAdapter(store), account["id"]


def order(service: PaperService, account: str, key: str = "order-0001", **kw: str) -> dict:
    return service.submit(account, key, "A", "buy", "4", "2026-01-05", **kw)


def test_intent_is_durable_before_dispatch_and_idempotent_across_restart(tmp_path: Path) -> None:
    service, adapter, account = setup(tmp_path)
    original = order(service, account)
    assert original["status"] == "queued"
    with service.store.connect() as db:
        assert (
            db.execute("SELECT COUNT(*) FROM paper_jobs WHERE kind='dispatch'").fetchone()[0] == 1
        )
        assert db.execute("SELECT COUNT(*) FROM paper_sim_orders").fetchone()[0] == 0
    service = PaperService(SQLiteStore(tmp_path / "book"))
    assert order(service, account)["id"] == original["id"]
    with pytest.raises(DomainError):
        service.submit(account, "order-0001", "A", "buy", "3", "2026-01-05")
    service.drain(adapter)
    view = service.account(account)
    assert view["cash"] == "599.6"
    assert view["positions"] == {"A": "4"}
    assert service.order(original["id"])["status"] == "filled"


def test_position_limit_persists_and_legacy_accounts_keep_default(tmp_path: Path) -> None:
    service, adapter, _ = setup(tmp_path)
    account = service.create_account(
        "One position",
        "1000",
        {"A": "100", "B": "100"},
        "2026-01-05",
        policy=Policy(max_open_positions=1),
    )["id"]
    order(service, account)
    service.drain(adapter)
    restarted = PaperService(SQLiteStore(service.store.directory))
    denied = restarted.submit(account, "second-position", "B", "buy", "1", "2026-01-05")
    assert denied["status"] == "refused"
    assert "position_count_limit" in denied["decision"]["reasons"]
    # Existing persisted policies did not carry this field and retain the ten-asset default.
    with service.store.transaction() as db:
        payload = decode(
            db.execute("SELECT payload FROM paper_accounts WHERE id=?", (account,)).fetchone()[0]
        )
        del payload["policy"]["max_open_positions"]
        db.execute("UPDATE paper_accounts SET payload=? WHERE id=?", (encode(payload), account))
    allowed = restarted.submit(account, "legacy-position", "B", "buy", "1", "2026-01-05")
    assert allowed["status"] == "queued"
    for invalid in (0, 11, True):
        with pytest.raises(DomainError, match="maximum open positions"):
            service.create_account(
                "Invalid",
                "100",
                {"A": "10"},
                "2026-01-05",
                policy=Policy(max_open_positions=invalid),
            )


def test_accept_timeout_recovery_partial_duplicate_fill_and_kill_switch(tmp_path: Path) -> None:
    service, adapter, account = setup(tmp_path)
    intent = order(service, account, fixture="timeout_after_accept")
    assert service.work(adapter, clock=100)
    assert service.order(intent["id"])["status"] == "unknown"
    service.set_halt(account, True)
    restarted = PaperService(SQLiteStore(tmp_path / "book"))
    restarted.drain(adapter, clock=200)
    assert restarted.account(account)["positions"] == {"A": "4"}
    with service.store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM paper_sim_orders").fetchone()[0] == 1
    service.set_halt(account, False)
    partial = service.submit(
        account, "partial-1", "A", "sell", "4", "2026-01-05", fixture="partial"
    )
    service.work(adapter, clock=300)
    assert service.order(partial["id"])["status"] == "partial"
    service.drain(adapter, clock=400)
    before = service.account(account)
    service.reconcile(partial["id"], adapter.lookup(partial["id"]))
    assert service.account(account) == before
    assert before["positions"] == {"A": "0"}
    assert before["cash"] == "999.2"


def test_fill_transaction_rollback_and_restart(tmp_path: Path) -> None:
    service, adapter, account = setup(tmp_path)
    intent = order(service, account)
    with service.store.transaction() as db:
        db.execute(
            "CREATE TRIGGER fail_fill BEFORE INSERT ON paper_fills BEGIN "
            "SELECT RAISE(ABORT,'simulated power loss'); END"
        )
    service.work(adapter, clock=100)
    assert service.account(account)["cash"] == "1000"
    assert service.order(intent["id"])["filled_quantity"] == "0"
    with service.store.transaction() as db:
        db.execute("DROP TRIGGER fail_fill")
    PaperService(SQLiteStore(tmp_path / "book")).drain(adapter, clock=200)
    assert service.account(account)["cash"] == "599.6"
    with service.store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM paper_fills").fetchone()[0] == 1


def test_expired_worker_claim_and_simultaneous_reservations(tmp_path: Path) -> None:
    service, adapter, account = setup(tmp_path)

    def buy(n: int) -> dict:
        return service.submit(account, f"concurrent-{n}", "A", "buy", "6", "2026-01-05")

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(buy, [1, 2]))
    assert sorted(r["status"] for r in results) == ["queued", "refused"]
    first = service.claim("dead-worker", clock=100)
    assert first is not None
    competitor = service.claim("competitor", clock=101)
    assert competitor is not None and competitor["id"] != first["id"]
    assert service.claim("replacement", clock=131) is not None
    service.drain(adapter, clock=200)
    assert service.account(account)["positions"] == {"A": "6"}


def test_no_real_account_cross_book_oversell_cancel_or_event_loss(tmp_path: Path) -> None:
    service, adapter, account = setup(tmp_path)
    with pytest.raises(DomainError):
        order(service, "connected-real-account")
    other = PaperService(SQLiteStore(tmp_path / "other"))
    with pytest.raises(DomainError):
        other.account(account)
    denied = service.submit(account, "oversell-1", "A", "sell", "1", "2026-01-05")
    assert denied["status"] == "refused"
    assert "insufficient_held_units" in denied["decision"]["reasons"]
    queued = order(service, account)
    service.cancel(queued["id"])
    service.drain(adapter)
    assert service.account(account)["cash"] == "1000"
    assert service.order(queued["id"])["status"] == "cancelled"
    backup = tmp_path / "backup"
    service.store.backup(backup)
    restored = PaperService(SQLiteStore(backup))
    assert restored.account(account) == service.account(account)


def test_crash_after_adapter_acceptance_recovers_same_identity(tmp_path: Path) -> None:
    service, adapter, account = setup(tmp_path)
    intent = order(service, account)

    class CrashAfterAccept(LocalPaperAdapter):
        def submit(self, payload: dict) -> dict:
            super().submit(payload)
            raise SystemExit("simulated worker crash after provider acceptance")

    with pytest.raises(SystemExit):
        service.work(CrashAfterAccept(service.store), clock=100)
    assert service.order(intent["id"])["status"] == "unknown"
    PaperService(SQLiteStore(tmp_path / "book")).drain(adapter, clock=131)
    assert service.account(account)["cash"] == "599.6"
    with service.store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM paper_sim_orders").fetchone()[0] == 1


def test_fill_commit_survives_job_acknowledgement_failure(tmp_path: Path) -> None:
    service, adapter, account = setup(tmp_path)
    intent = order(service, account)
    with service.store.transaction() as db:
        db.execute(
            "CREATE TRIGGER fail_ack BEFORE UPDATE OF status ON paper_jobs "
            "WHEN NEW.status='done' AND OLD.kind='dispatch' BEGIN "
            "SELECT RAISE(ABORT,'ack lost'); END"
        )
    with pytest.raises(Exception, match="ack lost"):
        service.work(adapter, clock=100)
    assert service.order(intent["id"])["status"] == "filled"
    assert service.account(account)["cash"] == "599.6"
    with service.store.transaction() as db:
        db.execute("DROP TRIGGER fail_ack")
    service.drain(adapter, clock=131)
    assert service.account(account)["cash"] == "599.6"


def test_failed_local_event_delivery_retries_without_losing_evidence(tmp_path: Path) -> None:
    service, adapter, account = setup(tmp_path)
    with service.store.transaction() as db:
        db.execute(
            "CREATE TRIGGER fail_publish BEFORE UPDATE ON paper_events "
            "BEGIN SELECT RAISE(ABORT,'delivery unavailable'); END"
        )
    service.work(adapter, clock=100)
    with service.store.connect() as db:
        assert db.execute("SELECT delivered FROM paper_events").fetchone()[0] == 0
        assert (
            db.execute("SELECT status FROM paper_jobs WHERE kind='event'").fetchone()[0] == "ready"
        )
    with service.store.transaction() as db:
        db.execute("DROP TRIGGER fail_publish")
    service.drain(adapter, clock=200)
    with service.store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM paper_events WHERE delivered=0").fetchone()[0] == 0


def test_late_partial_snapshot_does_not_regress_progress_or_release_reservation(
    tmp_path: Path,
) -> None:
    service, adapter, account = setup(tmp_path)
    intent = order(service, account, fixture="partial")
    service.work(adapter, clock=100)
    stale = adapter.lookup(intent["id"])
    assert stale is not None
    stale["fills"] = stale["fills"][:1]
    stale["status"] = "partial"
    service.drain(adapter, clock=200)
    before = service.account(account)
    service.reconcile(intent["id"], stale)
    assert service.order(intent["id"])["filled_quantity"] == "4"
    assert service.account(account) == before


def test_fractional_fill_preserves_exact_internal_precision(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "book")
    service = PaperService(store)
    account = service.create_account(
        "Fractional fixture", "100", {"A": "1.23456789"}, "2026-01-05", steps={"A": ".001"}
    )
    intent = service.submit(account["id"], "fraction-1", "A", "buy", ".001", "2026-01-05")
    service.drain(LocalPaperAdapter(store))
    assert service.order(intent["id"])["status"] == "filled"
    assert service.account(account["id"])["cash"] == "99.99876419754211"
    next_order = service.submit(account["id"], "fraction-2", "A", "sell", ".001", "2026-01-05")
    assert next_order["status"] == "queued"


def test_repeated_crashes_exhaust_claims_without_abandoning_intent(tmp_path: Path) -> None:
    service, adapter, account = setup(tmp_path)
    intent = order(service, account)
    dispatch_attempts = []
    for n in range(7):
        claim = service.claim("crashing-worker", clock=100 + n * 31)
        if claim and claim["kind"] == "dispatch":
            dispatch_attempts.append(claim["attempts"])
    assert dispatch_attempts == [1, 2, 3, 4, 5]
    assert service.order(intent["id"])["recovery_status"] == "exhausted"
    # Exhaustion retains the same order and reservations; explicit retry never creates another.
    service.retry(intent["id"])
    service.drain(adapter, clock=400)
    assert service.order(intent["id"])["status"] == "filled"
    assert service.account(account)["positions"] == {"A": "4"}


def test_baseline_schema_migration_preserves_history_and_backup(tmp_path: Path) -> None:
    import sqlite3

    from kosh.storage import MIGRATIONS

    directory = tmp_path / "baseline"
    directory.mkdir()
    with sqlite3.connect(directory / "kosh.sqlite3") as db:
        db.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY)")
        for version, migration in enumerate(MIGRATIONS[:6], 1):
            db.executescript(migration)
            db.execute("INSERT INTO schema_migrations VALUES(?)", (version,))
        db.execute(
            "INSERT INTO goal_versions VALUES('approved','root',1,'2026-01-01','2026-01-01','{}')"
        )
        db.execute("INSERT INTO companion_snapshots VALUES('journal','journal','2026-01-01','{}')")
    store = SQLiteStore(directory)
    with store.connect() as db:
        assert db.execute("SELECT id FROM goal_versions").fetchone()[0] == "approved"
        assert db.execute("SELECT id FROM companion_snapshots").fetchone()[0] == "journal"
        assert db.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == len(MIGRATIONS)
    service = PaperService(store)
    account = service.create_account("Migrated paper", "1000", {"A": "100"}, "2026-01-05")
    order(service, account["id"])
    service.drain(LocalPaperAdapter(store))
    store.backup(tmp_path / "migrated-backup")
    assert (
        PaperService(SQLiteStore(tmp_path / "migrated-backup")).account(account["id"])["cash"]
        == "599.6"
    )


def test_cancel_partial_remainder_keeps_committed_fill_and_releases_reservation(
    tmp_path: Path,
) -> None:
    service, adapter, account = setup(tmp_path)
    intent = order(service, account, fixture="partial")
    service.work(adapter, clock=100)
    assert service.order(intent["id"])["filled_quantity"] == "2"
    service.cancel(intent["id"])
    service.drain(adapter, clock=200)
    assert service.order(intent["id"])["status"] == "cancelled"
    assert service.account(account)["positions"] == {"A": "2"}
    assert service.account(account)["cash"] == "799.8"
    service.reconcile(intent["id"], adapter.lookup(intent["id"]))
    assert service.account(account)["cash"] == "799.8"


def test_cancel_cannot_erase_provider_fill_not_yet_posted_locally(tmp_path: Path) -> None:
    service, adapter, account = setup(tmp_path)
    intent = order(service, account, fixture="partial")
    service.work(adapter, clock=100)
    # The second provider fill occurs but the caller dies before local posting.
    assert adapter.lookup(intent["id"])["status"] == "filled"
    service.cancel(intent["id"])
    service.drain(adapter, clock=200)
    assert service.order(intent["id"])["status"] == "filled"
    assert service.account(account)["positions"] == {"A": "4"}
    assert service.account(account)["cash"] == "599.6"


def test_local_cancel_tombstone_prevents_a_late_stale_dispatch(tmp_path: Path) -> None:
    service, adapter, account = setup(tmp_path)
    intent = order(service, account)
    adapter.cancel(intent["id"])
    adapter.submit(intent)
    service.drain(adapter)
    assert service.order(intent["id"])["status"] == "cancelled"
    assert service.account(account)["cash"] == "1000"


def test_one_slow_update_asks_about_an_order_once(tmp_path: Path, monkeypatch) -> None:
    """On a busy computer the rest of a half filled order used to arrive in the same update."""
    service, adapter, account = setup(tmp_path)
    intent = order(service, account, fixture="partial")
    seconds = iter(range(1_000_000, 2_000_000, 2))
    monkeypatch.setattr("kosh.paper_service.time.time", lambda: float(next(seconds)))
    service.drain(adapter)
    assert service.order(intent["id"])["status"] == "partial"
    service.drain(adapter)
    assert service.order(intent["id"])["status"] == "filled"
