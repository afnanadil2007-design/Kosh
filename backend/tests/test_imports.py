import sqlite3
from pathlib import Path

import pytest
from kosh.common import DomainError
from kosh.contracts import AcknowledgeRequest, ApprovalRequest, ImportRequest
from kosh.desk import DeskService
from kosh.ledger import parse_statement


def stage(
    service: DeskService, statement: str = "statement-v1.csv", snapshot: str = "snapshot-v1.csv"
):
    return service.stage(
        ImportRequest(
            name="Sample",
            statement=(service.fixtures / statement).read_text(),
            snapshot=(service.fixtures / snapshot).read_text(),
        )
    )


def approve_sample(service: DeskService):
    batch = stage(service)
    service.approve(batch.id, ApprovalRequest(rows=[r.row for r in batch.rows]))
    return batch


def test_manual_cash_holdings_fees_basis_and_realized_pnl(service: DeskService) -> None:
    batch = approve_sample(service)
    desk = service.desk()
    assert desk.portfolio.cash.value == "123285.00"
    assert desk.portfolio.equity.value == "284805.00"
    holdings = {h.instrument: h for h in desk.portfolio.holdings}
    assert holdings["KOSH-EQUITY"].quantity == "180"
    assert holdings["KOSH-EQUITY"].basis.value == "108054.00"
    assert holdings["KOSH-EQUITY"].unrealized.value == "7146.00"
    assert desk.portfolio.realized.value == "579.00"
    assert desk.portfolio.performance.value is None
    assert holdings["KOSH-GOLD"].mark.status == "stale"
    assert all(r.status == "matched" for r in desk.imports[0].reconciliation)
    assert (service.store.sources / f"{batch.source_hash}.csv").read_text() == (
        service.fixtures / "statement-v1.csv"
    ).read_text()
    assert service.store.directory.stat().st_mode & 0o777 == 0o700
    assert service.store.path.stat().st_mode & 0o777 == 0o600


def test_known_opening_basis_withdrawal_income_and_separate_fees(service: DeskService) -> None:
    header = (service.fixtures / "statement-v1.csv").read_text().splitlines()[0]
    statement = (
        header
        + "\n"
        + "\n".join(
            "kosh-statement-v1," + row
            for row in [
                "cash,2026-09-01,opening_cash,,,1000,0,INR,,",
                "units,2026-09-01,opening_holding,KOSH-EQUITY,10,,0,INR,800,",
                "sale,2026-09-02,sale,KOSH-EQUITY,2,200,5,INR,,",
                "withdraw,2026-09-03,withdrawal,,,100,0,INR,,",
                "income,2026-09-03,distribution,,,50,2,INR,,",
                "fee,2026-09-04,fee,,,11,0,INR,,",
            ]
        )
    )
    snapshot = (
        "version,date,kind,instrument,value,currency\n"
        "kosh-snapshot-v1,2026-09-04,cash,,1132,INR\n"
        "kosh-snapshot-v1,2026-09-04,holding,KOSH-EQUITY,8,INR\n"
    )
    batch = service.stage(
        ImportRequest(name="Independent opening fixture", statement=statement, snapshot=snapshot)
    )
    service.approve(batch.id, ApprovalRequest(rows=[row.row for row in batch.rows]))
    portfolio = service.desk().portfolio
    assert portfolio.cash.value == "1132.00"
    assert portfolio.holdings[0].quantity == "8"
    assert portfolio.holdings[0].basis.value == "640.00"
    assert portfolio.realized.value == "35.00"


def test_stage_and_approval_retries_are_idempotent(service: DeskService) -> None:
    batch = approve_sample(service)
    repeated = stage(service)
    assert repeated.id == batch.id
    service.approve(batch.id, ApprovalRequest(rows=[r.row for r in batch.rows]))
    assert service.desk().portfolio.approved_entries == 8


def test_reused_event_ids_are_not_presented_as_posted_under_a_new_source(
    service: DeskService,
) -> None:
    approve_sample(service)
    batch = service.stage(
        ImportRequest(
            name="Different file, same identities",
            statement=(service.fixtures / "statement-v1.csv").read_text() + "\n",
            snapshot=(service.fixtures / "snapshot-v1.csv").read_text(),
        )
    )
    assert not any(row.approved for row in batch.rows)
    assert all("another approved source" in row.issues[-1] for row in batch.rows)
    with pytest.raises(DomainError, match="another approved source"):
        service.approve(
            batch.id, ApprovalRequest(rows=[row.row for row in batch.rows], acknowledge=True)
        )
    assert service.desk().portfolio.approved_entries == 8


def test_approval_is_atomic_when_later_sale_exceeds_holdings(service: DeskService) -> None:
    text = (
        (service.fixtures / "statement-v1.csv")
        .read_text()
        .replace("KOSH-EQUITY,20,12600", "KOSH-EQUITY,201,12600")
    )
    batch = service.stage(
        ImportRequest(
            name="Broken sale",
            statement=text,
            snapshot=(service.fixtures / "snapshot-v1.csv").read_text(),
        )
    )
    with pytest.raises(DomainError, match="Sale exceeds"):
        service.approve(batch.id, ApprovalRequest(rows=[r.row for r in batch.rows]))
    assert service.desk().portfolio.approved_entries == 0
    assert service.desk().imports[0].status == "staged"


