"""Bounded local document editions, exact-span passages and reproducible lexical retrieval."""

import hashlib
import re
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

from kosh.common import DomainError, day, now, today
from kosh.ledger import INSTRUMENTS
from kosh.research_contracts import (
    Citation,
    DocumentInput,
    ExtractionTask,
    SearchInput,
    SearchResult,
    SourceDocument,
)
from kosh.storage import SQLiteStore, decode, encode

PARSER = "kosh-utf8-sections-1"
CHUNKER = "kosh-paragraph-spans-1"
STOP = set(
    (
        "a an the is are of to in on and or for with what how does do my me "
        "can i it that this which was were when why its about please tell "
        "show explain"
    ).split()
)


def terms(text: str, limit: int = 18) -> list[str]:
    return list(
        dict.fromkeys(
            t.casefold()
            for t in re.findall(r"[^\W_]+", text)
            if len(t) > 1 and t.casefold() not in STOP
        )
    )[:limit]


def parse_passages(content: str) -> list[dict[str, object]]:
    started = time.monotonic()
    if len(content.encode("utf-8")) > 150000 or "\x00" in content:
        raise DomainError("Use a UTF-8 document of at most 150KB, without binary content.")
    if re.search(r"<[/!a-zA-Z]|```|~~~|javascript:|data:|\]\s*\(\s*(?:file:|/)", content, re.I):
        raise DomainError(
            "Embedded HTML, code fences, executable links and local-path links "
            "are unsupported. Import plain text or simple Markdown paragraphs."
        )
    if any(ord(ch) < 32 and ch not in "\n\r\t" for ch in content):
        raise DomainError("The document contains unsupported control characters.")
    result: list[dict[str, object]] = []
    heading = "Document"
    for match in re.finditer(r"\S(?:[^\n]|\n(?!\s*\n))*", content):
        start, end = match.span()
        block = content[start:end].rstrip()
        end = start + len(block)
        if block.startswith("#") and "\n" not in block:
            heading = block.lstrip("# ")[:120]
            continue
        # Splits are exact character spans. No cleaned or reconstructed quote is substituted.
        for offset in range(start, end, 1200):
            finish = min(offset + 1200, end)
            passage = content[offset:finish]
            if not passage.strip():
                continue
            first_line = content.count("\n", 0, offset) + 1
            last_line = content.count("\n", 0, finish) + 1
            result.append(
                {
                    "start": offset,
                    "end": finish,
                    "text": passage,
                    "locator": f"{heading} · lines {first_line}–{last_line}",
                }
            )
            if len(result) > 200 or time.monotonic() - started > 1:
                raise DomainError("Document exceeds the 200-passage or one-second parsing limit.")
    if not result:
        raise DomainError("No citable prose was found in the document.")
    return result


def availability(document: SourceDocument, as_of: str, include_undated: bool) -> tuple[str, str]:
    recorded = (
        datetime.fromisoformat(document.created_at)
        .astimezone(ZoneInfo("Asia/Kolkata"))
        .date()
        .isoformat()
    )
    if recorded > as_of:
        return "hindsight", "It was added to this book after the date you asked about."
    if any(
        date is not None and date > as_of
        for date in [document.published, document.effective, document.accessed]
    ):
        return "hindsight", "One of its dates is later than the date you asked about."
    if document.published is None or document.accessed is None:
        return (
            "undated" if include_undated else "excluded_undated"
        ), "It has no publication date, so Kosh can’t tell how old it is."
    if (
        document.review_after
        and document.review_after < as_of
        or (day(as_of) - day(document.published)).days > 365
    ):
        return (
            "stale",
            "It’s more than a year old or past its review date, so look for a newer edition.",
        )
    return "dated", "Its dates are as entered. Kosh hasn’t checked who wrote it or if it’s right."


