"""Isolated paper authority: intents/reservations, leases and atomic fill accounting.

SQLite BEGIN IMMEDIATE serializes approval with reservations and fill posting. Adapter
acceptance is a separate durable boundary. Delivery is at-least-once, with stable intent
and fill identities; no universal exactly-once external effects are claimed.
"""

import hashlib
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from typing import Any, cast
from uuid import uuid4

from kosh.common import DomainError, day, decimal, now, today
from kosh.paper_adapter import LocalPaperAdapter
from kosh.paper_risk import AccountState, PendingOrder, Policy, Proposal, assess
from kosh.storage import SQLiteStore, decode, encode

TERMINAL = {"filled", "refused", "cancelled"}
FIXTURES = {"fill", "partial", "timeout_after_accept", "refuse", "delay"}


def uid() -> str:
    return str(uuid4())


def internal_decimal(value: str) -> Decimal:
    """Derived fees/cash retain precision beyond the eight-place user-input limit."""
    try:
        result = Decimal(value)
    except (InvalidOperation, TypeError) as exc:
        raise DomainError("Invalid internal paper amount.") from exc
    if not result.is_finite() or abs(result) > Decimal("1e12"):
        raise DomainError("Invalid internal paper amount.")
    return result


class PaperService:
    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    def create_account(
        self,
        name: str,
        cash: str,
        prices: dict[str, str],
        market_date: str,
        *,
        steps: dict[str, str] | None = None,
        policy: Policy | None = None,
        strategy: dict[str, Any] | None = None,
        funding_id: str | None = None,
    ) -> dict[str, Any]:
        policy = policy or Policy()
        day(market_date)
        amount = decimal(cash)
        if (
            not 0 < amount <= 100000000
            or not 1 <= len(prices) <= 10
            or not 1 <= len(name.strip()) <= 80
        ):
            raise DomainError(
                "Name a paper account, supply INR cash up to 10 crore and one to ten assets."
            )
        normalized_steps = {}
        for asset, price in prices.items():
            if not asset or len(asset) > 100 or decimal(price) <= 0:
                raise DomainError("Supply bounded instrument identities and positive prices.")
            step = decimal((steps or {}).get(asset, "1"))
            if step not in {Decimal(1), Decimal(".1"), Decimal(".01"), Decimal(".001")}:
                raise DomainError("Unsupported unit increment.")
            normalized_steps[asset] = str(step)
        for value in (
            policy.max_position_fraction,
            policy.max_gross_fraction,
            policy.max_drawdown_fraction,
        ):
            if not value.is_finite() or not 0 < value <= 1:
                raise DomainError(
                    "Paper exposure/drawdown fractions must be greater than zero and at most one."
                )
        if not 0 <= policy.fee_bps <= 100 or not 0 < policy.max_order_notional <= 100000000:
            raise DomainError("Invalid paper fee or order policy.")
        if type(policy.max_open_positions) is not int or not 1 <= policy.max_open_positions <= 10:
            raise DomainError("Paper maximum open positions must be an integer from one to ten.")
        account = {
            "id": f"paper-{funding_id or uid()}",
            "name": name.strip(),
            "cash": str(amount),
            "initial_cash": str(amount),
            "positions": {},
            "prices": prices,
            "steps": normalized_steps,
            "market_date": market_date,
            "currency": "INR",
            "high_water": str(amount),
            "policy": {
                k: str(v) if isinstance(v, Decimal) else v for k, v in asdict(policy).items()
            },
            "strategy": strategy,
            "created_at": now(),
            "mode": "local-historical-paper",
        }
        if funding_id:
            account["funding_fingerprint"] = hashlib.sha256(
                encode(
                    {key: value for key, value in account.items() if key != "created_at"}
                ).encode()
            ).hexdigest()
        with self.store.transaction() as db:
            if funding_id:
                row = db.execute(
                    "SELECT payload FROM paper_accounts WHERE id=?", (account["id"],)
                ).fetchone()
                if row:
                    existing = cast(dict[str, Any], decode(row[0]))
                    if existing.get("funding_fingerprint") != account["funding_fingerprint"]:
                        raise DomainError(
                            "This funding request already created a different paper account."
                        )
                    return existing
            db.execute("INSERT INTO paper_accounts VALUES(?,?)", (account["id"], encode(account)))
            self._event(
                db,
                f"account:{account['id']}",
                {"kind": "funded_simulated_cash", "account": account},
            )
        return account

    def _account(self, db: sqlite3.Connection, identity: str) -> dict[str, Any]:
        row = db.execute("SELECT payload FROM paper_accounts WHERE id=?", (identity,)).fetchone()
        if not row:
            raise DomainError("Select an isolated paper account belonging to this book.")
        return cast(dict[str, Any], decode(row[0]))

    def account(self, identity: str) -> dict[str, Any]:
        with closing(self.store.connect()) as db:
            return self._account(db, identity)

    def accounts(self) -> list[dict[str, Any]]:
        with closing(self.store.connect()) as db:
            return [
                decode(r[0])
                for r in db.execute("SELECT payload FROM paper_accounts ORDER BY rowid DESC")
            ]

    def _order(self, db: sqlite3.Connection, identity: str) -> dict[str, Any]:
        row = db.execute("SELECT * FROM paper_orders WHERE id=?", (identity,)).fetchone()
        if not row:
            raise DomainError("Paper order does not belong to this book.")
        job = db.execute(
            "SELECT status FROM paper_jobs WHERE target=? AND kind IN ('dispatch','cancel') "
            "ORDER BY CASE WHEN status='exhausted' THEN 0 ELSE 1 END LIMIT 1",
            (identity,),
        ).fetchone()
        cancellation = db.execute(
            "SELECT 1 FROM paper_jobs WHERE id=?", (f"cancel:{identity}",)
        ).fetchone()
        stopped = db.execute(
            "SELECT payload FROM paper_events WHERE id=?", (f"dispatch-refused:{identity}",)
        ).fetchone()
        return {
            "cancellation_requested": bool(cancellation),
            "recovery_status": job[0] if job else None,
            "final_decision": decode(stopped[0])["decision"] if stopped else None,
            **decode(row["payload"]),
            "status": row["status"],
            "filled_quantity": row["filled_quantity"],
        }

    def order(self, identity: str) -> dict[str, Any]:
        with closing(self.store.connect()) as db:
            return self._order(db, identity)

    def inspection(self, identity: str) -> dict[str, Any]:
        """Read one consistent current order/account snapshot and bounded posted fills."""
        with closing(self.store.connect()) as db:
            db.execute("BEGIN")
            order = self._order(db, identity)
            account = self._account(db, order["account_id"])
            count = db.execute(
                "SELECT COUNT(*) FROM paper_fills WHERE order_id=?", (identity,)
            ).fetchone()[0]
            fills = [
                decode(row[0])
                for row in db.execute(
                    "SELECT payload FROM paper_fills WHERE order_id=? ORDER BY rowid LIMIT 20",
                    (identity,),
                )
            ]
        return {
            "as_of": today().isoformat(),
            "order": order,
            "account": account,
            "fills": fills,
            "fill_count": count,
            "fills_truncated": count > len(fills),
        }

    def _orders(self, db: sqlite3.Connection, account_id: str) -> list[dict[str, Any]]:
        return [
            self._order(db, r[0])
            for r in db.execute(
                "SELECT id FROM paper_orders WHERE account_id=? ORDER BY rowid DESC", (account_id,)
            )
        ]

    def orders(self, account_id: str) -> list[dict[str, Any]]:
        with closing(self.store.connect()) as db:
            self._account(db, account_id)
            return self._orders(db, account_id)

    def snapshot(self, account_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """An account and its orders, both from the same moment."""
        with closing(self.store.connect()) as db:
            db.execute("BEGIN")
            return self._account(db, account_id), self._orders(db, account_id)

    def _decision(
        self,
        db: sqlite3.Connection,
        account: dict[str, Any],
        proposal: Proposal,
        as_of: str,
        exclude: str = "",
    ) -> dict[str, Any]:
        state = AccountState(
            internal_decimal(account["cash"]),
            {a: decimal(q) for a, q in account["positions"].items()},
            {a: decimal(p) for a, p in account["prices"].items()},
            {a: decimal(q) for a, q in account["steps"].items()},
            account["market_date"],
            decimal(account["high_water"]),
        )
        pending = []
        for row in db.execute(
            "SELECT * FROM paper_orders WHERE account_id=? "
            "AND status NOT IN ('filled','refused','cancelled') AND id != ?",
            (account["id"], exclude),
        ):
            p = decode(row["payload"])
            remaining = decimal(p["quantity"]) - decimal(row["filled_quantity"])
            pending.append(
                PendingOrder(
                    p["instrument"],
                    p["side"],
                    remaining,
                    decimal(p["price"]),
                    internal_decimal(p["fee"]) * remaining / decimal(p["quantity"]),
                )
            )
        policy = Policy(
            max_order_notional=Decimal(account["policy"]["max_order_notional"]),
            max_position_fraction=Decimal(account["policy"]["max_position_fraction"]),
            max_gross_fraction=Decimal(account["policy"]["max_gross_fraction"]),
            max_drawdown_fraction=Decimal(account["policy"]["max_drawdown_fraction"]),
            fee_bps=Decimal(account["policy"]["fee_bps"]),
            halted=account["policy"]["halted"],
            max_open_positions=account["policy"].get("max_open_positions", 10),
        )
        return asdict(assess(state, proposal, policy, pending, as_of))

    def check(
        self, account_id: str, instrument: str, side: str, units: Decimal
    ) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
        """An account, its orders and what the risk check says about one more. Records nothing."""
        with closing(self.store.connect()) as db:
            db.execute("BEGIN")
            account = self._account(db, account_id)
            if instrument not in account["prices"]:
                raise DomainError("Choose an investment this practice account has a price for.")
            proposal = Proposal(instrument, side, units)
            decision = self._decision(db, account, proposal, account["market_date"])
            return account, self._orders(db, account_id), decision

    def submit(
        self,
        account_id: str,
        request_id: str,
        instrument: str,
        side: str,
        quantity: str,
        as_of: str,
        *,
        fixture: str = "fill",
        delay_polls: int = 0,
    ) -> dict[str, Any]:
        day(as_of)
        units = decimal(quantity)
        if (
            not 1 <= len(request_id) <= 80
            or fixture not in FIXTURES
            or type(delay_polls) is not int
            or not 0 <= delay_polls <= 3
        ):
            raise DomainError("Invalid paper request identity or simulator fixture.")
        payload = {
            "account_id": account_id,
            "request_id": request_id,
            "instrument": instrument,
            "side": side,
            "quantity": quantity,
            "as_of": as_of,
            "fixture": fixture,
            "delay_polls": delay_polls,
        }
        digest = hashlib.sha256(encode(payload).encode()).hexdigest()
        with self.store.transaction() as db:
            account = self._account(db, account_id)
            previous = db.execute(
                "SELECT id,request_hash FROM paper_orders WHERE request_id=?", (request_id,)
            ).fetchone()
            if previous:
                if previous["request_hash"] != digest:
                    raise DomainError("Paper request identity already names a different intent.")
                return self._order(db, previous["id"])
            decision = self._decision(db, account, Proposal(instrument, side, units), as_of)
            price = account["prices"].get(instrument, "0")
            fee = units * decimal(price) * decimal(account["policy"]["fee_bps"]) / 10000
            identity = uid()
            intent = {
                **payload,
                "id": identity,
                "price": price,
                "fee": str(fee),
                "step": account["steps"].get(instrument, "1"),
                "decision": decision,
                "risk_snapshot": {
                    key: account[key]
                    for key in (
                        "cash",
                        "positions",
                        "prices",
                        "steps",
                        "market_date",
                        "high_water",
                        "policy",
                    )
                },
                "strategy": account["strategy"],
                "created_at": now(),
            }
            status = "queued" if decision["approved"] else "refused"
            db.execute(
                "INSERT INTO paper_orders VALUES(?,?,?,?,?,?,?)",
                (identity, account_id, request_id, digest, status, "0", encode(intent)),
            )
            self._event(
                db, f"intent:{identity}", {"kind": "intent", "intent": intent, "status": status}
            )
            if decision["approved"]:
                db.execute(
                    "INSERT INTO paper_jobs(id,kind,target) VALUES(?,?,?)",
                    (f"dispatch:{identity}", "dispatch", identity),
                )
            return self._order(db, identity)

    def _event(self, db: sqlite3.Connection, identity: str, payload: dict[str, Any]) -> None:
        db.execute(
            "INSERT OR IGNORE INTO paper_events(id,payload) VALUES(?,?)",
            (identity, encode(payload)),
        )
        db.execute(
            "INSERT OR IGNORE INTO paper_jobs(id,kind,target) VALUES(?,?,?)",
            (f"event:{identity}", "event", identity),
        )

    def claim(self, worker: str, *, clock: float | None = None) -> dict[str, Any] | None:
        current = time.time() if clock is None else clock
        with self.store.transaction() as db:
            db.execute(
                "UPDATE paper_jobs SET status='exhausted',error=? WHERE attempts>=5 AND "
                "((status='ready' AND due<=?) OR (status='claimed' AND lease_until<=?))",
                (
                    "Retry bound reached; inspect and explicitly retry the same identity.",
                    current,
                    current,
                ),
            )
            row = db.execute(
                "SELECT * FROM paper_jobs WHERE (status='ready' AND due<=?) "
                "OR (status='claimed' AND lease_until<=?) "
                "ORDER BY CASE kind WHEN 'cancel' THEN 0 WHEN 'event' THEN 2 ELSE 1 END,"
                "rowid LIMIT 1",
                (current, current),
            ).fetchone()
            if not row:
                return None
            token = f"{worker}:{uid()}"
            db.execute(
                "UPDATE paper_jobs SET status='claimed',token=?,lease_until=?,"
                "attempts=attempts+1 WHERE id=?",
                (token, current + 30, row["id"]),
            )
            return {**dict(row), "token": token, "attempts": row["attempts"] + 1}

    def work(self, adapter: LocalPaperAdapter, *, clock: float | None = None) -> bool:
        current = time.time() if clock is None else clock
        job = self.claim("local-worker", clock=current)
        if not job:
            return False
        retry = False
        error = None
        try:
            if job["kind"] == "event":
                # Local durable delivery receipt. No external publication is claimed.
                with self.store.transaction() as db:
                    db.execute("UPDATE paper_events SET delivered=1 WHERE id=?", (job["target"],))
            else:
                intent = self.order(job["target"])
                if intent["status"] not in TERMINAL:
                    snapshot = (
                        adapter.cancel(intent["id"])
                        if job["kind"] == "cancel" or intent["cancellation_requested"]
                        else adapter.lookup(intent["id"])
                    )
                    if snapshot is None:
                        with self.store.transaction() as db:
                            locked = self._order(db, intent["id"])
                            if locked["status"] in TERMINAL:
                                snapshot = {
                                    "id": intent["id"],
                                    "status": locked["status"],
                                    "fills": [],
                                }
                            else:
                                account = self._account(db, intent["account_id"])
                                decision = self._decision(
                                    db,
                                    account,
                                    Proposal(
                                        intent["instrument"],
                                        intent["side"],
                                        decimal(intent["quantity"]),
                                    ),
                                    intent["as_of"],
                                    intent["id"],
                                )
                                if not decision["approved"]:
                                    db.execute(
                                        "UPDATE paper_orders SET status='refused' WHERE id=?",
                                        (intent["id"],),
                                    )
                                    self._event(
                                        db,
                                        f"dispatch-refused:{intent['id']}",
                                        {"kind": "dispatch_refused", "decision": decision},
                                    )
                                    snapshot = {
                                        "id": intent["id"],
                                        "status": "refused",
                                        "fills": [],
                                    }
                                else:
                                    db.execute(
                                        "UPDATE paper_orders SET status='unknown' WHERE id=?",
                                        (intent["id"],),
                                    )
                        if snapshot is None:
                            snapshot = adapter.submit(intent)
                    self.reconcile(intent["id"], snapshot)
                    retry = self.order(intent["id"])["status"] not in TERMINAL
        except (TimeoutError, sqlite3.Error):
            # Acknowledgement/commit uncertainty never creates a new identity.
            retry, error = True, "Local dispatch or commit uncertain; reconcile the same intent."
        with self.store.transaction() as db:
            db.execute(
                "UPDATE paper_jobs SET status=?,due=?,error=? WHERE id=? AND token=?",
                (
                    "ready" if retry and job["attempts"] < 5 else "exhausted" if retry else "done",
                    current + 1,
                    error,
                    job["id"],
                    job["token"],
                ),
            )
        return True

    def reconcile(self, identity: str, snapshot: dict[str, Any] | None) -> None:
        if snapshot is None:
            return
        with self.store.transaction() as db:
            intent = self._order(db, identity)
            if snapshot["id"] != identity or snapshot["status"] not in {
                "accepted",
                "partial",
                *TERMINAL,
            }:
                raise DomainError("Simulator snapshot identity or state mismatch.")
            account = self._account(db, intent["account_id"])
            filled = decimal(intent["filled_quantity"])
            for fill in snapshot["fills"]:
                previous = db.execute(
                    "SELECT payload,order_id FROM paper_fills WHERE id=?", (fill["id"],)
                ).fetchone()
                if previous:
                    if decode(previous[0]) != fill or previous[1] != identity:
                        raise DomainError("Conflicting stable fill identity.")
                    continue
                qty, price, fee = (internal_decimal(fill[k]) for k in ("quantity", "price", "fee"))
                if (
                    intent["status"] in TERMINAL
                    or qty <= 0
                    or qty % decimal(intent["step"])
                    or price != decimal(intent["price"])
                    or fee != qty * internal_decimal(intent["fee"]) / decimal(intent["quantity"])
                    or filled + qty > decimal(intent["quantity"])
                ):
                    raise DomainError(
                        "Invalid or excessive simulator fill; explicit resolution required."
                    )
                asset = intent["instrument"]
                held = decimal(account["positions"].get(asset, "0"))
                cash = internal_decimal(account["cash"])
                if intent["side"] == "buy":
                    held, cash = held + qty, cash - qty * price - fee
                else:
                    held, cash = held - qty, cash + qty * price - fee
                if held < 0 or cash < 0:
                    raise DomainError("Fill would violate non-margin paper accounting.")
                account["positions"][asset], account["cash"] = str(held), str(cash)
                filled += qty
                db.execute(
                    "INSERT INTO paper_fills VALUES(?,?,?)", (fill["id"], identity, encode(fill))
                )
                self._event(
                    db, f"fill:{fill['id']}", {"kind": "fill", "order_id": identity, "fill": fill}
                )
            if intent["status"] not in TERMINAL:
                status = (
                    "filled"
                    if filled == decimal(intent["quantity"])
                    else "partial"
                    if filled
                    else snapshot["status"]
                )
                if snapshot["status"] in {"cancelled", "refused"} and status != "filled":
                    status = snapshot["status"]
                db.execute(
                    "UPDATE paper_orders SET status=?,filled_quantity=? WHERE id=?",
                    (status, str(filled), identity),
                )
                db.execute(
                    "UPDATE paper_accounts SET payload=? WHERE id=?",
                    (encode(account), account["id"]),
                )
                self._event(
                    db,
                    f"progress:{identity}:{status}:{filled}",
                    {
                        "kind": "progress",
                        "order_id": identity,
                        "status": status,
                        "filled_quantity": str(filled),
                    },
                )

    def drain(
        self, adapter: LocalPaperAdapter, *, clock: float | None = None, limit: int = 100
    ) -> None:
        """One update asks about each order once, however long it takes. A given clock moves on."""
        current = time.time() if clock is None else clock
        for n in range(limit):
            if not self.work(adapter, clock=current if clock is None else current + n * 2):
                break

    def retry(self, identity: str) -> None:
        with self.store.transaction() as db:
            order = self._order(db, identity)
            if order["status"] in TERMINAL or order["recovery_status"] != "exhausted":
                raise DomainError("Only exhausted unresolved local intents need explicit recovery.")
            db.execute(
                "UPDATE paper_jobs SET status='ready',attempts=0,due=0,lease_until=0,token=NULL "
                "WHERE target=? AND status='exhausted'",
                (identity,),
            )
            self._event(db, uid(), {"kind": "explicit_local_recovery", "order_id": identity})

    def set_halt(self, account_id: str, halted: bool) -> None:
        with self.store.transaction() as db:
            account = self._account(db, account_id)
            account["policy"]["halted"] = halted
            db.execute(
                "UPDATE paper_accounts SET payload=? WHERE id=?", (encode(account), account_id)
            )
            self._event(
                db, uid(), {"kind": "kill_switch", "account_id": account_id, "halted": halted}
            )

    def cancel(self, identity: str) -> None:
        with self.store.transaction() as db:
            order = self._order(db, identity)
            if order["status"] in TERMINAL:
                return
            if order["status"] == "queued":
                db.execute("UPDATE paper_orders SET status='cancelled' WHERE id=?", (identity,))
            else:
                db.execute(
                    "INSERT OR IGNORE INTO paper_jobs(id,kind,target) VALUES(?,?,?)",
                    (f"cancel:{identity}", "cancel", identity),
                )
            self._event(
                db, f"cancel:{identity}", {"kind": "cancellation_requested", "order_id": identity}
            )
