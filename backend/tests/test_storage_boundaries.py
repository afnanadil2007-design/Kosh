"""Commit-time separation of financial records and document-derived state."""

import asyncio
import base64
from contextlib import closing
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from kosh.common import DomainError, now
from kosh.companion_contracts import SourceImport
from kosh.companion_service import CompanionService
from kosh.contracts import ApprovalRequest
from kosh.desk import DeskService
from kosh.extraction_tasks import ExtractionTasks
from kosh.library import Library
from kosh.main import create_app
from kosh.research_contracts import ExtractionInput, ExtractionTask
from kosh.sources import canonical_csv_template
from test_companion_assistant import ask, sampled
from test_imports import stage
from test_phase2 import document


@pytest.mark.parametrize("ledger_first", [False, True])
def test_only_one_staged_record_type_can_be_approved(service: DeskService, ledger_first: bool):
    companion = CompanionService(service)
    legacy = stage(service)
    approval = ApprovalRequest(rows=[row.row for row in legacy.rows])
    batch = companion.stage(
        SourceImport(
            text=canonical_csv_template(sample=True),
            source_id="fictional",
            account_id="sample-account",
            captured_at="2026-10-27T00:00:00Z",
        ),
        sample=True,
    )
    if ledger_first:
        service.approve(legacy.id, approval)
        with pytest.raises(DomainError, match="separate"):
            companion.approve_source(batch["id"], True)
    else:
        companion.approve_source(batch["id"], True)
        with pytest.raises(DomainError, match="separate"):
            service.approve(legacy.id, approval)
    with closing(service.store.connect()) as db:
        assert bool(service.facts(db)) is ledger_first
        assert bool(companion.observations(db)) is not ledger_first
        assert service.batches(db)[0].status == ("approved" if ledger_first else "staged")
        assert companion.sources(db)[0]["status"] == ("staged" if ledger_first else "approved")


def test_removal_purges_cached_answer_but_preserves_history(service: DeskService):
    library = Library(service.store)
    with TestClient(create_app(service.store.directory)) as client:
        state = sampled(client)
        source = library.ingest(document(content="Zircon is a synthetic reference marker."))
        answer = ask(client, state, question="What does my document say about zircon?").json()
        assert answer["citations"][0]["passage_id"] == f"{source.id}:p1"
        with closing(service.store.connect()) as db:
            cached = "SELECT 1 FROM explanation_cache WHERE answer_id=?"
            assert db.execute(cached, (answer["id"],)).fetchone()
            library.remove(source.id)
            assert not db.execute(cached, (answer["id"],)).fetchone()
            saved = "SELECT 1 FROM companion_answers WHERE id=?"
            assert db.execute(saved, (answer["id"],)).fetchone()


def test_one_index_delete_for_multiple_passages(service: DeskService, monkeypatch):
    library = Library(service.store)
    removed = library.ingest(document())
    kept = library.ingest(document(source_key="other-source"))
    statements = []
    connect = service.store.connect

    def traced_connection():
        db = connect()
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(service.store, "connect", traced_connection)
    library.remove(removed.id)
    with closing(connect()) as db:
        remaining = {row[0] for row in db.execute("SELECT passage_id FROM passage_search")}
        assert remaining == {f"{kept.id}:p1", f"{kept.id}:p2"}
    assert sum(sql.startswith("DELETE FROM passage_search ") for sql in statements) == 1


def test_another_app_opening_does_not_interrupt_an_active_upload(service: DeskService):
    tasks = ExtractionTasks(service.store)
    request = ExtractionInput(
        request_id="active-upload",
        filename="fiction.txt",
        data_base64=base64.b64encode(b"A fictional observation for a second window.").decode(),
    )

    async def run():
        task = await tasks.submit(request)
        status = ExtractionTasks(service.store).get(task.id).state
        await asyncio.gather(*tasks.workers)
        assert status == "queued"
        assert tasks.get(task.id).state == "ready"
        assert (service.store.sources / f"{task.original_hash}.upload").is_file()

    asyncio.run(run())


@pytest.mark.parametrize("case", ["orphan", "shared", "changed", "symlink", "outside", "mismatch"])
def test_interrupted_upload_only_erases_its_unshared_original(service: DeskService, case: str):
    store = service.store
    data = b"A fictional interrupted upload."
    digest = sha256(data).hexdigest()
    original = store.sources / f"{digest}.upload"
    untouched = store.directory / "keep.upload"
    untouched.write_bytes(data)
    if case == "outside":
        digest = "../keep"
    elif case == "symlink":
        original.symlink_to(untouched)
    else:
        original.write_bytes(data if case != "changed" else b"x" * len(data))
    interrupted = ExtractionTask(
        id="interrupted",
        state="extracting",
        created_at=now(),
        filename="fiction.txt",
        byte_size=len(data),
        original_hash=digest,
    )
    tasks = [interrupted]
    if case == "shared":
        tasks.append(interrupted.model_copy(update={"id": "other", "state": "ready"}))
    with store.transaction() as db:
        db.executemany(
            "INSERT INTO extraction_tasks VALUES(?,?,?,?)",
            [(t.id, t.state, t.created_at, t.model_dump_json()) for t in tasks],
        )
        if case == "mismatch":
            db.execute("UPDATE extraction_tasks SET id='another'")
    if case == "mismatch":
        with pytest.raises(DomainError, match="inconsistent"):
            ExtractionTasks(store)
        assert original.read_bytes() == data
        return
    reopened = ExtractionTasks(store)
    assert reopened.get(interrupted.id).state == "failed"
    assert original.exists() == (case not in {"orphan", "outside"})
    assert reopened.cancel(interrupted.id).state == "failed"
    assert untouched.read_bytes() == data
    if case == "symlink":
        assert original.is_symlink()
    if case == "shared":
        assert reopened.get("other").state == "ready"
        assert original.read_bytes() == data
