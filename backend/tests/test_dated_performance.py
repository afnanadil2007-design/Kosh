"""Independent arithmetic on complete and incomplete observation histories."""

import csv
import io
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient
from kosh.companion_contracts import SourceImport
from kosh.companion_service import CompanionService
from kosh.desk import DeskService
from kosh.main import create_app
from kosh.sources import CSV_FIELDS
from kosh.storage import SQLiteStore
from test_companion_assistant import ask, post, sampled
from test_routing import result_figures


def history(*, last="83.50", currency="INR", change="", missing=False):
    buffer = io.StringIO()
    csv_writer = csv.DictWriter(buffer, fieldnames=CSV_FIELDS)
    csv_writer.writeheader()

    def row(d, kind, **kw):
        csv_writer.writerow(
            dict(
                original_id=f"{d}-{kind}",
                account_id="history",
                effective_at=d,
                version="kosh-observation-v1",
                currency=currency,
                kind=kind,
                **kw,
            )
        )

    for date, price, cash in [
        ("2026-09-30", "80", "2000"),
        ("2026-10-15", "90", "4000"),
        ("2026-10-27", last, change or "3500"),
    ]:
        row(date, "holding", instrument="ISIN:INE009A01021", quantity="100", price=price)
        if not missing or date != "2026-10-15":
            row(date, "cash", amount=cash)
    row("2026-10-15", "deposit", amount="2000")
    row("2026-10-27", "withdrawal", amount="500")
    return SourceImport(
        text=buffer.getvalue(),
        provider="local-record",
        account_id="history",
        source_id="Dated test",
        captured_at="2026-10-27T18:00:00Z",
    )


def test_boundary_return_needs_explicit_confirmation_and_excludes_net_deposits(tmp_path):
    client = TestClient(create_app(tmp_path / "complete"))
    batch = post(client, "/sources", history().model_dump()).json()
    assert batch["history_eligible"]
    assert client.get("/api/companion").json()["portfolio"]["performance"]["value"] is None
    accept = {"acknowledge_partial": True, "confirm_complete_closes": True}
    path = "/sources/" + batch["id"] + "/approve"
    accepted = post(client, path, accept)
    accepted.raise_for_status()
    book = accepted.json()
    assert post(client, path, accept).json() == book
    data = book["portfolio"]
    # 10,000 grows to 11,000. After a 2,000 deposit 13,000 falls to
    # 12,350. A final 500 withdrawal leaves 11,850. Link factors, no annualization.
    expected = (Fraction(11000, 10000) * Fraction(12350, 13000) - 1) * 100
    assert Fraction(data["performance"]["value"]) == expected == Fraction(9, 2)
    assert data["performance"]["as_of"] == "2026-10-27" and data["performance"]["unit"] == "%"
    assert data["performance"]["sources"] == [batch["source_hash"]]
    period = data["period"]
    assert period["net_flow"] == "1500.00" and period["gain"] == "350.00"
    assert period["closing"] == data["equity"]["value"] == "11850.00"
    result = ask(client, book, question="How much did I earn?").json()
    figures = result_figures(result)
    assert figures["portfolio:return"]["value"] == "4.50"
    assert figures["portfolio:gain"]["value"] == "350.00"
    assert figures["portfolio:net_flow"]["value"] == "1500.00"
    assert "time-weighted" in str(result["blocks"]).lower()
    other = history()
    other.text = (
        other.text.splitlines()[0]
        + "\n"
        + "kosh-observation-v1,cash-2,history,2026-10-28,cash,,,,INR,,\n".replace(
            "cash,,,,", "cash,,,4000,,"
        )
    )
    other.captured_at = "2026-10-29T10:00:00Z"
    added = post(client, "/sources", other.model_dump()).json()
    after = post(
        client, "/sources/" + added["id"] + "/approve", {"acknowledge_partial": True}
    ).json()
    assert after["portfolio"]["performance"]["value"] is None


@pytest.mark.parametrize("kwargs", [{"currency": "USD"}, {"missing": True}, {"change": "123"}])
def test_incomplete_or_unreconciled_close_cannot_be_asserted(tmp_path, kwargs):
    client = TestClient(create_app(tmp_path / "incomplete"))
    batch = post(client, "/sources", history(**kwargs).model_dump()).json()
    assert not batch["history_eligible"]
    response = post(
        client,
        "/sources/" + batch["id"] + "/approve",
        {"acknowledge_partial": True, "confirm_complete_closes": True},
    )
    assert response.status_code == 422
    assert client.get("/api/companion").json()["portfolio"]["approved_entries"] == 0


def test_no_automatic_assumptions_and_original_sample_unchanged(tmp_path):
    companion = CompanionService(DeskService(SQLiteStore(tmp_path / "local")))
    batch = companion.stage(history())
    companion.approve_source(batch["id"], True)
    assert companion.state()["portfolio"]["performance"]["value"] is None
    book = sampled(TestClient(create_app(tmp_path / "ordinary")))
    assert book["portfolio"]["performance"]["value"] is None
    assert not book["sources"][0]["history_eligible"]


def test_separate_display_book_reconciles_with_script(tmp_path):
    import runpy
    from pathlib import Path

    module = runpy.run_path(str(Path(__file__).parents[2] / "scripts" / "seed_companion_review.py"))
    target = tmp_path / "separate_demo"
    module["seed"](target, performance=True)
    with pytest.raises(SystemExit):
        module["seed"](target, performance=True)
    client = TestClient(create_app(target))
    book = client.get("/api/companion").json()
    assert book["sample"] and book["setup"]["complete"]
    assert book["portfolio"]["period"] == {
        "opening": "100000.00",
        "closing": "118500.00",
        "gain": "3500.00",
        "net_flow": "15000.00",
        "start": "2026-09-30",
        "end": "2026-10-27",
        "subperiods": 2,
        "return_pct": "4.50",
    }
    answer = ask(client, book, question="How is my portfolio performing?").json()
    assert result_figures(answer)["portfolio:return"]["value"] == "4.50"
    assert not answer["actual_model"]
