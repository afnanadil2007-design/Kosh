"""Records that meet others already in the book: corrected, refused with a reason, or added."""

import csv
import io
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from kosh.main import create_app
from kosh.sources import CSV_FIELDS

API = "/api/companion"
INFOSYS = "ISIN:INE009A01021"
OTHER = "ISIN:INE002A01018"
DAY = "2026-10-26"


class Book:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def post(self, path: str, body: dict):
        return self.client.post(f"{API}{path}", json=body, headers={"X-Kosh-Local": "1"})

    def check(self, *rows: dict, name="statement", account="broker", provider="canonical-csv"):
        text = io.StringIO()
        writer = csv.DictWriter(text, fieldnames=CSV_FIELDS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    "version": "kosh-observation-v1",
                    "account_id": account,
                    "effective_at": DAY,
                    "kind": "holding",
                    "currency": "INR",
                    **row,
                }
            )
        reply = self.post(
            "/sources",
            {
                "text": text.getvalue(),
                "provider": provider,
                "source_id": name,
                "account_id": account,
                "captured_at": "2026-10-27T12:00:00Z",
            },
        )
        assert reply.status_code == 200, reply.text
        return reply.json()

    def type_in(self, *rows: dict):
        """What the form for typed records sends."""
        return self.check(*rows, name="Manual records", account="manual", provider="manual-entry")

    def save(self, preview: dict):
        return self.post(f"/sources/{preview['id']}/approve", {"acknowledge_partial": True})

    def units(self) -> dict[str, str]:
        holdings = self.client.get(API).json()["portfolio"]["holdings"]
        return {item["instrument"]: item["quantity"] for item in holdings}


@pytest.fixture
def book(tmp_path: Path):
    app = create_app(tmp_path / "book")
    with TestClient(app) as client:
        yield Book(client)


def units(number: str, record: str = "", **more: str) -> dict:
    return {"instrument": INFOSYS, "quantity": number, "original_id": record, **more}


def test_typing_a_balance_again_corrects_it_and_keeps_the_first(book: Book, tmp_path: Path):
    for number, record in (("3", "typed-1"), ("4", "typed-2"), ("3", "typed-3")):
        preview = book.type_in(units(number, record, price="1500"))
        assert preview["blocked"] is None
        assert book.save(preview).status_code == 200
        assert book.units() == {INFOSYS: number}
    with closing(book.client.app.state.service.store.connect()) as db:
        assert db.execute("SELECT COUNT(*) FROM account_observations").fetchone()[0] == 3


def test_a_typed_price_can_be_corrected_the_same_day(book: Book):
    for price, record in (("1500", "typed-1"), ("1510", "typed-2")):
        assert book.save(book.type_in(units("3", record, price=price))).status_code == 200
    holding = book.client.get(API).json()["portfolio"]["holdings"][0]
    assert holding["mark"]["value"] == "1510.00"


def test_one_entry_cannot_give_two_balances_for_the_same_investment(book: Book):
    preview = book.type_in(units("3", "typed-1"), units("4", "typed-2"))
    assert "two different balances for Infosys on 26 October 2026" in preview["blocked"]
    assert book.save(preview).status_code == 422
    assert book.units() == {}


@pytest.mark.parametrize(
    ("second", "reason"),
    [
        (
            {"rows": [units("20", "b")], "name": "later file"},
            "two different balances for Infosys on 26 October 2026",
        ),
        (
            {"rows": [units("10", "b", price="1600")], "name": "other", "account": "bank"},
            "two prices for Infosys on 26 October 2026: ₹1,500 and ₹1,600",
        ),
        (
            {"rows": [units("10", "b")], "name": "feed", "provider": "another-format"},
            "already uses the account nickname “broker”",
        ),
        (
            {
                "rows": [
                    {"kind": "cash", "amount": "500"},
                    {"instrument": OTHER, "quantity": "1", "original_id": "c"},
                ],
                "name": "november",
            },
            "repeats 1 record",
        ),
    ],
)
def test_the_preview_says_why_a_file_cannot_be_saved(book: Book, second: dict, reason: str):
    first = book.check(units("10", "a", price="1500"), {"kind": "cash", "amount": "500"})
    assert first["blocked"] is None
    assert book.save(first).status_code == 200
    before = book.client.get(API).json()["portfolio"]

    rows = second.pop("rows")
    preview = book.check(*rows, **second)
    assert reason in preview["blocked"]
    refused = book.save(preview)
    assert refused.status_code == 422
    assert refused.json()["error"] == preview["blocked"]
    assert book.client.get(API).json()["portfolio"] == before


def test_saving_checks_again_because_another_file_may_have_been_saved_since(book: Book):
    waiting = book.check(units("10", "a"), name="first")
    assert waiting["blocked"] is None
    assert book.save(book.check(units("12", "b"), name="second")).status_code == 200
    refused = book.save(waiting)
    assert refused.status_code == 422
    assert "two different balances" in refused.json()["error"]
    assert book.units() == {INFOSYS: "12"}


def test_a_newer_date_replaces_and_another_account_adds(book: Book):
    book.save(book.check(units("10", "a")))
    book.save(book.check(units("12", "b", effective_at="2026-10-27"), name="later"))
    assert book.units() == {INFOSYS: "12"}
    book.save(book.type_in(units("3", "typed-1")))
    assert book.units() == {INFOSYS: "15"}
