"""Bounded local extraction. Original bytes never become financial observations."""

import base64
import binascii
import io
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

from kosh.common import DomainError

MAX_BYTES = 20 * 1024 * 1024
MAX_TEXT = 150000
EXTRACTOR = "kosh-local-extraction-1"


class EvidenceHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ignored: list[str] = []
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "form", "nav", "iframe", "svg", "noscript"}:
            self.ignored.append(tag)
        if not self.ignored and re.fullmatch(r"h[1-6]", tag):
            self.parts.append("\n\n" + "#" * int(tag[1]) + " ")
        elif not self.ignored and tag in {"p", "div", "br", "tr", "section"}:
            self.parts.append("\n\n")

    def handle_endtag(self, tag: str) -> None:
        if self.ignored and self.ignored[-1] == tag:
            self.ignored.pop()
        if not self.ignored and tag in {"p", "div", "tr", "section", "h1", "h2", "h3"}:
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if not self.ignored:
            self.parts.append(data)


def decode_upload(filename: str, encoded: str) -> bytes:
    if (
        Path(filename).name != filename
        or "\\" in filename
        or any(ord(c) < 32 for c in filename)
        or Path(filename).suffix.lower() not in {".txt", ".md", ".pdf", ".html", ".htm", ".docx"}
    ):
        raise DomainError("Choose a text, Markdown, PDF, HTML or DOCX basename; paths are refused.")
    if len(encoded) > (MAX_BYTES + 2) // 3 * 4:
        raise DomainError("The document exceeds the 20 MiB upload limit.")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise DomainError("The upload is not valid base64.") from exc
    if not data or len(data) > MAX_BYTES:
        raise DomainError("Choose a non-empty document of at most 20 MiB.")
    return data


def extract(filename: str, data: bytes) -> tuple[str, str, list[str]]:
    suffix = Path(filename).suffix.lower()
    warnings: list[str] = []
    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise DomainError("The file is not a PDF despite its extension.")
        if not shutil.which("pdftotext") or not shutil.which("prlimit"):
            raise DomainError(
                "Local PDF extraction needs poppler-utils and util-linux; no cloud OCR is used."
            )
        with tempfile.TemporaryDirectory(prefix="kosh-extract-") as directory:
            original = Path(directory) / "input.pdf"
            output = Path(directory) / "output.txt"
            original.write_bytes(data)
            try:
                result = subprocess.run(
                    [
                        "prlimit",
                        "--as=536870912",
                        "--cpu=12",
                        "--fsize=1048576",
                        "--",
                        "pdftotext",
                        "-q",
                        "-l",
                        "201",
                        "-layout",
                        "-enc",
                        "UTF-8",
                        str(original),
                        str(output),
                    ],
                    timeout=15,
                    capture_output=True,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise DomainError(
                    "PDF extraction timed out after 15 seconds; split the document."
                ) from exc
            if result.returncode or not output.exists():
                raise DomainError(
                    "PDF extraction failed. Unlock encrypted files locally or use a text export."
                )
            text = output.read_text(encoding="utf-8")
        pages = text.split("\f")
        if not pages[-1].strip():
            pages.pop()
        if len(pages) > 200:
            raise DomainError("PDF has more than 200 pages; split it before import.")
        if sum(len(p.strip()) for p in pages) < 20:
            raise DomainError(
                "This document needs OCR. Import a locally OCR-processed "
                "text-based PDF or text export."
            )
        text = "\n\n".join(f"# Page {i}\n\n{page.strip()}" for i, page in enumerate(pages, 1))
        warnings.append(
            "PDF layout extraction preserves page numbers; verify tables against the original."
        )
        mime = "application/pdf"
    elif suffix == ".docx":
        if not data.startswith(b"PK"):
            raise DomainError("The file is not a DOCX archive despite its extension.")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                entries = archive.infolist()
                if len(entries) > 1000 or sum(e.file_size for e in entries) > MAX_BYTES:
                    raise DomainError("DOCX decompression exceeds the local size/entry limit.")
                if any(
                    ".." in Path(e.filename).parts
                    or e.filename.startswith("/")
                    or "\\" in e.filename
                    or ":" in e.filename
                    or stat.S_ISLNK(e.external_attr >> 16)
                    for e in entries
                ):
                    raise DomainError("DOCX archive contains unsafe paths.")
                if any(Path(e.filename).name.casefold() == "vbaproject.bin" for e in entries):
                    raise DomainError("Macro-bearing documents are not supported.")
                xml = archive.read("word/document.xml")
        except (zipfile.BadZipFile, KeyError, RuntimeError) as exc:
            raise DomainError(
                "The DOCX is malformed, encrypted or missing its document body."
            ) from exc
        try:
            markup = xml.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise DomainError("Use a DOCX file with a UTF-8 document body.") from exc
        if "<!DOCTYPE" in markup.upper() or "<!ENTITY" in markup.upper() or "\0" in markup:
            raise DomainError("DOCX XML declarations/entities are refused.")
        try:
            root = ElementTree.fromstring(xml)
        except ElementTree.ParseError as exc:
            raise DomainError("The DOCX document XML is truncated or invalid.") from exc
        paragraphs = []
        for p in root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"):
            paragraphs.append(
                "".join(
                    t.text or ""
                    for t in p.iter(
                        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"
                    )
                )
            )
        text = "\n\n".join(paragraphs)
        mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        warnings.append(
            "DOCX paragraphs are preserved; page numbers depend on rendering and are unavailable."
        )
    else:
        if data.startswith((b"%PDF-", b"PK\x03\x04", b"PK\x05\x06")):
            raise DomainError("The file's binary format does not match its text extension.")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise DomainError("Use UTF-8 text, or a supported text-based PDF/DOCX export.") from exc
        if suffix in {".html", ".htm"}:
            if not re.search(r"<(?:!doctype\s+html|html|head|body|article|p|h[1-6])\b", text, re.I):
                raise DomainError("The file has no recognizable HTML structure.")
            parser = EvidenceHTML()
            parser.feed(text)
            text = "".join(parser.parts)
            mime = "text/html"
            warnings.append(
                "HTML active content, forms and navigation removed; "
                "no links or resources were fetched."
            )
        else:
            mime = "text/markdown" if suffix == ".md" else "text/plain"
    text = text.replace("\r\n", "\n").strip()
    if len(text.encode()) > MAX_TEXT or len(text) < 20 or "\x00" in text:
        raise DomainError(
            "Extracted text needs 20 bytes to 150 KB without binary content; split large documents."
        )
    return text, mime, warnings
