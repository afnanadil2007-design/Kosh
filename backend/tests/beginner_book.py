"""The fictional book the owner used when the first assistant failed: ₹15,360 in all.

It is entered through the same public endpoints as onboarding, one identifier has no verified name,
and there is no goal.
"""

from collections.abc import Callable

from fastapi.testclient import TestClient

CSV = (
    "version,original_id,account_id,effective_at,kind,instrument,quantity,amount,fee,currency,"
    "basis,price\n"
    "kosh-observation-v1,h1,manual,2026-12-24,holding,ISIN:INE002A01018,5,,,INR,,1300\n"
    "kosh-observation-v1,h2,manual,2026-12-24,holding,ISIN:INE009A01021,4,,,INR,,1570\n"
    "kosh-observation-v1,c1,manual,2026-12-24,cash,,,2580,,INR,,\n"
)
LARGER, INFOSYS = "ISIN:INE002A01018", "ISIN:INE009A01021"


def seed(client: TestClient, csv: str = CSV, **answers: str) -> dict:
    """``answers`` are setup answers that differ from the defaults. No CSV leaves the book empty."""

    def post(path: str, body: dict) -> dict:
        response = client.post(f"/api/companion{path}", json=body)
        assert response.status_code == 200, response.text
        return response.json()

    if not csv:
        setup = client.get("/api/companion").json()["setup"]
        saved = {"step": 1, "profile": setup["profile"], "draft": setup["draft"]}
        revision = post("/setup", {"expected_revision": setup["revision"], **saved})["revision"]
        post("/setup/skip-source", {"expected_revision": revision})
        return finish(client, client.get("/api/companion").json(), post, answers)
    batch = post(
        "/sources",
        {
            "text": csv,
            "provider": "canonical-csv",
            "source_id": "My statement (fictional)",
            "account_id": "manual",
            "captured_at": "2026-12-24T09:00:00+00:00",
        },
    )
    state = post(f"/sources/{batch['id']}/approve", {"acknowledge_partial": True})
    return finish(client, state, post, answers)


def finish(client: TestClient, state: dict, post: Callable[[str, dict], dict], answers: dict):
    for step in (3, 4, 5):
        post(
            "/setup",
            {
                "expected_revision": state["setup"]["revision"],
                "step": step,
                "profile": {**state["setup"]["profile"], **answers},
                "draft": state["setup"]["draft"],
            },
        )
        state = client.get("/api/companion").json()
    return post(
        "/finish",
        {"expected_revision": state["setup"]["revision"], "profile": state["setup"]["profile"]},
    )
