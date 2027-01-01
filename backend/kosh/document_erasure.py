"""Content-free document deletion receipts survive older database restoration."""

import os
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kosh.common import DomainError

if TYPE_CHECKING:
    from kosh.storage import SQLiteStore


def scope(store: "SQLiteStore") -> str:
    with closing(store.connect()) as db:
        return str(db.execute("SELECT scope FROM library_identity WHERE id=1").fetchone()[0])


def directory(store: "SQLiteStore") -> Path:
    return store.directory.parent / ".kosh-document-erasure" / scope(store)


def sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def durable_directory(path: Path) -> None:
    # Both journal levels must survive a crash before an authoritative deletion commits.
    if not path.parent.exists():
        path.parent.mkdir(mode=0o700, exist_ok=True)
        sync_directory(path.parent.parent)
    if not path.exists():
        path.mkdir(mode=0o700, exist_ok=True)
        sync_directory(path.parent)


def initialize(store: "SQLiteStore") -> None:
    from kosh.storage import encode

    root = directory(store)
    durable_directory(root)
    anchor = root / "scope.json"
    if not anchor.exists():
        fd = os.open(anchor, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(encode({"scope": scope(store)}))
            handle.flush()
            os.fsync(handle.fileno())
        sync_directory(root)


def retain(store: "SQLiteStore", receipt: dict[str, Any]) -> None:
    from kosh.storage import encode

    initialize(store)
    path = directory(store) / (receipt["id"] + ".json")
    if path.exists():
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(encode({"scope": scope(store), **receipt}))
        handle.flush()
        os.fsync(handle.fileno())
    sync_directory(path.parent)


def apply(store: "SQLiteStore") -> None:
    from kosh.storage import decode, encode

    roots = [directory(store), store.directory / ".document-erasure-policy"]
    marker = store.directory / ".requires-document-policy"
    if marker.exists() and not any((root / "scope.json").is_file() for root in roots):
        raise DomainError(
            "Restore requires the latest document deletion journal; library remains closed."
        )
    for root in roots:
        if not root.exists():
            continue
        anchor = root / "scope.json"
        if not anchor.exists() or decode(anchor.read_text()).get("scope") != scope(store):
            raise DomainError("Document deletion journal is missing or belongs to another library.")
        for path in sorted(root.glob("*.json")):
            if path.name == "scope.json":
                continue
            receipt = decode(path.read_text())
            if receipt.get("scope") != scope(store):
                raise DomainError("Document deletion receipt belongs to another library.")
            with store.transaction() as db:
                db.execute(
                    "DELETE FROM passage_search WHERE passage_id IN "
                    "(SELECT id FROM source_passages WHERE document_id=?)",
                    (receipt["id"],),
                )
                db.execute("DELETE FROM source_documents WHERE id=?", (receipt["id"],))
                db.execute(
                    "INSERT OR IGNORE INTO source_tombstones VALUES(?,?,?,?,?)",
                    (
                        receipt["source_key"],
                        receipt["edition"],
                        receipt["content_hash"],
                        receipt["deleted_at"],
                        encode(receipt["identity"]),
                    ),
                )
                extraction = receipt.get("extraction_id")
                if extraction:
                    db.execute("DELETE FROM extraction_tasks WHERE id=?", (extraction,))
                db.execute("DELETE FROM explanation_cache")
            original = receipt.get("original_hash")
            if original:
                with closing(store.connect()) as db:
                    referenced = db.execute(
                        "SELECT 1 FROM extraction_tasks "
                        "WHERE state NOT IN ('failed','cancelled') "
                        "AND json_extract(payload,'$.original_hash')=?",
                        (original,),
                    ).fetchone()
                if not referenced:
                    (store.sources / f"{original}.upload").unlink(missing_ok=True)
