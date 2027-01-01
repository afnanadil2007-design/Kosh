"""Book-local proposals are durable; only an explicit version-checked approval applies them."""

from contextlib import closing
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter

from kosh.common import DomainError, now
from kosh.companion_contracts import Profile, ProfileApproval
from kosh.companion_responses import ProfileRevision
from kosh.companion_service import CompanionService
from kosh.contracts import Contract
from kosh.storage import decode, encode


class MemoryProposalInput(ProfileApproval):
    pass


class ConfirmMemory(Contract):
    expected_revision: int


class MemoryProposalRecord(Contract):
    id: str
    base_revision: int
    created_at: str
    status: Literal["pending", "approved", "dismissed"]
    profile: Profile


class MemoryState(Contract):
    book_id: str
    profile_version: str
    goal_version: str | None
    confirmed: Profile | None
    source_date: str
    proposals: list[MemoryProposalRecord]


class MemoryExport(MemoryState):
    history: list[ProfileRevision]
    retention: str


def memory_snapshot(service: CompanionService) -> dict[str, Any]:
    current = service.state()
    profiles = current["profiles"]
    return {
        "book_id": current["setup"]["book_id"],
        "profile_version": profiles[0]["id"] if profiles else "unconfirmed",
        "goal_version": (current["active_goal"] or {}).get("id"),
        "confirmed": profiles[0]["profile"] if profiles else None,
        "source_date": current["as_of"],
    }


def memory_routes(service: CompanionService) -> APIRouter:
    router = APIRouter(prefix="/api/companion/memory")

    @router.get("", response_model=MemoryState)
    def inspect() -> dict[str, Any]:
        with closing(service.store.connect()) as db:
            proposals = [
                {
                    "id": row["id"],
                    "base_revision": row["base_revision"],
                    "created_at": row["created_at"],
                    "status": row["status"],
                    "profile": decode(row["payload"]),
                }
                for row in db.execute("SELECT * FROM memory_proposals ORDER BY rowid DESC LIMIT 20")
            ]
        return {**memory_snapshot(service), "proposals": proposals}

    @router.post("/proposals")
    def propose(payload: MemoryProposalInput) -> dict[str, str]:
        identity = uuid4().hex
        with service.store.transaction() as db:
            current = service.setup(db)
            service.check(current, payload.expected_revision)
            if not current.complete:
                raise DomainError("Confirm onboarding before proposing a preference change.")
            db.execute(
                "INSERT INTO memory_proposals VALUES(?,?,?,?,?)",
                (
                    identity,
                    current.revision,
                    now(),
                    "pending",
                    encode(payload.profile.model_dump()),
                ),
            )
        return {"id": identity, "status": "pending"}

    @router.post("/proposals/{identity}/approve")
    def approve(identity: str, payload: ConfirmMemory) -> dict[str, str]:
        with service.store.transaction() as db:
            current = service.setup(db)
            service.check(current, payload.expected_revision)
            row = db.execute("SELECT * FROM memory_proposals WHERE id=?", (identity,)).fetchone()
            if not row or row["status"] != "pending" or row["base_revision"] != current.revision:
                raise DomainError(
                    "This proposal is absent, already reviewed or stale. Review again."
                )
            current.profile = Profile.model_validate(decode(row["payload"]))
            db.execute(
                "INSERT INTO profile_versions VALUES(?,?,?,?)",
                (uuid4().hex, now(), current.goal_id, encode(current.profile.model_dump())),
            )
            service.write(db, current)
            db.execute("UPDATE memory_proposals SET status='approved' WHERE id=?", (identity,))
        return {"id": identity, "status": "approved"}

    @router.post("/proposals/{identity}/dismiss")
    def dismiss(identity: str) -> dict[str, str]:
        with service.store.transaction() as db:
            db.execute(
                "UPDATE memory_proposals SET status='dismissed' WHERE id=? AND status='pending'",
                (identity,),
            )
        return {"id": identity, "status": "dismissed"}

    @router.get("/export", response_model=MemoryExport)
    def export() -> dict[str, Any]:
        return {
            **inspect(),
            "history": service.state()["profiles"],
            "retention": "Selective preference/chat erasure removes active memory and cached "
            "answers. Financial approval snapshots remain; old backups may retain text. "
            "Restore with the latest external erasure receipts. No cloud synchronization.",
        }

    return router
