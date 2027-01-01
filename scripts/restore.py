"""Restore a disposable destination with the latest book-specific deletion policy."""

import argparse
import json
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from kosh.storage import SQLiteStore  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--backup", type=Path, required=True)
parser.add_argument("--destination", type=Path, required=True)
deletions = parser.add_mutually_exclusive_group(required=True)
deletions.add_argument(
    "--policy",
    type=Path,
    help="Latest .kosh-erasure/<book-id> receipt directory, even for older backups",
)
deletions.add_argument(
    "--nothing-was-deleted",
    action="store_true",
    help="This book has no .kosh-erasure/<book-id> directory, because nothing was ever deleted",
)
parser.add_argument(
    "--document-policy",
    type=Path,
    help="Latest .kosh-document-erasure/<scope> journal; required for a library backup",
)
args = parser.parse_args()
if args.destination.exists() or not (args.backup / "kosh.sqlite3").is_file():
    raise SystemExit("Use an existing backup and a new, unused destination.")
with closing(sqlite3.connect(f"file:{args.backup / 'kosh.sqlite3'}?mode=ro", uri=True)) as db:
    setup = db.execute("SELECT payload FROM companion_setup WHERE id=1").fetchone()
    erased = db.execute("SELECT 1 FROM memory_erasures").fetchone()
book = json.loads(setup[0])["book_id"] if setup else None
if args.policy:
    # Any other folder would be copied into the book, whatever it holds.
    named = args.policy.name == book and args.policy.parent.name == ".kosh-erasure"
    if not (named and args.policy.is_dir()):
        raise SystemExit(f"That isn’t this book’s deletion record. Use .kosh-erasure/{book}.")
elif erased:
    raise SystemExit("This backup has deletions, so the latest deletion record is needed.")
if (args.backup / ".requires-document-policy").exists():
    if not args.document_policy or not (args.document_policy / "scope.json").is_file():
        raise SystemExit("Latest document deletion journal is required for this library backup.")
shutil.copytree(args.backup, args.destination)
if args.document_policy:
    shutil.copytree(
        args.document_policy, args.destination / ".document-erasure-policy", dirs_exist_ok=True
    )
if args.policy:
    shutil.copytree(args.policy, args.destination / ".erasure-policy", dirs_exist_ok=True)
SQLiteStore(args.destination)
print(
    "Restored with erasure receipts applied. Financial approval history retained."
    if args.policy
    else "Restored. No deletions to apply, as you said. Financial approval history retained."
)
