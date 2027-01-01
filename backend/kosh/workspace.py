"""Private device setup. One book per process; no pretend public account identity."""

import sqlite3
from contextlib import closing
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter
from pydantic import Field

from kosh import contracts as c
from kosh.common import DomainError, now
from kosh.desk import DeskService
from kosh.storage import decode, encode


class Workspace(c.Contract):
    book_id: str = Field(default_factory=lambda: uuid4().hex)
    selected_existing_goal_id: str | None = None
    revision: int = 0
    step: int = Field(default=0, ge=0, le=5)
    mode: Literal["unselected", "demo", "import", "existing"] = "unselected"
    attached: bool = False
    complete: bool = False
    goal_id: str | None = None
    purpose: str = Field(default="", max_length=100)
    target: str = ""
    months: int = Field(default=60, ge=1, le=600)
    monthly: str = ""
    constraints: str = Field(default="", max_length=500)
    memory_enabled: bool = True
    has_existing_book: bool = False


class SetupUpdate(c.Contract):
    selected_existing_goal_id: str | None = None
    expected_revision: int
    step: int = Field(ge=0, le=5)
    mode: Literal["unselected", "demo", "import", "existing"]
    attach_existing: bool = False
    purpose: str = Field(default="", max_length=100)
    target: str = Field(default="", max_length=40)
    months: int = Field(default=60, ge=1, le=600)
    monthly: str = Field(default="", max_length=40)
    constraints: str = Field(default="", max_length=500)


class SetGoal(c.Contract):
    expected_revision: int
    goal: c.GoalInput | None = None
    existing_goal_id: str | None = None


class MemoryUpdate(c.Contract):
    expected_revision: int
    constraints: str = Field(max_length=500)
    enabled: bool


def read_workspace(service: DeskService, db: sqlite3.Connection) -> Workspace:
    row = db.execute("SELECT revision,payload FROM workspace_state WHERE id=1").fetchone()
    state = Workspace.model_validate(decode(row["payload"])) if row else Workspace()
    state.has_existing_book = bool(
        db.execute("SELECT 1 FROM import_batches LIMIT 1").fetchone()
        or db.execute("SELECT 1 FROM goal_versions LIMIT 1").fetchone()
        or db.execute("SELECT 1 FROM journal_entries LIMIT 1").fetchone()
    )
    return state


def write_workspace(db: sqlite3.Connection, state: Workspace) -> Workspace:
    state.revision += 1
    db.execute(
        "INSERT INTO workspace_state VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET "
        "revision=excluded.revision,payload=excluded.payload",
        (state.revision, encode(state.model_dump())),
    )
    return state


def check_revision(state: Workspace, revision: int) -> None:
    if state.revision != revision:
        raise DomainError("Setup changed in another window. Refresh before continuing.")


def workspace_routes(service: DeskService) -> APIRouter:
    router = APIRouter(prefix="/api/workspace")

    @router.get("", response_model=Workspace)
    def get() -> Workspace:
        with closing(service.store.connect()) as db:
            return read_workspace(service, db)

    @router.post("", response_model=Workspace)
    def update(request: SetupUpdate) -> Workspace:
        with service.store.transaction() as db:
            state = read_workspace(service, db)
            check_revision(state, request.expected_revision)
            if state.complete:
                raise DomainError(
                    "Setup is complete. Revise a goal deliberately from goal history."
                )
            if request.step > state.step + 1:
                raise DomainError("Complete the current setup step first.")
            if state.mode != "unselected" and request.mode != state.mode:
                raise DomainError(
                    "This book's data choice is fixed. Use a separate book to try demo."
                )
            if (
                state.has_existing_book
                and state.mode == "unselected"
                and not state.attached
                and not request.attach_existing
            ):
                raise DomainError("Explicitly attach the existing local book before continuing.")
            if request.attach_existing and request.mode != "existing":
                raise DomainError("Existing records must be attached as an existing book.")
            if request.step >= 3 and not service.portfolio(db).approved_entries:
                raise DomainError("Read and approve supported records before choosing a goal.")
            state = state.model_copy(
                update={
                    **request.model_dump(exclude={"expected_revision", "attach_existing"}),
                    "attached": state.attached or request.attach_existing,
                }
            )
            return write_workspace(db, state)

    @router.post("/set-goal", response_model=Workspace)
    def finish(request: SetGoal) -> Workspace:
        with service.store.transaction() as db:
            state = read_workspace(service, db)
            # A retried completion is idempotent; it cannot approve another version.
            if state.complete:
                return state
            check_revision(state, request.expected_revision)
            if state.step != 5 or not service.portfolio(db).approved_entries:
                raise DomainError("Review the account and goal proposal before setting a goal.")
            if (request.goal is None) == (request.existing_goal_id is None):
                raise DomainError("Choose one reviewed proposal or an existing approved goal.")
            if request.existing_goal_id:
                goal = next(
                    (
                        g
                        for g in service.goals(db)
                        if g.id == request.existing_goal_id and g.approved_at
                    ),
                    None,
                )
                if not goal or not state.attached:
                    raise DomainError("The approved goal is not part of this attached book.")
            else:
                assert request.goal is not None
                if request.goal.expected_sequence is None or not request.goal.expected_dataset_hash:
                    raise DomainError("The reviewed valuation identity is required.")
                goal = service.create_goal_in_transaction(db, request.goal)
                db.execute("UPDATE goal_versions SET approved_at=? WHERE id=?", (now(), goal.id))
            state.goal_id, state.complete = goal.id, True
            state.purpose = goal.title
            return write_workspace(db, state)

    @router.post("/memory", response_model=Workspace)
    def memory(request: MemoryUpdate) -> Workspace:
        with service.store.transaction() as db:
            state = read_workspace(service, db)
            check_revision(state, request.expected_revision)
            if not state.complete:
                raise DomainError("Finish setup before editing assistant memory.")
            state.constraints = request.constraints
            state.memory_enabled = request.enabled
            return write_workspace(db, state)

    return router
