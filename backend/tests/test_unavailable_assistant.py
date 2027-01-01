from fastapi.testclient import TestClient
from kosh.main import create_app
from test_companion_assistant import approve, ask, post, sampled


def test_silver_question_does_not_masquerade_as_an_answer_about_the_goal(tmp_path):
    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    response = ask(client, state, question="Should I invest in silver now?").json()
    assert response["mode"] == "unavailable"
    assert "verified evidence" in response["blocks"][0]["text"].lower()
    assert "unavailable" in response["blocks"][0]["text"].lower()
    assert response["tools"] == []


def test_silver_provider_failure_also_refuses_irrelevant_fallback(tmp_path, monkeypatch, mock_groq):
    import httpx

    for key, value in {
        "KOSH_FREE_MODEL_ENABLED": "1",
        "KOSH_FREE_MODEL_PLAN": "free-no-billing",
        "KOSH_FREE_MODEL_CONSENT": "synthetic-only",
        "GROQ_API_KEY": "fake",
    }.items():
        monkeypatch.setenv(key, value)
    requests = []

    def fail(request):
        requests.append(request)
        return httpx.Response(429)

    mock_groq(lambda request: fail(request))
    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    response = ask(
        client, state, question="Should I invest in silver now?", use_model=True, consent=True
    ).json()
    assert response["mode"] == "unavailable" and len(requests) == 1
    assert "verified evidence" in response["blocks"][0]["text"]
    assert response["tools"] == [] and response["citations"] == []
    assert client.get("/api/companion/model-status").json()["budget"]["uncertain_requests"] == 1


def test_general_silver_question_does_not_match_sip_via_filler_words(tmp_path):
    from kosh.assistant_runtime import education_search

    question = "What are your thoughts on investing in silver?"
    assert education_search(question, "2026-11-01") == []
    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    response = ask(client, state, question=question).json()
    assert response["mode"] == "unavailable"
    assert response["tools"] == [] and response["citations"] == []
    assert "verified evidence" in response["blocks"][0]["text"].lower()


def test_library_keyword_candidates_cannot_turn_silver_into_goal_fallback(tmp_path):
    client = TestClient(create_app(tmp_path))
    state = approve(client, sampled(client))
    post(client, "/education", {}).raise_for_status()
    response = ask(client, state, question="What are your thoughts on investing in silver?").json()
    assert response["mode"] == "unavailable"
    assert "verified evidence" in response["blocks"][0]["text"].lower()
    assert response["tools"] == [] and response["citations"] == []
    assert all(not block["numeric_refs"] for block in response["blocks"])
