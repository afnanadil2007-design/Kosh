"""Explicit simulated user actions. No route accepts a source account execution target."""

from contextlib import closing
from typing import Any

from fastapi import APIRouter
from pydantic import Field

from kosh.common import DomainError, decimal
from kosh.contracts import Contract
from kosh.paper_adapter import LocalPaperAdapter
from kosh.paper_report import (
    OrderCheck,
    PracticeAccount,
    PracticeOrder,
    Side,
    account_report,
    order_check,
    order_report,
    practice_accounts,
)
from kosh.paper_risk import Policy
from kosh.paper_service import PaperService
from kosh.storage import SQLiteStore, decode


class PaperAccountInput(Contract):
    name: str = Field(min_length=1, max_length=80)
    experiment_id: str
    family: str = "sma"
    cash: str
    confirmed_simulation: bool
    request_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    max_open_positions: int = Field(default=10, ge=1, le=10, strict=True)


class PaperCheckInput(Contract):
    instrument: str = Field(min_length=1, max_length=100)
    side: Side
    quantity: str = Field(min_length=1, max_length=30)


class PaperOrderInput(Contract):
    request_id: str = Field(min_length=8, max_length=80)
    instrument: str = Field(min_length=1, max_length=100)
    side: str
    quantity: str
    as_of: str
    fixture: str = "fill"
    delay_polls: int = Field(default=0, ge=0, le=3)


class PaperHaltInput(Contract):
    halted: bool


class PracticeBook(Contract):
    accounts: list[PracticeAccount]


def paper_routes(store: SQLiteStore) -> APIRouter:
    router = APIRouter(prefix="/api/companion/paper")
    service, adapter = PaperService(store), LocalPaperAdapter(store)

    def report(account_id: str) -> PracticeAccount:
        return account_report(*service.snapshot(account_id))

    def book() -> PracticeBook:
        return PracticeBook(accounts=practice_accounts(service))

    @router.get("")
    def accounts() -> PracticeBook:
        return book()

    @router.post("")
    def create(payload: PaperAccountInput) -> PracticeAccount:
        if payload.confirmed_simulation is not True:
            raise DomainError("Explicitly confirm separate simulated funding first.")
        with closing(store.connect()) as db:
            run = db.execute(
                "SELECT * FROM companion_runs WHERE id=? AND status='completed'",
                (payload.experiment_id,),
            ).fetchone()
        if not run:
            raise DomainError("Choose a completed experiment belonging to this book.")
        result, specification = decode(run["result"]), decode(run["specification"])
        if payload.family not in {*result["families"], "baseline"}:
            raise DomainError("Choose a rule family recorded in this experiment.")
        dataset = specification["dataset_snapshot"]
        market_date = specification["end"]
        prices = {
            b["instrument"]: b["close"]
            for b in dataset["bars"]
            if b["date"] == market_date and b["instrument"] in specification["target_weights"]
        }
        if set(prices) != set(specification["target_weights"]):
            raise DomainError("The experiment is missing final recorded closes for paper funding.")
        account = service.create_account(
            payload.name,
            payload.cash,
            prices,
            market_date,
            policy=Policy(max_open_positions=payload.max_open_positions),
            funding_id=payload.request_id,
            steps=specification["quantity_steps"],
            strategy={
                "experiment_id": payload.experiment_id,
                "family": payload.family,
                "strategy_id": specification.get("strategy_id"),
                "definition": specification.get("strategy"),
                "dataset_hash": specification["dataset_hash"],
                "code_revision": specification["code_revision"],
                "synthetic": dataset["synthetic"],
            },
        )
        return report(account["id"])

    @router.get("/{account_id}")
    def account(account_id: str) -> PracticeAccount:
        return report(account_id)

    @router.post("/{account_id}/check")
    def check(account_id: str, payload: PaperCheckInput) -> OrderCheck:
        """Costs an order and runs the same risk check as placing it, without recording it."""
        units = decimal(payload.quantity)
        account, orders, decision = service.check(
            account_id, payload.instrument, payload.side, units
        )
        return order_check(account, orders, decision, payload.instrument, payload.side, units)

    @router.post("/{account_id}/orders")
    def submit(account_id: str, payload: PaperOrderInput) -> PracticeOrder:
        return order_report(service.submit(account_id, **payload.model_dump()))

    @router.post("/{account_id}/halt")
    def halt(account_id: str, payload: PaperHaltInput) -> PracticeAccount:
        service.set_halt(account_id, payload.halted)
        return report(account_id)

    @router.get("/orders/{order_id}")
    def inspect_order(order_id: str) -> dict[str, Any]:
        """The complete stored record of one order, with its fills."""
        return service.inspection(order_id)

    @router.post("/orders/{order_id}/cancel")
    def cancel(order_id: str) -> PracticeOrder:
        service.cancel(order_id)
        return order_report(service.order(order_id))

    @router.post("/orders/{order_id}/retry")
    def retry(order_id: str) -> PracticeOrder:
        service.retry(order_id)
        return order_report(service.order(order_id))

    @router.post("/update")
    def update() -> PracticeBook:
        """Sends waiting orders to the local simulator and records what it answers."""
        service.drain(adapter, limit=25)
        return book()

    return router
