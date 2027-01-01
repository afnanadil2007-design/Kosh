"""What the Paper Practice page and the assistant are told about a practice account."""

from decimal import Decimal
from itertools import count

import pytest
from fastapi.testclient import TestClient
from kosh.main import create_app
from test_companion_assistant import HEADERS, sampled
from test_companion_quant import run_request

REQUESTS = count(1)
FUND, GOLD = "KOSH-EQUITY", "KOSH-GOLD"


class Practice:
    """A practice account through the same requests the page makes."""

    def __init__(self, client: TestClient, cash: str = "10000"):
        self.client = client
        state = sampled(client)
        run = self.post("/experiments", run_request(state))
        self.book = client.get("/api/companion").json()
        self.account = self.post(
            "/paper",
            {
                "name": "Practice",
                "experiment_id": run["id"],
                "cash": cash,
                "confirmed_simulation": True,
            },
        )
        self.path = f"/paper/{self.account['id']}"

    def post(self, path: str, body: dict, status: int = 200) -> dict:
        response = self.client.post("/api/companion" + path, json=body)
        assert response.status_code == status, response.text
        return response.json()

    def order(self, side: str, units: str, outcome: str = "fill", instrument: str = FUND) -> dict:
        body = {
            "request_id": f"practice-{next(REQUESTS)}",
            "instrument": instrument,
            "side": side,
            "quantity": units,
            "as_of": self.account["market_date"],
            "fixture": outcome,
        }
        return self.post(f"{self.path}/orders", body)

    def check(self, side: str, units: str, instrument: str = FUND) -> dict:
        body = {"instrument": instrument, "side": side, "quantity": units}
        return self.post(f"{self.path}/check", body)

    def update(self) -> dict:
        return self.post("/paper/update", {})["accounts"][0]

    def read(self) -> dict:
        return self.client.get("/api/companion" + self.path).json()


@pytest.fixture
def practice(tmp_path):
    return Practice(TestClient(create_app(tmp_path / "book"), headers=HEADERS))


def held(account: dict, instrument: str = FUND) -> dict:
    return next(item for item in account["investments"] if item["instrument"] == instrument)


def test_a_new_account_is_all_pretend_cash(practice):
    account = practice.account
    assert (account["value"], account["cash"], account["free_cash"]) == ("10000.00",) * 3
    assert (account["change"], account["fees"], account["held_back"]) == ("0.00",) * 3
    assert account["synthetic"] and account["run"] and account["fee_pct"] == "0.1"
    assert {item["units"] for item in account["investments"]} == {"0"}
    assert held(account)["name"] == "Sample broad equity fund"
    assert account["orders"] == [] and not account["paused"]


def test_the_check_matches_what_the_order_then_does(practice):
    check = practice.check("buy", "12")
    assert check["problems"] == []
    price, value = Decimal(check["price"]), Decimal(check["value"])
    assert value == price * 12
    assert Decimal(check["total"]) == value + Decimal(check["fee"])
    assert practice.read()["orders"] == []  # looking records nothing

    order = practice.order("buy", "12")
    assert (order["status"], order["open"], order["filled"]) == ("queued", True, "0")
    assert order["held_back"] == check["total"]
    waiting = practice.read()
    assert waiting["held_back"] == check["total"] and waiting["cash"] == "10000.00"

    account = practice.update()
    done = account["orders"][0]
    assert (done["status"], done["filled"], done["open"]) == ("filled", "12", False)
    assert done["settled"] == check["total"] and done["fee"] == check["fee"]
    assert account["free_cash"] == check["free_after"] and account["held_back"] == "0.00"
    assert held(account)["units"] == check["units_after"] == "12"