def test_unknown_basis_and_mark_propagate_but_quantity_is_recorded(service: DeskService) -> None:
    approve_sample(service)
    batch = stage(service, "troublesome-v1.csv", "snapshot-conflict-v1.csv")
    assert len([r for r in batch.rows if r.fact is None]) == 4
    assert batch.rows[0].fact is not None and batch.rows[0].issues
    with pytest.raises(DomainError, match="Acknowledge"):
        service.approve(batch.id, ApprovalRequest(rows=[2]))
    service.acknowledge(
        batch.id,
        AcknowledgeRequest(
            issue_id="snapshot-row-2", note="Quantity mismatch retained for sample investigation."
        ),
    )
    service.approve(batch.id, ApprovalRequest(rows=[2], acknowledge=True))
    desk = service.desk()
    holding = next(h for h in desk.portfolio.holdings if h.instrument == "KOSH-UNPRICED")
    assert holding.quantity == "7"
    assert holding.basis.value is None and holding.market_value.value is None
    assert desk.portfolio.equity.value is None
    assert desk.portfolio.known_subtotal.value == "284805.00"
    assert desk.imports[0].reconciliation[0].status == "conflicting"
    assert "snapshot-row-2" in desk.imports[0].acknowledgments


def test_missing_opening_cash_never_becomes_zero(service: DeskService) -> None:
    batch = stage(service, "unknown-cash-v1.csv", "snapshot-unknown-cash-v1.csv")
    service.acknowledge(
        batch.id,
        AcknowledgeRequest(
            issue_id="snapshot-row-2", note="Opening cash was not supplied in this sample."
        ),
    )
    service.approve(batch.id, ApprovalRequest(rows=[2], acknowledge=True))
    assert service.desk().portfolio.cash.value is None
    assert service.desk().portfolio.equity.value is None


def test_append_only_cash_correction_and_db_immutability(service: DeskService) -> None:
    approve_sample(service)
    before = service.desk().portfolio.ledger
    batch = stage(service, "correction-v1.csv", "snapshot-correction-v1.csv")
    service.approve(batch.id, ApprovalRequest(rows=[2]))
    after = service.desk().portfolio
    assert after.cash.value == "123290.00"
    assert after.ledger[:8] == before
    assert after.ledger[-1].corrects == "custody"
    with (
        service.store.transaction() as db,
        pytest.raises(sqlite3.IntegrityError, match="immutable"),
    ):
        db.execute("DELETE FROM ledger_entries")


@pytest.mark.parametrize("change", ["NaN", "Infinity", "1.000000001", "1,000"])
def test_malformed_financial_amounts_are_unresolved(service: DeskService, change: str) -> None:
    text = (service.fixtures / "statement-v1.csv").read_text().replace("250000", change)
    rows = parse_statement(text, "synthetic")
    assert rows[0].fact is None


def test_backup_uses_sqlite_snapshot_and_includes_private_sources(
    service: DeskService, tmp_path: Path
) -> None:
    approve_sample(service)
    destination = tmp_path / "backup"
    service.store.backup(destination)
    with sqlite3.connect(destination / "kosh.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0] == 8
    assert len(list((destination / "sources").glob("*.csv"))) == 2


@pytest.mark.parametrize("through_symlink", [False, True])
def test_backup_refuses_source_book_descendants_before_creating_destination(
    service: DeskService, tmp_path: Path, through_symlink: bool
) -> None:
    parent = service.store.directory
    if through_symlink:
        parent = tmp_path / "book-alias"
        parent.symlink_to(service.store.directory, target_is_directory=True)
    destination = parent / "nested-backup"
    with pytest.raises(ValueError, match="outside the source book"):
        service.store.backup(destination)
    assert not destination.exists()


def test_acknowledged_cash_dispute_remains_in_valuation(service: DeskService) -> None:
    statement = (service.fixtures / "statement-v1.csv").read_text()
    snapshot = (service.fixtures / "snapshot-v1.csv").read_text().replace("123285", "123300")
    batch = service.stage(
        ImportRequest(name="Disputed cash", statement=statement, snapshot=snapshot)
    )
    for note in [
        "Reported cash differs; retain for review.",
        "Second review did not resolve the difference.",
    ]:
        service.acknowledge(batch.id, AcknowledgeRequest(issue_id="snapshot-row-2", note=note))
    service.approve(batch.id, ApprovalRequest(rows=[r.row for r in batch.rows]))
    desk = service.desk()
    assert desk.portfolio.cash.status == "conflicting"
    assert desk.portfolio.equity.status == "conflicting"
    assert "Second review" in desk.imports[0].acknowledgments["snapshot-row-2"]
    assert "Reported cash" in desk.imports[0].acknowledgments["snapshot-row-2"]
