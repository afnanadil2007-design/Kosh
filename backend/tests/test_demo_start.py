"""The unified sample uses a distinct approval path and retains dated authority."""

from fastapi.testclient import TestClient
from kosh.main import create_app


def test_combined_sample_has_fictional_equity_and_real_issuer_identity(tmp_path):
    client = TestClient(create_app(tmp_path))
    state = client.get("/api/companion").json()
    response = client.post(
        "/api/companion/sample",
        headers={"X-Kosh-Local": "1"},
        json={
            "persona": "combined",
            "expected_revision": state["setup"]["revision"],
            "example_plan": True,
        },
    )
    assert response.status_code == 200, response.text
    state = response.json()
    assert state["sample"]
    assert state["portfolio"]["equity"]["value"] == "235000.00"
    assert state["portfolio"]["cash"]["value"] == "25000.00"
    assert {h["instrument"] for h in state["portfolio"]["holdings"]} == {
        "KOSH-EQUITY",
        "KOSH-GOLD",
        "ISIN:INE009A01021",
    }
    assert state["active_goal"] is None
    assert state["setup"]["draft"]["assignments"] == {
        "KOSH-EQUITY": "250",
        "ISIN:INE009A01021": "20",
    }
    research = client.get("/api/companion/research").json()
    assert research["supported_instruments"] == ["ISIN:INE009A01021"]
    assert not any(a["category"] == "news" for a in research["articles"])
