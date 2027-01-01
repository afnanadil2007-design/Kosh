"""Production turns on disposable synthetic books, with a simulated HTTP response."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from kosh.iq_quota import IQQuota, estimate_tokens, fixture_digest
from kosh.main import create_app
from kosh.provider_config import GROQ_MODEL, GROQ_POLICY, GROQ_RESPONSES
from test_companion_assistant import approve, ask, sampled
from test_iq_quota import HEADERS, PAYLOAD, USAGE, bind_profile, session  # noqa: F401
from test_routing import preview_input


@pytest.mark.parametrize(
    "scope,question,expected",
    [
        ("plain", "What if I put in an extra ₹5,000 each month?", "compare_contribution"),
        ("pinned", "What if I add ₹5,000 per month?", "compare_contribution"),
        ("draft", "Suppose I add 5000 more a month", "compare_contribution"),
        ("plain", "How is my portfolio performing?", "get_holdings"),
        ("plain", "How much did I earn?", "get_holdings"),
        ("pinned", "How much will I have on the selected date?", "get_goal"),
        ("plain", "Is my investing journey going smoothly?", "get_goal"),
    ],
)
def test_resolved_read_precedes_one_guarded_synthesis(
    session,  # noqa: F811
    monkeypatch,
    scope,
    question,
    expected,
):
    manifest, _ = session
    book = manifest.parent / "fictional"
    with TestClient(create_app(book)) as local:
        state = approve(local, sampled(local))
    config = json.loads(manifest.read_text())
    config["fixtures"]["development"] = {
        "path": str(book),
        "book": state["setup"]["book_id"],
        "digest": fixture_digest(state),
    }
    manifest.write_text(json.dumps(config))
    for key, value in GROQ_POLICY.items():
        monkeypatch.setenv(key, value)
    bind_profile(manifest, monkeypatch)
    monkeypatch.setenv("KOSH_SYNTHETIC_WALKTHROUGH_RUN", config["run_id"])
    quota = IQQuota(manifest)
    quota.pin_profile(manifest.parent)
    probe = quota.reserve("arena", "local-probe", PAYLOAD, probe=True)
    quota.settle(probe, status=200, headers=HEADERS, data=USAGE)
    requests = []

    async def respond(_self, request):
        assert str(request.url) == GROQ_RESPONSES
        payload = await request.aread()
        body = json.loads(payload)
        assert body["model"] == GROQ_MODEL
        assert body["text"]["format"]["strict"] is True
        assert not body.keys() & {"tools", "stream", "tool_choice", "parallel_tool_calls"}
        evidence = json.loads(body["input"][1]["content"])
        requests.append(evidence)
        print("simulated", scope, expected, len(payload), estimate_tokens(payload))
        assert estimate_tokens(payload) + estimate_tokens(PAYLOAD) <= 4000
        read = next(r for r in evidence["reads"] if r["read"] == expected)
        ref = read["facts"][0][0]
        output = json.dumps({"insights": [], "refs": [ref]})
        return httpx.Response(
            200,
            headers=HEADERS,
            json=USAGE
            | {
                "status": "completed",
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": output}]}
                ],
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    options = {"context": {"screen": "overview"}}
    if scope == "pinned":
        options["context"].update(
            chart="goal-path",
            goal_id=state["active_goal"]["id"],
            selected_date=state["goal_status"]["points"][14]["date"],
        )
    if scope == "draft":
        draft = preview_input(state)
        draft["plan"]["monthly"] = "17000"
        options = {"context": {"screen": "scenario"}, "scenario_draft": draft}
    with TestClient(create_app(book, iq=(quota, "development"))) as client:
        response = ask(
            client,
            state,
            question=question,
            use_model=True,
            consent=True,
            confirm_synthetic_cloud_context=False,
            **options,
        )
        assert response.is_success, response.text
        answer = response.json()
        assert len(requests) == 1, (
            answer["mode"],
            answer["warnings"],
            [r["name"] for r in answer["tools"]],
        )
        assert answer["mode"] == "model" and answer["actual_model"] == GROQ_MODEL
        assert [r["read"] for r in requests[0]["reads"]] == [t["name"] for t in answer["tools"]]
        assert not answer["citations"]
        if expected == "compare_contribution":
            values = {f["ref"].split(":")[-1]: f["value"] for f in answer["tools"][0]["figures"]}
            assert {"base_gap", "new_gap", "difference"} <= values.keys()
            if scope == "draft":
                assert float(values["new_monthly"]) == 22000
            assert answer["view"]["kind"] == "goal"
            follow = ask(
                client,
                state,
                question="Does the gap close?",
                request_id="after_synthesis_gap",
                parent_answer_id=answer["id"],
                conversation_id=answer["conversation_id"],
                context=options["context"],
            )
            assert follow.is_success
            assert follow.json()["view"]["gap"] == values["new_gap"]
            assert len(requests) == 1
        if expected == "get_holdings":
            assert any(
                "return" in block["text"].lower() and "unavailable" in block["text"].lower()
                for block in answer["blocks"]
            )
        after = client.get("/api/companion").json()
        assert all(after[k] == state[k] for k in ("portfolio", "plan", "active_goal", "scenarios"))
