import contextlib
import socket
from collections.abc import Iterator
from pathlib import Path

import fixed_day
import pytest
from anyio.from_thread import BlockingPortal, start_blocking_portal
from kosh.desk import DeskService
from kosh.storage import SQLiteStore
from starlette.testclient import TestClient

_open: list[tuple[contextlib.ExitStack, BlockingPortal]] = []


@contextlib.contextmanager
def _portal(client: TestClient) -> Iterator[BlockingPortal]:
    if client.portal is None and not _open:
        stack = contextlib.ExitStack()
        portal = stack.enter_context(start_blocking_portal(**client.async_backend))
        _open.append((stack, portal))
    yield client.portal or _open[0][1]


# Clients keep this method from the moment they are made, and some outlive one test.
TestClient._portal_factory = _portal


@pytest.fixture(autouse=True)
def one_event_loop() -> Iterator[None]:
    """One loop for a test's requests, as a running server has.

    Starlette's client otherwise starts and joins a thread with a new loop for every request,
    which took longer than the requests themselves.
    """
    yield
    while _open:
        _open.pop()[0].close()


@pytest.fixture(scope="module")
def december() -> Iterator[None]:
    """For tests that quote what a goal comes to, which depends on the payments left."""
    undo = fixed_day.hold()
    yield
    undo()


@pytest.fixture(autouse=True)
def no_outbound(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("Tests must not make an outbound network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture(autouse=True)
def own_connections(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The owner's saved connections must never decide what a test sees."""
    place = tmp_path / "connections/connections.json"
    monkeypatch.setenv("KOSH_CONNECTIONS", str(place))
    return place


@pytest.fixture
def service(tmp_path: Path) -> DeskService:
    return DeskService(SQLiteStore(tmp_path / "private"))


@pytest.fixture
def mock_groq(monkeypatch):
    """Install a local double at the same transport boundary as the quota ledger."""
    import httpx
    from kosh.model_gateway import GroqFreePlanner

    original = GroqFreePlanner.__init__

    def install(handler):
        def with_transport(self, settings, allowance):
            original(self, settings, allowance, httpx.MockTransport(handler))

        monkeypatch.setattr(GroqFreePlanner, "__init__", with_transport)

    return install