class Library:
    def __init__(self, store: SQLiteStore, clock: Callable[[], str] = now) -> None:
        self.store, self.clock = store, clock
        from kosh.document_erasure import initialize

        initialize(store)
        with closing(store.connect()) as db:
            try:
                db.execute("SELECT fts5_source_id()")
            except sqlite3.OperationalError as exc:
                raise DomainError("SQLite FTS5 is required for local source retrieval.") from exc

    def _documents(self, db: sqlite3.Connection) -> list[SourceDocument]:
        return [
            SourceDocument.model_validate(decode(row[0]))
            for row in db.execute(
                "SELECT payload FROM source_documents ORDER BY source_key,created_at,edition"
            )
        ]

    def _superseded(
        self, db: sqlite3.Connection, docs: list[SourceDocument], as_of: str
    ) -> set[str]:
        superseded = {
            d.supersedes_id
            for d in docs
            if d.supersedes_id
            and availability(d, as_of, False)[0] not in {"hindsight", "excluded_undated"}
        }
        for row in db.execute("SELECT payload FROM source_tombstones"):
            prior = decode(row[0])
            dates = [prior.get(k) for k in ["published", "accessed"]]
            effective = prior.get("effective")
            if (
                prior.get("supersedes_id")
                and all(v is not None and v <= as_of for v in dates)
                and (effective is None or effective <= as_of)
            ):
                recorded = (
                    datetime.fromisoformat(prior["created_at"])
                    .astimezone(ZoneInfo("Asia/Kolkata"))
                    .date()
                    .isoformat()
                )
                if recorded <= as_of:
                    superseded.add(prior["supersedes_id"])
        return {v for v in superseded if v}

    def documents(self, as_of: str | None = None) -> list[SourceDocument]:
        date = as_of or today().isoformat()
        day(date)
        with closing(self.store.connect()) as db:
            db.execute("BEGIN")
            docs = self._documents(db)
            superseded = self._superseded(db, docs, date)
        for doc in docs:
            status, reason = availability(doc, date, True)
            doc.status = "superseded" if doc.id in superseded else status
            doc.warnings = [reason] + (
                ["Rights remain unknown."] if doc.rights == "unknown" else []
            )
        return docs

    def snapshot_hash(self, docs: list[SourceDocument] | None = None) -> str:
        documents = docs if docs is not None else self.documents()
        identity = [d.model_dump(exclude={"content", "status", "warnings"}) for d in documents]
        return hashlib.sha256(encode(identity).encode()).hexdigest()

    def ingest(self, request: DocumentInput) -> SourceDocument:
        if (
            "/" in request.filename
            or "\\" in request.filename
            or request.filename in {".", ".."}
            or any(ord(ch) < 32 for ch in request.filename)
            or not request.filename.lower().endswith((".md", ".txt"))
            and not request.extraction_id
        ):
            raise DomainError(
                "Choose a basename ending .md or .txt; server paths are never accepted."
            )
        if any(instrument not in INSTRUMENTS for instrument in request.instruments):
            raise DomainError(
                "Tag only exact Kosh sample instrument IDs; ambiguous tickers are not inferred."
            )
        for value in [request.published, request.effective, request.accessed, request.review_after]:
            if value:
                day(value)
        if request.accessed and day(request.accessed) > today():
            raise DomainError("Access date cannot be in the future.")
        if request.published and request.accessed and request.published > request.accessed:
            raise DomainError("Publication must be on or before the entered access date.")
        if (
            bool(request.claim_key) != bool(request.claim_span)
            or request.claim_span
            and request.claim_span not in request.content
        ):
            raise DomainError(
                "A claim annotation needs a key and an exact passage from the document."
            )
        if request.rights != "unknown" and not request.rights_note.strip():
            raise DomainError("Explain the declared rights/provenance; do not infer a license.")
        passages = parse_passages(request.content)
        digest = hashlib.sha256(request.content.encode("utf-8")).hexdigest()
        with self.store.transaction() as db:
            extracted = None
            if request.extraction_id:
                task_row = db.execute(
                    "SELECT payload FROM extraction_tasks WHERE id=?", (request.extraction_id,)
                ).fetchone()
                if not task_row:
                    raise DomainError("Extraction does not belong to this book.")
                extracted = ExtractionTask.model_validate(decode(task_row[0]))
                if (
                    extracted.state not in {"ready", "indexed"}
                    or extracted.content != request.content
                    or extracted.filename != request.filename
                ):
                    raise DomainError(
                        "Review the completed extraction without changing its bytes or filename."
                    )
            old = db.execute(
                "SELECT payload FROM source_documents WHERE source_key=? AND edition=?",
                (request.source_key, request.edition),
            ).fetchone()
            if old:
                previous = SourceDocument.model_validate(decode(old[0]))
                if previous.content_hash != digest or any(
                    previous.model_dump().get(k) != v for k, v in request.model_dump().items()
                ):
                    raise DomainError(
                        "That source edition already exists with different content or "
                        "provenance. Import a new edition."
                    )
                date = today().isoformat()
                status, reason = availability(previous, date, True)
                previous.status = (
                    "superseded"
                    if previous.id in self._superseded(db, self._documents(db), date)
                    else status
                )
                previous.warnings = [reason] + (
                    ["Rights remain unknown."] if previous.rights == "unknown" else []
                )
                return previous
            if extracted and extracted.state == "indexed":
                raise DomainError(
                    "This extraction is already indexed as another edition. "
                    "Upload again to review a separate edition."
                )
            if db.execute(
                "SELECT 1 FROM source_tombstones WHERE source_key=? AND edition=?",
                (request.source_key, request.edition),
            ).fetchone():
                raise DomainError(
                    "This edition was removed. Its identity cannot be overwritten; choose"
                    " a new edition."
                )
            docs = self._documents(db)
            if len(docs) >= 20:
                raise DomainError(
                    "The local library supports 20 active document editions. Export/remove"
                    " an edition before importing another."
                )
            if request.supersedes_id:
                prior = next((d for d in docs if d.id == request.supersedes_id), None)
                if not prior or prior.source_key != request.source_key:
                    raise DomainError(
                        "A superseding edition must reference an existing edition of the same"
                        " source."
                    )
                if prior.published and request.published and request.published < prior.published:
                    raise DomainError(
                        "An amendment cannot be published before the edition it supersedes."
                    )
            document = SourceDocument(
                **request.model_dump(),
                id=hashlib.sha256(
                    f"{request.source_key}\0{request.edition}\0{digest}".encode()
                ).hexdigest()[:32],
                content_hash=digest,
                created_at=self.clock(),
                parser_version=PARSER,
                chunk_version=CHUNKER,
                passage_count=len(passages),
                original_hash=extracted.original_hash if extracted else None,
                mime=extracted.mime if extracted else None,
                byte_size=extracted.byte_size if extracted else None,
                status="dated",
                warnings=[],
            )
            status, reason = availability(document, today().isoformat(), True)
            document.status = status
            document.warnings = [reason] + (
                ["Rights remain unknown."] if document.rights == "unknown" else []
            )
            db.execute(
                "INSERT INTO source_documents VALUES(?,?,?,?,?,?)",
                (
                    document.id,
                    document.source_key,
                    document.edition,
                    digest,
                    document.created_at,
                    encode(document.model_dump()),
                ),
            )
            if extracted:
                extracted.state, extracted.document_id = "indexed", document.id
                db.execute(
                    "UPDATE extraction_tasks SET state=?,payload=? WHERE id=?",
                    (extracted.state, encode(extracted.model_dump()), extracted.id),
                )
            for ordinal, passage in enumerate(passages, 1):
                pid = f"{document.id}:p{ordinal}"
                db.execute(
                    "INSERT INTO source_passages VALUES(?,?,?,?)",
                    (pid, document.id, ordinal, encode(passage)),
                )
                db.execute(
                    "INSERT INTO passage_search(passage_id,text) VALUES(?,?)",
                    (pid, f"{document.title}\n{passage['text']}"),
                )
            return document

    def get(self, document_id: str) -> SourceDocument:
        doc = next((d for d in self.documents() if d.id == document_id), None)
        if doc is None:
            raise DomainError(
                "This source is no longer in the library. Preserved answer/journal "
                "passages remain readable."
            )
        return doc

    def passage(self, passage_id: str) -> Citation:
        with closing(self.store.connect()) as db:
            row = db.execute(
                "SELECT document_id,payload FROM source_passages WHERE id=?", (passage_id,)
            ).fetchone()
        if not row:
            raise DomainError(
                "The active passage was removed; inspect its preserved citation snapshot."
            )
        return self._citation(
            self.get(row["document_id"]), passage_id, decode(row["payload"]), None
        )

    def _citation(
        self, document: SourceDocument, pid: str, passage: dict[str, object], score: str | None
    ) -> Citation:
        start, end = int(str(passage["start"])), int(str(passage["end"]))
        if (
            hashlib.sha256(document.content.encode("utf-8")).hexdigest() != document.content_hash
            or document.content[start:end] != passage["text"]
        ):
            raise DomainError(
                "Stored source integrity differs from its exact hash/span. Citation withheld."
            )
        return Citation.model_validate(
            {
                **{
                    key: getattr(document, key)
                    for key in [
                        "source_key",
                        "edition",
                        "title",
                        "publisher",
                        "identifier",
                        "content_hash",
                        "published",
                        "effective",
                        "accessed",
                        "rights",
                        "rights_note",
                    ]
                },
                "document_id": document.id,
                "passage_id": pid,
                **passage,
                "status": document.status,
                "reason": " ".join(document.warnings),
                "score": score,
            }
        )

    def search(self, request: SearchInput) -> SearchResult:
        day(request.as_of)
        keywords = terms(request.query)
        excluded: dict[str, int] = {}
        with closing(self.store.connect()) as db:
            db.execute("BEGIN")
            docs = self._documents(db)
            superseded = self._superseded(db, docs, request.as_of)
            eligible = {}
            for doc in docs:
                if request.document_id is not None and doc.id != request.document_id:
                    continue
                # An explicit request for undated material is a metadata filter,
                # not permission to return a dated paragraph sharing a generic word.
                if re.search(r"\bundated\b", request.query, re.I) and doc.published is not None:
                    excluded["dated_outside_requested_scope"] = (
                        excluded.get("dated_outside_requested_scope", 0) + 1
                    )
                    continue
                status, reason = availability(doc, request.as_of, request.include_undated)
                if doc.id in superseded:
                    status = "superseded"
                if status in {"hindsight", "excluded_undated", "superseded"}:
                    excluded[status] = excluded.get(status, 0) + 1
                    continue
                doc.status, doc.warnings = status, [reason]
                if doc.rights == "unknown":
                    doc.warnings.append("Rights remain unknown.")
                eligible[doc.id] = doc
            rows: list[tuple[str, str, str, str | None]] = []
            if keywords and eligible and request.method == "fts5-bm25-v1":
                query = " OR ".join('"' + word + '"' for word in keywords)
                rows = [
                    (r["id"], r["document_id"], r["payload"], str(r["score"]))
                    for r in db.execute(
                        (
                            "SELECT p.id,p.document_id,p.payload,bm25(passage_search) AS score "
                            "FROM passage_search JOIN source_passages p ON "
                            "p.id=passage_search.passage_id WHERE passage_search MATCH ? AND "
                            "p.document_id IN (" + ",".join("?" for _ in eligible) + ") ORDER BY"
                            " score,p.id LIMIT ?"
                        ),
                        (query, *eligible, request.limit),
                    )
                ]
            elif keywords:
                ranked = []
                for row in db.execute("SELECT * FROM source_passages"):
                    document = eligible.get(row["document_id"])
                    if not document:
                        continue
                    tokens = set(terms(document.title + " " + decode(row["payload"])["text"], 1000))
                    score = len(tokens.intersection(keywords))
                    if score:
                        ranked.append((-score, row["id"], row["document_id"], row["payload"]))
                rows = [
                    (pid, did, payload, str(-score)) for score, pid, did, payload in sorted(ranked)
                ]
            citations = [
                self._citation(eligible[did], pid, decode(payload), score)
                for pid, did, payload, score in rows
                if did in eligible
            ][: request.limit]
            matched = {c.document_id for c in citations}
            claims: dict[str, set[str]] = {}
            for doc in eligible.values():
                if doc.id in matched and doc.claim_key:
                    claims.setdefault(doc.claim_key, set()).add(doc.claim_span)
            conflicts = [
                f"Entered assertions differ for {key}; inspect both exact passages."
                for key, values in claims.items()
                if len(values) > 1
            ]
        return SearchResult(
            query=request.query,
            as_of=request.as_of,
            method=request.method,
            snapshot_hash=self.snapshot_hash(docs),
            citations=citations,
            excluded=excluded,
            conflicts=conflicts,
            reason=(
                "Matching words identify candidate evidence, not proof that a passage"
                " supports a claim. Scores are ranks, not truth probabilities."
            )
            if citations
            else (
                "No eligible dated passage matched. Broaden the wording or import a "
                "source; do not infer an answer."
            ),
        )

    def reindex(self) -> int:
        with self.store.transaction() as db:
            db.execute("DELETE FROM passage_search")
            result = db.execute(
                "INSERT INTO passage_search(passage_id,text) "
                "SELECT p.id,json_extract(d.payload,'$.title') || char(10) || "
                "json_extract(p.payload,'$.text') FROM source_passages p "
                "JOIN source_documents d ON d.id=p.document_id "
                "ORDER BY p.document_id,p.ordinal"
            )
            return result.rowcount

    def remove(self, document_id: str) -> dict[str, str]:
        with self.store.transaction() as db:
            doc = next((d for d in self._documents(db) if d.id == document_id), None)
            if doc is None:
                raise DomainError("Source was not found in the active library.")
            db.execute(
                "DELETE FROM passage_search WHERE passage_id IN "
                "(SELECT id FROM source_passages WHERE document_id=?)",
                (document_id,),
            )
            identity = {
                key: getattr(doc, key)
                for key in [
                    "id",
                    "published",
                    "effective",
                    "accessed",
                    "created_at",
                    "supersedes_id",
                ]
            }
            from kosh.document_erasure import retain

            # Persist deletion intent outside the snapshot before deleting authoritative rows.
            retain(
                self.store,
                {
                    "id": doc.id,
                    "source_key": doc.source_key,
                    "edition": doc.edition,
                    "content_hash": doc.content_hash,
                    "deleted_at": self.clock(),
                    "identity": identity,
                    "extraction_id": doc.extraction_id,
                    "original_hash": doc.original_hash,
                },
            )
            db.execute(
                "INSERT INTO source_tombstones VALUES(?,?,?,?,?)",
                (doc.source_key, doc.edition, doc.content_hash, self.clock(), encode(identity)),
            )
            db.execute("DELETE FROM source_documents WHERE id=?", (document_id,))
            db.execute("DELETE FROM explanation_cache")
            if doc.extraction_id:
                db.execute("DELETE FROM extraction_tasks WHERE id=?", (doc.extraction_id,))
        if doc.original_hash:
            # Remove private original bytes only after authoritative deletion commits.
            with self.store.transaction() as db:
                remaining = db.execute(
                    "SELECT 1 FROM extraction_tasks "
                    "WHERE state NOT IN ('failed','cancelled') "
                    "AND json_extract(payload,'$.original_hash')=?",
                    (doc.original_hash,),
                ).fetchone()
                if not remaining:
                    (self.store.sources / f"{doc.original_hash}.upload").unlink(missing_ok=True)
        return {
            "status": "removed",
            "policy": (
                "Full document and search passages removed from the library. Identity"
                " tombstones and previously preserved answer/journal citations "
                "remain. Latest external deletion receipts prevent supported restores from "
                "reindexing this edition; older backups may physically retain it."
            ),
        }
