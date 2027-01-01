"""Durable generation exclusion and conservative restart behavior."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from kosh.assistant_jobs import AssistantJobs
from kosh.common import DomainError
from kosh.storage import SQLiteStore


def test_distinct_requests_cannot_race_into_same_book(tmp_path):
    store = SQLiteStore(tmp_path)

    def begin(i):
        try:
            AssistantJobs(store).begin(f"request-{i}", "book", "Synthetic question")
            return True
        except DomainError:
            return False

    with ThreadPoolExecutor(2) as workers:
        assert sum(workers.map(begin, range(2))) == 1


def test_cancel_is_terminal_and_duplicate_never_replays(tmp_path):
    store = SQLiteStore(tmp_path)
    jobs = AssistantJobs(store)
    jobs.begin("first", "book", "Synthetic question")
    jobs.transition("first", "generating")
    jobs.transition("first", "cancelled")
    jobs.transition("first", "completed")
    assert AssistantJobs(SQLiteStore(tmp_path)).cancelled("first")
    with pytest.raises(DomainError, match="already exists"):
        jobs.begin("first", "book", "Synthetic question")
    jobs.begin("second", "book", "Different question")


def test_expired_task_is_interrupted_not_replayed(tmp_path):
    store = SQLiteStore(tmp_path)
    jobs = AssistantJobs(store)
    jobs.begin("first", "book", "Synthetic question")
    with store.transaction() as db:
        db.execute("UPDATE assistant_jobs SET updated_at='2000-01-01T00:00:00+00:00'")
    AssistantJobs(SQLiteStore(tmp_path)).begin("second", "book", "Different question")
    with store.transaction() as db:
        assert (
            db.execute("SELECT state FROM assistant_jobs WHERE id='first'").fetchone()[0]
            == "interrupted"
        )


@pytest.mark.parametrize("terminal", ["cancelled", "interrupted", "completed", "failed"])
def test_final_dispatch_refuses_an_ended_job_after_pacing(tmp_path, terminal):
    from decimal import Decimal

    from kosh.model_gateway import ACTIVE_RESERVATION, ModelAllowance, ModelSettings
    from kosh.provider_config import GROQ_MODEL

    store = SQLiteStore(tmp_path)
    jobs = AssistantJobs(store)
    jobs.begin("pacing", "book", "Synthetic question")
    meter = ModelAllowance(store, ModelSettings(GROQ_MODEL, "", *([Decimal(0)] * 4)), jobs=jobs)
    meter.reserve("pacing", 1000)
    token = ACTIVE_RESERVATION.set("pacing")
    try:
        AssistantJobs(SQLiteStore(tmp_path)).transition("pacing", terminal)
        with pytest.raises(DomainError, match="no longer active"):
            meter.attempted()
        meter.finish("pacing")
        assert meter.status()["remaining_tokens"] == 100_000
    finally:
        ACTIVE_RESERVATION.reset(token)