def test_prices_stand_still_so_only_fees_change_the_total(practice):
    practice.order("buy", "20")
    practice.update()
    practice.order("sell", "5")
    account = practice.update()
    fees = Decimal(account["fees"])
    assert fees > 0 and Decimal(account["change"]) == -fees
    worth = sum(Decimal(item["value"]) for item in account["investments"])
    assert Decimal(account["value"]) == Decimal(account["cash"]) + worth == 10000 - fees
    sold, bought = account["orders"]
    assert sold["side"] == "sell" and bought["side"] == "buy"
    price = Decimal(sold["price"])
    assert Decimal(sold["settled"]) == price * 5 - Decimal(sold["fee"])  # the fee comes out of it


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_the_most_units_pass_and_one_more_does_not(practice, side):
    if side == "sell":
        practice.order("buy", "7")
        practice.update()
        practice.order("sell", "3", "partial")  # an open sale can’t be sold twice
    most = Decimal(practice.check(side, "1")["most"])
    assert most > 0 and (side == "buy" or most == 4)
    assert practice.check(side, str(most))["problems"] == []
    over = practice.check(side, str(most + 1))
    assert len(over["problems"]) == 1
    refused = practice.order(side, str(most + 1))
    assert refused["status"] == "refused" and [refused["note"]] == over["problems"]
    assert ("is free" in refused["note"]) == (side == "buy")


def test_a_half_filled_order_keeps_cash_aside_until_the_rest_is_settled(practice):
    practice.order("buy", "10", "partial")
    account = practice.update()
    order = account["orders"][0]
    assert (order["status"], order["filled"], order["open"]) == ("partial", "5", True)
    assert order["settled"] == order["held_back"] == account["held_back"]
    assert "stays aside for the other 5 units" in order["note"]
    assert Decimal(account["free_cash"]) == Decimal(account["cash"]) - Decimal(order["held_back"])
    # The risk check sets the same amount aside for the next order.
    practice.order("buy", "1")
    record = practice.read()["orders"][0]["id"]
    stored = practice.client.get(f"/api/companion/paper/orders/{record}").json()["order"]
    reserved = Decimal(stored["decision"]["reserved_cash"])  # it keeps fractions of a paisa
    assert reserved.quantize(Decimal("0.01")) == Decimal(order["held_back"])

    assert practice.post(f"/paper/orders/{order['id']}/cancel", {})["cancelling"]
    account = practice.update()
    cancelled = next(item for item in account["orders"] if item["id"] == order["id"])
    assert (cancelled["status"], cancelled["filled"]) == ("cancelled", "5")
    assert not cancelled["cancelling"] and cancelled["held_back"] == "0.00"
    assert cancelled["note"] == "You cancelled the other 5 units."


def test_a_lost_reply_and_a_refusal_say_what_happened(practice):
    practice.order("buy", "2", "timeout_after_accept")
    lost = practice.update()["orders"][0]
    assert (lost["status"], lost["filled"], lost["open"]) == ("unknown", "0", True)
    assert "can’t be placed twice" in lost["note"]
    practice.order("buy", "2", "refuse")
    refused = practice.update()["orders"][0]
    assert refused["status"] == "refused" and not refused["open"]
    assert refused["note"] == "The pretend broker refused it, as you asked it to."


def test_pausing_stops_new_orders_and_ones_not_sent_yet(practice):
    practice.order("buy", "2")
    assert practice.post(f"{practice.path}/halt", {"halted": True})["paused"]
    paused = "New orders are paused in this account."
    assert practice.check("buy", "1")["problems"] == [paused]
    account = practice.update()
    assert account["orders"][0]["note"] == paused
    assert account["held_back"] == "0.00" and account["cash"] == "10000.00"
    assert not practice.post(f"{practice.path}/halt", {"halted": False})["paused"]
    assert practice.check("buy", "1")["problems"] == []


@pytest.mark.parametrize(
    ("units", "problem"),
    [("0", "whole number"), ("-3", "whole number"), ("1.5", "whole number"), ("lots", None)],
)
def test_units_that_cannot_be_traded(practice, units, problem):
    if problem:
        assert problem in practice.check("buy", units)["problems"][0]
        refused = practice.order("buy", units)
        assert problem in refused["note"] and refused["held_back"] == "0.00"
    else:
        practice.post(
            f"{practice.path}/check",
            {"instrument": FUND, "side": "buy", "quantity": units},
            status=422,
        )


def test_only_the_accounts_own_investments_can_be_checked(practice):
    body = {"instrument": "ISIN:INE009A01021", "side": "buy", "quantity": "1"}
    response = practice.post(f"{practice.path}/check", body, status=422)
    assert "has a price for" in response["error"]
    assert practice.client.get("/api/companion").json() == practice.book  # the real book is still
