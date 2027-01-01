"""Durable deterministic LOCAL simulator. No external broker or network client.

Its own commits deliberately precede caller acknowledgement, reproducing the boundary
where a provider accepts but a caller crashes/times out. Identity is the intent UUID.
"""

from decimal import ROUND_FLOOR, Decimal
from typing import Any

from kosh.storage import SQLiteStore, decode, encode


class LocalPaperAdapter:
    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    def submit(self, intent: dict[str, Any]) -> dict[str, Any]:
        identity = intent["id"]
        with self.store.transaction() as db:
            if not db.execute("SELECT 1 FROM paper_sim_orders WHERE id=?", (identity,)).fetchone():
                db.execute(
                    "INSERT INTO paper_sim_orders VALUES(?,?)",
                    (
                        identity,
                        encode(
                            {
                                "intent": intent,
                                "polls": 0,
                                "cancelled": False,
                            }
                        ),
                    ),
                )
        if intent["fixture"] == "timeout_after_accept":
            raise TimeoutError("Local simulator accepted; acknowledgement deliberately lost.")
        result = self.lookup(identity)
        assert result is not None
        return result

    def lookup(self, identity: str) -> dict[str, Any] | None:
        with self.store.transaction() as db:
            row = db.execute(
                "SELECT payload FROM paper_sim_orders WHERE id=?", (identity,)
            ).fetchone()
            if not row:
                return None
            state = decode(row[0])
            state["polls"] += 1
            snapshot = self._snapshot(identity, state)
            state["last_snapshot"] = snapshot
            db.execute(
                "UPDATE paper_sim_orders SET payload=? WHERE id=?", (encode(state), identity)
            )
            return snapshot

    def _snapshot(self, identity: str, state: dict[str, Any]) -> dict[str, Any]:
        previous = state.get("last_snapshot")
        if previous and previous["status"] in {"filled", "refused"}:
            return dict(previous)
        if state["cancelled"]:
            return {
                "id": identity,
                "status": "cancelled",
                "fills": previous["fills"] if previous else [],
            }
        intent = state["intent"]
        quantity = Decimal(intent["quantity"])
        price, fee = Decimal(intent["price"]), Decimal(intent["fee"])
        fixture = intent["fixture"]
        fills = []
        if fixture == "refuse":
            return {"id": identity, "status": "refused", "fills": []}
        if state["polls"] <= intent["delay_polls"]:
            return {"id": identity, "status": "accepted", "fills": []}
        first = quantity
        if fixture == "partial":
            step = Decimal(intent["step"])
            first = max(step, (quantity / 2 / step).to_integral_value(rounding=ROUND_FLOOR) * step)
        quantities = [first]
        if (
            first < quantity
            and state["polls"] > intent["delay_polls"] + 1
            and not state["cancelled"]
        ):
            quantities.append(quantity - first)
        for index, units in enumerate(quantities):
            fills.append(
                {
                    "id": f"{identity}:{index}",
                    "quantity": str(units),
                    "price": str(price),
                    "fee": str(fee * units / quantity),
                }
            )
        total = sum((Decimal(f["quantity"]) for f in fills), Decimal(0))
        status = "cancelled" if state["cancelled"] else "filled" if total == quantity else "partial"
        return {"id": identity, "status": status, "fills": fills}

    def cancel(self, identity: str) -> dict[str, Any]:
        with self.store.transaction() as db:
            row = db.execute(
                "SELECT payload FROM paper_sim_orders WHERE id=?", (identity,)
            ).fetchone()
            if row:
                state = decode(row[0])
                # Preserve accepted provider fills even when local posting failed.
                previous = self._snapshot(identity, state)
                snapshot = (
                    previous
                    if previous["status"] in {"filled", "refused"}
                    else {"id": identity, "status": "cancelled", "fills": previous["fills"]}
                )
            else:
                # Local stable-identity tombstone also cancels a stale worker's later submission.
                state = {"intent": None, "polls": 0}
                snapshot = {"id": identity, "status": "cancelled", "fills": []}
            state.update(cancelled=True, last_snapshot=snapshot)
            db.execute(
                "INSERT INTO paper_sim_orders VALUES(?,?) "
                "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                (identity, encode(state)),
            )
            return snapshot
