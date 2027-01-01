"""Final review regressions, with disposable source accounts and explicit clocks."""

from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from kosh.common import today
from kosh.main import create_app
from test_companion_product import ISIN, accept, source_csv, state


def test_old_account_units_cannot_be_hidden_by_new_account_snapshot(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path / "book")) as client:
        for account, observed in [("account-a", "2026-09-01"), ("account-b", today().isoformat())]:
            rows = [
                {
                    "account_id": account,
                    "original_id": f"holding-{account}",
                    "kind": "holding",
                    "instrument": ISIN,
                    "quantity": "10",
                    "price": "100",
                    "basis": "500",
                    "effective_at": observed,
                },
                {
                    "account_id": account,
                    "original_id": f"cash-{account}",
                    "kind": "cash",
                    "amount": "500",
                    "effective_at": today().isoformat(),
                },
            ]
            staged = client.post(
                "/api/companion/sources",
                json={
                    "text": source_csv(rows),
                    "provider": "canonical-csv",
                    "source_id": f"source-{account}",
                    "account_id": account,
                    "captured_at": datetime.now(UTC).isoformat(),
                },
                headers={"X-Kosh-Local": "1"},
            )
            assert staged.status_code == 200, staged.text
            approved = accept(client, staged.json())
            assert approved.status_code == 200, approved.text
        portfolio = state(client)["portfolio"]
        holding = portfolio["holdings"][0]
        assert holding["quantity"] == "20"
        assert holding["observed_at"] == "2026-09-01"
        assert holding["mark"]["status"] == "supported"
        assert holding["market_value"]["status"] == "stale"
        assert holding["unrealized"]["status"] == "stale"
        assert portfolio["equity"]["status"] == "stale"
        assert portfolio["cash"]["status"] == "supported"


def test_document_and_memory_deletion_flush_receipt_then_directory(
    tmp_path: Path, monkeypatch
) -> None:
    import os
    import stat

    from kosh.library import Library
    from kosh.storage import SQLiteStore
    from test_companion_assistant import approve, post, sampled
    from test_phase2 import document

    book = tmp_path / "book"
    with TestClient(create_app(book)) as client:
        current = approve(client, sampled(client))
        library = Library(SQLiteStore(book))
        source = library.ingest(document())
        flushed: list[str] = []
        fsync = os.fsync

        def record(descriptor: int) -> None:
            flushed.append("directory" if stat.S_ISDIR(os.fstat(descriptor).st_mode) else "file")
            fsync(descriptor)

        monkeypatch.setattr(os, "fsync", record)
        library.remove(source.id)
        assert flushed[-2:] == ["file", "directory"]
        flushed.clear()
        response = post(
            client,
            "/memory/erase",
            {
                "expected_revision": current["setup"]["revision"],
                "fields": ["note"],
                "confirm": True,
            },
        )
        assert response.status_code == 200, response.text
        assert flushed[-2:] == ["file", "directory"]


def test_private_staging_blocks_sample_until_explicit_discard(tmp_path: Path) -> None:
    from test_companion_product import post, sample, stage

    with TestClient(create_app(tmp_path / "book")) as client:
        staged = stage(
            client,
            [
                {
                    "kind": "holding",
                    "original_id": "real-h",
                    "instrument": ISIN,
                    "quantity": "10",
                    "price": "100",
                },
                {"kind": "cash", "original_id": "real-c", "amount": "500"},
            ],
        )
        assert staged.status_code == 200
        real = state(client)
        rejected_sample = post(
            client,
            "/sample",
            {"persona": "regular", "expected_revision": real["setup"]["revision"]},
        )
        assert rejected_sample.status_code == 422
        assert state(client)["portfolio"] == real["portfolio"]
        assert state(client)["setup"]["mode"] == "unselected"
        assert post(client, f"/sources/{staged.json()['id']}/discard", {}).status_code == 200
        before = sample(client)
        rejected = accept(client, staged.json())
        assert rejected.status_code == 422
        assert state(client)["portfolio"] == before["portfolio"]
        assert state(client)["setup"]["mode"] == "sample"


def test_staged_sample_batch_cannot_enter_a_book_that_became_real(tmp_path: Path) -> None:
    import pytest
    from kosh.common import DomainError
    from kosh.companion_contracts import SourceImport
    from kosh.companion_service import CompanionService
    from kosh.desk import DeskService
    from kosh.sources import canonical_csv_template
    from kosh.storage import SQLiteStore
    from test_companion_product import stage

    path = tmp_path / "book"
    with TestClient(create_app(path)) as client:
        service = CompanionService(DeskService(SQLiteStore(path)))
        pending = service.stage(
            SourceImport(
                text=canonical_csv_template(sample=True),
                provider="kosh-sample",
                source_id="Synthetic staged sample",
                account_id="sample-account",
                captured_at=datetime.now(UTC).isoformat(),
            ),
            sample=True,
        )
        staged = stage(
            client,
            [
                {
                    "kind": "holding",
                    "original_id": "real-h",
                    "instrument": ISIN,
                    "quantity": "10",
                    "price": "100",
                },
                {"kind": "cash", "original_id": "real-c", "amount": "500"},
            ],
        )
        before = accept(client, staged.json()).json()
        with pytest.raises(DomainError, match="separate"):
            service.approve_source(pending["id"], True)
        assert state(client)["portfolio"] == before["portfolio"]
        assert state(client)["setup"]["mode"] == "import"


def test_concurrent_goals_cannot_overreserve_same_observed_units(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from test_companion_product import post, sample, setup_step

    with TestClient(create_app(tmp_path / "book")) as client:
        observed = sample(client)
        profile = {**observed["setup"]["profile"], "purpose": "understand"}
        for step in (3, 4, 5):
            response = setup_step(client, step, profile=profile)
            assert response.status_code == 200
        current = state(client)
        finished = post(
            client,
            "/finish",
            {
                "expected_revision": current["setup"]["revision"],
                "profile": profile,
            },
        )
        assert finished.status_code == 200
        before = finished.json()
        payload = {
            "expected_revision": before["setup"]["revision"],
            "plan": {**before["plan"], "assignments": {"KOSH-EQUITY": "200"}, "cash": "0"},
            "profile": profile,
            "acknowledge_stale": True,
        }

        def approve(identity: str) -> int:
            return post(client, "/goals/approve", {**payload, "request_id": identity}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(approve, ["concurrent-goal-a", "concurrent-goal-b"]))
        assert sorted(responses) == [200, 422]
        after = state(client)
        assert len(after["goals"]) == 1
        assert after["goals"][0]["assignments"] == {"KOSH-EQUITY": "200"}
        assert after["portfolio"] == before["portfolio"]
