"""Explicitly requested authored sample imports; never downloads a source."""

import json
from pathlib import Path

from kosh.library import Library
from kosh.research_contracts import DocumentInput, SourceDocument

FIXTURE_ROOT = Path(__file__).resolve().parents[2] / "fixtures/library"


def load_sample_library(library: Library) -> list[SourceDocument]:
    manifest = json.loads((FIXTURE_ROOT / "manifest.json").read_text())
    editions: dict[tuple[str, str], str] = {}
    result = []
    for item in manifest["documents"]:
        source = dict(item)
        filename = source.pop("content_file")
        supersedes = source.pop("supersedes_edition", None)
        if supersedes:
            source["supersedes_id"] = editions[(source["source_key"], supersedes)]
        source["content"] = (FIXTURE_ROOT / filename).read_text()
        document = library.ingest(DocumentInput.model_validate(source))
        editions[(document.source_key, document.edition)] = document.id
        result.append(document)
    return result
