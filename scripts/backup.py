"""Create a private SQLite snapshot plus its retained source evidence."""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from kosh.storage import SQLiteStore  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--data", type=Path, required=True)
parser.add_argument("--destination", type=Path, required=True)
args = parser.parse_args()
if not (args.data / "kosh.sqlite3").is_file():
    raise SystemExit("The source database does not exist.")
os.umask(0o077)
SQLiteStore(args.data).backup(args.destination)
print(f"Private backup created: {args.destination}")
