"""Book-local durable task leases; abandoned generations are never replayed."""

import hashlib
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

from kosh.common import DomainError, now
from kosh.storage import SQLiteStore

ACTIVE = ("accepted", "context_loaded", "retrieving", "generating", "validating")


class AssistantJobs:
    def __init__(self, store: SQLiteStore, *, lease_seconds: int = 65) -> None:
        self.store = store
        self.lease_seconds = lease_seconds

    def begin(
        self, identity: str, book: str, question: str, *, request_digest: str | None = None
    ) -> None:
        with self.store.transaction() as db:
            # The task timeout is 45s; a 65s lease permits conservative crash recovery.
            cutoff = (datetime.now(UTC) - timedelta(seconds=self.lease_seconds)).isoformat()
            db.execute(
                "UPDATE assistant_jobs SET state='interrupted',updated_at=? "
                "WHERE state IN ('accepted','context_loaded','retrieving','generating',"
                "'validating') AND updated_at<?",
                (now(), cutoff),
            )
            if db.execute(
                "SELECT 1 FROM assistant_jobs WHERE id=? "
                "UNION ALL SELECT 1 FROM companion_answers WHERE id=?",
                (identity, identity),
            ).fetchone():
                raise DomainError("This assistant task already exists; inspect its saved result.")
            if db.execute(
                "SELECT 1 FROM assistant_jobs WHERE book=? AND state IN "
                "('accepted','context_loaded','retrieving','generating','validating')",
                (book,),
            ).fetchone():
                raise DomainError("Ask Kosh is busy with another task for this book.")
            db.execute(
                "INSERT INTO assistant_jobs VALUES(?,?,?,?,?,?)",
                (
                    identity,
                    book,
                    # New jobs bind the whole request, including its question, scope and consent.
                    request_digest or hashlib.sha256(question.encode()).hexdigest(),
                    "accepted",
                    now(),
                    now(),
                ),
            )

    def transition(self, identity: str, state: str, *, book: str | None = None) -> None:
        with self.store.transaction() as db:
            row = db.execute(
                "SELECT state,book,updated_at FROM assistant_jobs WHERE id=?", (identity,)
            ).fetchone()
            if not row or row[0] not in ACTIVE or (book is not None and row[1] != book):
                return
            cutoff = (datetime.now(UTC) - timedelta(seconds=self.lease_seconds)).isoformat()
            db.execute(
                "UPDATE assistant_jobs SET state=?,updated_at=? WHERE id=?",
                ("interrupted" if row[2] < cutoff else state, now(), identity),
            )

    def finish_reply(
        self, db: sqlite3.Connection, identity: str, book: str, binding: str | None, state: str
    ) -> None:
        """Settle the matching lease in the same transaction as its sole saved answer."""
        job = db.execute(
            "SELECT state,book,question_hash FROM assistant_jobs WHERE id=?", (identity,)
        ).fetchone()
        if not job and not binding:
            return
        if not job or not binding or (job[1], job[2]) != (book, binding):
            raise DomainError("This request identity belongs to a different task.")
        if job[0] == "cancelled":
            if state == "cancelled":
                return
            raise DomainError("The task was cancelled; its late result was not published.")
        self.require_active(db, identity)
        db.execute(
            "UPDATE assistant_jobs SET state=?,updated_at=? WHERE id=?", (state, now(), identity)
        )

    def require_active(self, db: sqlite3.Connection, identity: str | None) -> None:
        row = db.execute(
            "SELECT state,updated_at FROM assistant_jobs WHERE id=?", (identity,)
        ).fetchone()
        cutoff = (datetime.now(UTC) - timedelta(seconds=self.lease_seconds)).isoformat()
        if row is None or row[0] not in ACTIVE or row[1] < cutoff:
            raise DomainError("The assistant task is no longer active. No request was sent.")

    def cancelled(self, identity: str, *, book: str | None = None) -> bool:
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT state,book FROM assistant_jobs WHERE id=?", (identity,)
            ).fetchone()
        return bool(row and row[0] == "cancelled" and (book is None or row[1] == book))
