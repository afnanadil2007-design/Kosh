"""Durable, single-worker extraction with explicit preview before indexing."""

import asyncio
import hashlib
import os
import re
import sqlite3
import stat
from contextlib import ExitStack, closing, suppress
from pathlib import Path

from kosh.common import DomainError, now
from kosh.extraction import MAX_BYTES, decode_upload, extract
from kosh.research_contracts import ExtractionInput, ExtractionTask
from kosh.storage import SQLiteStore, decode, encode

ACTIVE = {"queued", "validating", "extracting"}


class ExtractionTasks:
    def __init__(self, store: SQLiteStore) -> None:
        self.store = store
        self.workers: set[asyncio.Task[None]] = set()
        with ExitStack() as lease, store.transaction() as db:
            interrupted = db.execute(
                "SELECT id,state,payload FROM extraction_tasks "
                "WHERE state IN ('queued','validating','extracting','indexing')"
            ).fetchall()
            if not interrupted or not self._claim_worker(lease):
                return
            for row in interrupted:
                value = ExtractionTask.model_validate(decode(row["payload"]))
                if (value.id, value.state) != (row["id"], row["state"]):
                    raise DomainError("Interrupted upload metadata is inconsistent.")
                value.state, value.error = (
                    "failed",
                    "Extraction was interrupted; upload again with a new request ID.",
                )
                db.execute(
                    "UPDATE extraction_tasks SET state=?,payload=? WHERE id=?",
                    (value.state, encode(value.model_dump()), value.id),
                )
                self._discard_original(db, value)

    def _claim_worker(self, lease: ExitStack) -> bool:
        # Reopening a book must not recover another process's live extraction.
        try:
            import fcntl

            fd = os.open(self.store.sources, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
            lease.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        except (ImportError, OSError) as exc:
            raise DomainError("The local upload directory cannot be locked safely.") from exc
        return True

    def get(self, identity: str) -> ExtractionTask:
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT payload FROM extraction_tasks WHERE id=?", (identity,)
            ).fetchone()
        if not row:
            raise DomainError("Document extraction task was not found in this book.")
        return ExtractionTask.model_validate(decode(row[0]))

    async def submit(self, request: ExtractionInput) -> ExtractionTask:
        data = decode_upload(request.filename, request.data_base64)
        digest = hashlib.sha256(data).hexdigest()
        task = ExtractionTask(
            id=request.request_id,
            filename=request.filename,
            state="queued",
            created_at=now(),
            original_hash=digest,
            byte_size=len(data),
        )
        path = self.store.sources / f"{digest}.upload"
        with ExitStack() as lease:
            existing = self._queue(task, data, path, lease)
            if existing:
                return existing
            worker = asyncio.create_task(self._run(task.id, path))
            self.workers.add(worker)
            held = lease.pop_all()
            worker.add_done_callback(lambda _: held.close())
            worker.add_done_callback(self.workers.discard)
        return task

    def _queue(
        self, task: ExtractionTask, data: bytes, path: Path, lease: ExitStack
    ) -> ExtractionTask | None:
        digest = task.original_hash
        with self.store.transaction() as db:
            previous = db.execute(
                "SELECT payload FROM extraction_tasks WHERE id=?", (task.id,)
            ).fetchone()
            if previous:
                existing = ExtractionTask.model_validate(decode(previous[0]))
                if existing.original_hash != digest or existing.filename != task.filename:
                    raise DomainError("This extraction request ID already names different bytes.")
                return existing
            duplicate = db.execute(
                "SELECT payload FROM extraction_tasks WHERE state IN ('ready','indexed') "
                "AND json_extract(payload,'$.original_hash')=?",
                (digest,),
            ).fetchone()
            if duplicate:
                existing = ExtractionTask.model_validate(decode(duplicate[0]))
                if existing.state == "ready":
                    return existing
                raise DomainError("This exact file is already in the local reference library.")
            if (
                self.workers
                or not self._claim_worker(lease)
                or db.execute(
                    "SELECT 1 FROM extraction_tasks "
                    "WHERE state IN ('queued','validating','extracting')"
                ).fetchone()
            ):
                raise DomainError(
                    "One document is already extracting in this book. Wait or cancel it."
                )
            if (
                db.execute("SELECT count(*) FROM extraction_tasks WHERE state='ready'").fetchone()[
                    0
                ]
                >= 20
            ):
                raise DomainError("Review or cancel a pending document before uploading another.")
            if not path.exists():
                with path.open("xb") as handle:
                    handle.write(data)
            db.execute(
                "INSERT INTO extraction_tasks VALUES(?,?,?,?)",
                (task.id, task.state, task.created_at, encode(task.model_dump())),
            )
        return None

    def _update(self, identity: str, **changes: object) -> ExtractionTask:
        with self.store.transaction() as db:
            row = db.execute(
                "SELECT payload FROM extraction_tasks WHERE id=?", (identity,)
            ).fetchone()
            task = ExtractionTask.model_validate(decode(row[0]))
            if task.state == "cancelled":
                return task
            task = ExtractionTask.model_validate({**task.model_dump(), **changes})
            db.execute(
                "UPDATE extraction_tasks SET state=?,payload=? WHERE id=?",
                (task.state, encode(task.model_dump()), task.id),
            )
            return task

    def _discard_original(self, db: sqlite3.Connection, task: ExtractionTask) -> None:
        digest = task.original_hash
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or not 0 < task.byte_size <= MAX_BYTES:
            return
        referenced = db.execute(
            "SELECT 1 FROM extraction_tasks WHERE state NOT IN ('failed','cancelled') "
            "AND json_extract(payload,'$.original_hash')=? UNION ALL "
            "SELECT 1 FROM source_documents WHERE json_extract(payload,'$.original_hash')=? "
            "LIMIT 1",
            (digest, digest),
        ).fetchone()
        if referenced:
            return
        # A restored or replaced file may no longer match this task.
        name = f"{digest}.upload"
        with suppress(FileNotFoundError), ExitStack() as stack:
            root = os.open(self.store.sources, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
            stack.callback(os.close, root)
            info = os.stat(name, dir_fd=root, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_size != task.byte_size:
                return
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
            with os.fdopen(fd, "rb") as handle:
                if not os.path.samestat(info, os.fstat(fd)):
                    return
                if hashlib.sha256(handle.read(MAX_BYTES + 1)).hexdigest() != digest:
                    return
                if os.path.samestat(info, os.stat(name, dir_fd=root, follow_symlinks=False)):
                    os.unlink(name, dir_fd=root)

    def _extract_original(self, task: ExtractionTask, path: Path) -> tuple[str, str, list[str]]:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise DomainError("The local upload must be a regular file.")
            original = handle.read(MAX_BYTES + 1)
        if (
            len(original) != task.byte_size
            or hashlib.sha256(original).hexdigest() != task.original_hash
        ):
            raise DomainError("The local upload contents changed. Choose the file again.")
        return extract(task.filename, original)

    async def _run(self, identity: str, path: Path) -> None:
        try:
            task = self._update(identity, state="validating")
            if task.state == "cancelled":
                return
            task = self._update(identity, state="extracting")
            if task.state == "cancelled":
                return
            text, mime, warnings = await asyncio.to_thread(self._extract_original, task, path)
            self._update(identity, state="ready", content=text, mime=mime, warnings=warnings)
        except DomainError as exc:
            self._update(identity, state="failed", error=str(exc))
        except Exception:
            self._update(
                identity,
                state="failed",
                error="Local extraction failed. Use a supported text export.",
            )
        finally:
            completed = self.get(identity)
            if completed.state in {"cancelled", "failed"}:
                with self.store.transaction() as db:
                    self._discard_original(db, completed)

    def cancel(self, identity: str) -> ExtractionTask:
        with self.store.transaction() as db:
            task = self.get(identity)
            if task.state == "indexed":
                return task
            if task.state in {"failed", "cancelled"}:
                self._discard_original(db, task)
                return task
            task.state, task.content = "cancelled", None
            db.execute(
                "UPDATE extraction_tasks SET state=?,payload=? WHERE id=?",
                (task.state, encode(task.model_dump()), task.id),
            )
            self._discard_original(db, task)
        return task
