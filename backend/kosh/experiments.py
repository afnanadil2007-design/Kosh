"""One validated local simulation service for Studio and the fictional chat example."""

import asyncio
import hashlib
import json
import os
from contextlib import ExitStack, closing
from dataclasses import asdict
from pathlib import Path
from typing import Any

from kosh import companion_contracts as cc
from kosh.common import DomainError, now
from kosh.companion_service import CompanionService, uid
from kosh.portfolio_lab import (
    ENGINE_VERSION,
    Cashflow,
    Dataset,
    PortfolioSpec,
    PriceBar,
    run_comparison,
    synthetic_dataset,
)
from kosh.storage import decode, encode


def _claim_slot(directory: Path, slot: ExitStack) -> bool:
    """Keep admission scoped to one book across processes, independently of SQLite writes."""
    try:
        import fcntl

        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        slot.callback(os.close, descriptor)
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    except (ImportError, OSError) as exc:
        raise DomainError("Cannot safely lock this book for a comparison.") from exc
    return True


def practice_inputs(book_id: str, revision: int, turn_id: str) -> cc.RunInput:
    """Frozen Studio defaults. No DSL, custom holdings, goal or external fetch."""
    sessions = synthetic_dataset().sessions
    first = 100
    request = hashlib.sha256(
        encode([book_id, revision, turn_id, "practice-v1"]).encode()
    ).hexdigest()
    return cc.RunInput(
        request_id="practice_" + request,
        start=sessions[first],
        end=sessions[-1],
        as_of=sessions[-1],
        validation_start=sessions[first + (len(sessions) - first) * 7 // 10],
        target_weights={"KOSH-EQUITY": "0.7", "KOSH-GOLD": "0.3"},
    )


def get_dataset(service: CompanionService, identity: str) -> Dataset:
    if identity == "sample":
        return synthetic_dataset(["KOSH-EQUITY", "KOSH-GOLD"])
    with closing(service.store.connect()) as db:
        row = db.execute(
            "SELECT payload FROM companion_datasets WHERE id=?", (identity,)
        ).fetchone()
    if not row:
        raise DomainError("Daily dataset is not available in this book.")
    data = decode(row[0])
    return Dataset(
        **{
            **data,
            "bars": tuple(PriceBar(**b) for b in data["bars"]),
            "sessions": tuple(data["sessions"]),
        }
    )


async def run_experiment(
    service: CompanionService, payload: cc.RunInput, *, snapshot: dict[str, Any] | None = None
) -> dict[str, Any]:
    current = snapshot or service.state(assistant=True)
    if payload.goal_id and not any(g["id"] == payload.goal_id for g in current["goals"]):
        raise DomainError("Selected goal does not belong to this book.")
    known = {h["instrument"] for h in current["portfolio"]["holdings"]}
    if set(payload.target_weights) - known:
        raise DomainError("Choose assets observed in this portfolio.")
    if not payload.target_weights:
        raise DomainError("Select at least one held asset and its weight.")
    dataset = get_dataset(service, payload.dataset_id)
    if dataset.synthetic and not current["sample"]:
        raise DomainError(
            "Synthetic execution data belongs only to a clearly labelled sample book."
        )
    if payload.strategy_id:
        with closing(service.store.connect()) as db:
            row = db.execute(
                "SELECT payload FROM companion_snapshots WHERE kind='strategy' AND id=?",
                (payload.strategy_id,),
            ).fetchone()
        if not row:
            raise DomainError("Confirm a strategy version belonging to this book first.")
        approved = decode(row[0])["definition"]
        if payload.strategy is not None and payload.strategy != approved:
            raise DomainError("Rules changed after confirmation; confirm a new version.")
        payload = payload.model_copy(update={"strategy": approved})
    elif payload.strategy is not None:
        raise DomainError("Confirm the rule definition before running an experiment.")
    source_hash = hashlib.sha256(
        b"".join(
            Path(__file__).with_name(name).read_bytes()
            for name in (
                "common.py",
                "portfolio_lab.py",
                "strategy_dsl.py",
                "portfolio_metrics.py",
            )
        )
    ).hexdigest()
    spec = PortfolioSpec(
        **payload.model_dump(exclude={"dataset_id", "request_id", "cashflows", "strategy_id"}),
        cashflows=tuple(Cashflow(**c.model_dump()) for c in payload.cashflows),
        code_revision=f"{ENGINE_VERSION}:sha256:{source_hash}",
    )
    identity = uid()
    parameters = asdict(spec)
    specification = {
        **parameters,
        "strategy_id": payload.strategy_id,
        "dataset_id": payload.dataset_id,
        "dataset_hash": hashlib.sha256(encode(asdict(dataset)).encode()).hexdigest(),
        "dataset_snapshot": asdict(dataset),
        "portfolio_snapshot": current["portfolio"],
        "book_id": current["setup"]["book_id"],
        "book_revision": current["setup"]["revision"],
    }
    with ExitStack() as slot:
        with service.store.transaction() as db:
            setup = service.setup(db)
            if (setup.book_id, setup.revision) != (
                specification["book_id"],
                specification["book_revision"],
            ):
                raise DomainError("This book changed. Review the experiment again.")
            claimed = _claim_slot(service.store.directory, slot)
            if claimed:
                db.execute(
                    "UPDATE companion_runs SET status='failed', error=? WHERE status='running' "
                    "AND julianday(created_at) < julianday('now','-30 seconds')",
                    ("Comparison interrupted. Review the inputs and start a new run.",),
                )
            saved = db.execute(
                "SELECT * FROM companion_runs WHERE request_id=?", (payload.request_id,)
            ).fetchone()
            if saved:
                previous = decode(saved["specification"])
                comparable = {key: previous.get(key) for key in parameters}
                if (
                    json.dumps(comparable, sort_keys=True) != json.dumps(parameters, sort_keys=True)
                    or previous.get("strategy_id") != payload.strategy_id
                    or previous["dataset_id"] != payload.dataset_id
                    or previous.get("dataset_hash") != specification["dataset_hash"]
                    or previous.get("book_id") != setup.book_id
                    or previous.get("book_revision") != setup.revision
                ):
                    raise DomainError(
                        "This experiment request ID already identifies a different "
                        "configuration. Use a new request ID after review."
                    )
                return {
                    "id": saved["id"],
                    "status": saved["status"],
                    "created_at": saved["created_at"],
                    "specification": previous,
                    "result": decode(saved["result"]) if saved["result"] else None,
                    "error": saved["error"],
                }
            if (
                not claimed
                or db.execute("SELECT 1 FROM companion_runs WHERE status='running'").fetchone()
            ):
                raise DomainError("A comparison is already running. Wait for it to finish.")
            db.execute(
                "INSERT INTO companion_runs VALUES(?,?,?,?,?,?,?)",
                (identity, payload.request_id, now(), "running", encode(specification), None, None),
            )
        result, error = None, None
        worker = None
        try:
            worker = asyncio.get_running_loop().run_in_executor(None, run_comparison, spec, dataset)
            result = await asyncio.wait_for(asyncio.shield(worker), 20)
        except asyncio.CancelledError:
            with service.store.transaction() as db:
                db.execute(
                    "UPDATE companion_runs SET status='cancelled',error=? WHERE id=?",
                    ("Cancelled; no financial state changed.", identity),
                )
            raise
        except (DomainError, TimeoutError) as exc:
            error = str(exc) or "Experiment exceeded the 20-second limit."
        except Exception:
            error = "The comparison could not finish. Check the selected inputs."
        finally:
            if worker is not None and not worker.done():
                # Cancelling the waiter cannot stop CPU work already running in a thread.
                held = slot.pop_all()

                def release(done: asyncio.Future[dict[str, object]]) -> None:
                    held.close()
                    if not done.cancelled():
                        done.exception()

                worker.add_done_callback(release)
        with service.store.transaction() as db:
            latest = service.setup(db)
            if (latest.book_id, latest.revision) != (setup.book_id, setup.revision):
                error = "Book changed during the comparison. Review inputs and try again."
                result = None
            db.execute(
                "UPDATE companion_runs SET status=?,result=?,error=? WHERE id=?",
                (
                    "failed" if error else "completed",
                    encode(result) if result else None,
                    error,
                    identity,
                ),
            )
            created_at = db.execute(
                "SELECT created_at FROM companion_runs WHERE id=?", (identity,)
            ).fetchone()[0]
    return {
        "id": identity,
        "status": "failed" if error else "completed",
        "created_at": created_at,
        "specification": specification,
        "result": result,
        "error": error,
    }
