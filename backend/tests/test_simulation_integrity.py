"""Return rounding and run admission on fictional, disposable books."""

import asyncio
from decimal import Decimal
from threading import Event

import pytest
from kosh import experiments
from kosh.common import DomainError
from kosh.companion_contracts import RunInput
from kosh.companion_service import CompanionService
from kosh.desk import DeskService
from kosh.period_return import measure_closes
from kosh.sources import CSV_FIELDS, parse_observation_csv
from kosh.storage import SQLiteStore


def closes(middle, last, deposit="0", first="500", opening_cash=100):
    rows = [",".join(CSV_FIELDS)]
    for day, price in enumerate((first, middle, last), 1):
        base = f"kosh-observation-v1,{day}"
        date = f"history,2026-01-0{day}"
        cash = opening_cash if day == 1 else opening_cash + Decimal(deposit)
        rows.append(f"{base}h,{date},holding,KOSH-A,1,,,INR,,{price}")
        rows.append(f"{base}c,{date},cash,,,{cash},,INR,,")
        if deposit != "0" and day == 2:
            rows.append(f"{base}d,{date},deposit,,,{deposit},,INR,,")
    batch = parse_observation_csv(
        "\n".join(rows),
        provider="fictional",
        source_id="test",
        captured_at="2026-01-04T00:00:00Z",
        import_batch="history",
        sample=True,
    )
    return measure_closes(list(batch.observations))


@pytest.mark.parametrize("middle", ["500.04", "500.05"])
def test_no_flow_closes_do_not_change_half_even_rounding(middle):
    assert closes(middle, "499.97").return_pct == "0.00"  # −0.005%
    assert closes(middle, "500.09").return_pct == "0.02"  # +0.015%


def test_round_only_after_linking_transfer_boundaries():
    # 500.01 / 600 × 1199.94 / 1000.02 = 19999 / 20000.
    result = closes("400.01", "599.93", deposit="500.01")
    assert result.return_pct == "0.00" and result.net_flow == "500.01"


def test_no_flow_intermediate_closes_still_enforce_the_factor_limit():
    assert closes("100000001", "0.02", first="0.01", opening_cash=0) is None


@pytest.fixture
def studio(tmp_path):
    service = CompanionService(DeskService(SQLiteStore(tmp_path / "book")))
    service.sample("regular", 0)
    return service


def request(identity="original"):
    return RunInput(request_id=identity, target_weights={"KOSH-EQUITY": "1"})


def test_retry_requires_same_book_revision_even_without_snapshot(studio):
    original = asyncio.run(experiments.run_experiment(studio, request()))
    assert original["status"] == "completed"
    with studio.store.transaction() as db:
        studio.write(db, studio.setup(db))
    for snapshot in (None, studio.state(assistant=True)):
        with pytest.raises(DomainError, match="different configuration"):
            asyncio.run(experiments.run_experiment(studio, request(), snapshot=snapshot))
    assert len(studio.state()["runs"]) == 1


@pytest.mark.parametrize("cancel", [True, False])
def test_worker_holds_slot_until_stopped(studio, monkeypatch, cancel):
    entered, release = Event(), Event()
    wait_for = asyncio.wait_for

    def blocked(*args):
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
        return {"late": True}

    async def expire(work, timeout):
        pending = asyncio.ensure_future(work)
        assert await asyncio.to_thread(entered.wait, 3)
        return await wait_for(pending, timeout=0)

    async def interrupt():
        try:
            if cancel:
                task = asyncio.create_task(experiments.run_experiment(studio, request()))
                assert await asyncio.to_thread(entered.wait, 3)
                with studio.store.transaction() as db:
                    db.execute("UPDATE companion_runs SET created_at='2000-01-01'")
                retry = await experiments.run_experiment(studio, request())
                assert retry["status"] == "running"
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                with monkeypatch.context() as patch:
                    patch.setattr(asyncio, "wait_for", expire)
                    failed = await experiments.run_experiment(studio, request())
                assert failed["status"] == "failed" and "20-second" in failed["error"]
            with pytest.raises(DomainError, match="already running"):
                await experiments.run_experiment(studio, request("next-run"))
        finally:
            release.set()

    monkeypatch.setattr(experiments, "run_comparison", blocked)
    asyncio.run(interrupt())
    (saved,) = studio.state()["runs"]
    assert saved["status"] == ("cancelled" if cancel else "failed")
    assert saved["report"] is None
    next_run = asyncio.run(experiments.run_experiment(studio, request("next-run")))
    assert next_run["status"] == "completed"


def test_abandoned_run_does_not_stay_running_on_retry(studio):
    asyncio.run(experiments.run_experiment(studio, request()))
    with studio.store.transaction() as db:
        db.execute(
            "INSERT INTO companion_runs SELECT 'old', 'abandoned', '2000-01-01', 'running', "
            "specification, NULL, NULL FROM companion_runs"
        )
    recovered = asyncio.run(experiments.run_experiment(studio, request("abandoned")))
    assert recovered["status"] == "failed" and "interrupted" in recovered["error"]
    assert recovered["result"] is None


def test_dispatch_failure_releases_slot_and_records_safe_failure(studio, monkeypatch):
    def unavailable(*args):
        raise RuntimeError("executor details")

    async def dispatch():
        with monkeypatch.context() as patch:
            patch.setattr(asyncio.get_running_loop(), "run_in_executor", unavailable)
            return await experiments.run_experiment(studio, request())

    failed = asyncio.run(dispatch())
    assert failed["status"] == "failed" and "executor details" not in failed["error"]
    retry = asyncio.run(experiments.run_experiment(studio, request("new-attempt")))
    assert retry["status"] == "completed"
