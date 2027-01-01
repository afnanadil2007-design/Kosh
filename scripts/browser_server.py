"""Disposable browser-test book; never reads the user's review database."""

import argparse
import os
import signal
import socket
import sys
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import uvicorn  # noqa: E402
from kosh.main import create_app  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--companion", choices=["regular", "performance", "beginner", "journal"])
parser.add_argument("--port", type=int)
parser.add_argument("--fixed-day", action="store_true", help="use the day the figures are for")
args = parser.parse_args()
if args.fixed_day:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/tests"))
    import fixed_day

    fixed_day.hold()
# Stopping the server must still leave the block below, which deletes the book.
signal.signal(signal.SIGTERM, lambda *_: sys.exit())
with TemporaryDirectory(prefix="kosh-browser-") as directory:
    # The owner's saved connections must never decide what a test sees.
    os.environ["KOSH_CONNECTIONS"] = str(Path(directory) / "connections.json")
    book = Path(directory)
    if args.companion and args.companion != "beginner":
        from seed_companion_review import seed as seed_companion

        book /= "demo"
        with redirect_stdout(sys.stderr):
            seed_companion(book, performance=args.companion == "performance")
    app = create_app(book)
    if args.companion in {"beginner", "journal"}:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/tests"))
        from fastapi.testclient import TestClient

        headers = {"X-Kosh-Local": "1"}
        client = TestClient(app, base_url="http://127.0.0.1", headers=headers)
        if args.companion == "beginner":
            # One holding without a verified name, Infosys and cash, entered as a person would.
            from beginner_book import seed as seed_beginner

            seed_beginner(client)
        else:
            from journal_book import seed as seed_journal

            seed_journal(client)
    if args.port == 0:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            print(f"http://127.0.0.1:{sock.getsockname()[1]}", flush=True)
            uvicorn.Server(uvicorn.Config(app, access_log=False)).run(sockets=[sock])
    else:
        uvicorn.run(
            app,
            host="127.0.0.1",
            port=args.port or 8766,
            access_log=False,
        )
