"""Disposable samples. Both Marketaux responses are entirely fictional.

With ``--connections`` the book holds nothing Kosh can check, stand-in keys are stored for AI and
news, and neither is turned on yet. The hosted model's reply is made up as well. ``--first-run``
is the same with an empty book.
"""

import json
import signal
import socket
import sys
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import pytest
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / part) for part in ("backend", "backend/tests", "scripts")]


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise RuntimeError("Outbound connections are forbidden in the browser fixture.")


sys.addaudithook(offline)

from kosh.companion_service import CompanionService  # noqa: E402
from kosh.desk import DeskService  # noqa: E402
from kosh.main import create_app  # noqa: E402
from kosh.provider import MarketauxTransport  # noqa: E402
from kosh.provider_config import GROQ_POLICY  # noqa: E402
from kosh.standing import at_start  # noqa: E402
from kosh.storage import SQLiteStore  # noqa: E402
from seed_companion_review import seed as seed_companion  # noqa: E402
from test_agent_hosted import says  # noqa: E402
from test_iq_quota import HEADERS, USAGE  # noqa: E402
from test_news_budget import STORY, reply  # noqa: E402
from test_news_sources import public_news_profile  # noqa: E402


def intercept(request):
    response = reply(request)
    if request.url.path.endswith("/search"):
        return response
    now = datetime.now(UTC)
    recent = STORY | {"published_at": (now - timedelta(minutes=30)).isoformat()}
    earlier = STORY | {
        "uuid": "earlier",
        "url": "https://publisher.example.com/earlier",
        "title": "Technology stocks including Infosys in a fictional sector report",
        "published_at": (now - timedelta(hours=40)).isoformat(),
    }
    return httpx.Response(200, json={"data": [recent, earlier, {"invalid": True}]})


async def groq(transport, request):
    await request.aread()
    reply = says("Patience helps because prices move both ways, and waiting costs nothing.")
    return httpx.Response(
        200, headers=HEADERS, json=USAGE | {"status": "completed", "output": [reply]}
    )


def mock_transport(self):
    self.transport = httpx.MockTransport(intercept)
    self.statuses = []


# Stopping the server must still leave the block below, which deletes the book.
signal.signal(signal.SIGTERM, lambda *_: sys.exit())
with TemporaryDirectory(prefix="kosh-news-") as directory, pytest.MonkeyPatch.context() as patch:
    root = Path(directory)
    patch.setenv("KOSH_CONNECTIONS", str(root / "connections.json"))
    public_news_profile(patch, root / "account")
    patch.setattr(MarketauxTransport, "__init__", mock_transport)
    book = root / "fictional"
    if {"--connections", "--first-run"} & set(sys.argv):
        (root / "account/account.json").unlink()
        (root / "ai").mkdir(mode=0o700)
        policy = "".join(f"{name}={value}\n" for name, value in GROQ_POLICY.items())
        patch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", groq)
        saved = {"ai_profile": str(root / "ai"), "news_profile": str(root / "account")}
        for path, text in [
            (root / "ai/free.env", policy + "GROQ_API_KEY=stand-in\n"),
            (root / "connections.json", json.dumps({"version": 1, **saved})),
        ]:
            path.touch(mode=0o600)
            path.write_text(text)
        if "--connections" in sys.argv:
            with redirect_stdout(sys.stderr):
                seed_companion(book)
    else:
        service = CompanionService(DeskService(SQLiteStore(book)))
        service.sample("combined", 0, example_plan=False, open_overview=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        print(f"http://127.0.0.1:{sock.getsockname()[1]}", flush=True)
        uvicorn.Server(uvicorn.Config(create_app(book, iq=at_start()), access_log=False)).run(
            sockets=[sock]
        )
