import asyncio

from fastapi.testclient import TestClient
from kosh.main import create_app
from kosh.request_limits import RequestBodyLimit


def test_declared_and_chunked_bodies_are_bounded_before_parsing(tmp_path):
    client = TestClient(create_app(tmp_path))
    headers = {"x-kosh-local": "1", "content-length": str(30 * 1024 * 1024)}
    result = client.post("/api/library/extractions", content=b"{}", headers=headers)
    assert result.status_code == 413

    called = []
    sent = []

    async def app(scope, receive, send):
        called.append(True)

    scope = {"type": "http", "method": "POST", "path": "/api/companion/ask", "headers": []}

    async def receive():
        return {"type": "http.request", "body": b"x" * (1024 * 1024), "more_body": True}

    async def send(message):
        sent.append(message)

    asyncio.run(RequestBodyLimit(app)(scope, receive, send))
    assert not called and sent[0]["status"] == 413
    assert client.get("/api/health").status_code == 200
