"""Turns an untrusted file into text, page by page, with PyMuPDF.

The work runs in a separate process: python -m app.parsing. It has a time limit,
it receives none of this service's passwords, and a crash there harms nothing here.
Bank details are removed before anything is stored, shown or sent to a model.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from app.config import Settings

PARSER_VERSION = "1"
Method = Literal["TEXT", "OCR"]
MAX_PAGE_CHARACTERS = 50_000
MIN_READABLE = 15  # letters and digits; fewer means there is nothing to read
REMOVED = "[bank details removed]"

_BANK_LABEL = re.compile(
    r"\b(iban|swift|bic|sort code|routing (no|number)|bank\w*|beneficiary"
    r"|account (no|number|name|holder|reference))\b",
    re.IGNORECASE,
)
_BANK_VALUE = re.compile(
    r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b|\bFICT-BANK[A-Z0-9-]*"
)


class Table(BaseModel):
    rows: list[list[str]]


class Page(BaseModel):
    page: int
    method: Method
    text: str
    headings: list[str] = []
    tables: list[Table] = []


class Parsed(BaseModel):
    method: Literal["TEXT", "OCR", "MIXED"]
    pages: list[Page]
    bank_lines_removed: int = 0


class ParseError(Exception):
    """The file cannot be read. `code` is shown to the user."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def file_type(content: bytes) -> str | None:
    """Decided by the first bytes. The name and the declared type are only claims."""
    if content.startswith(b"%PDF-"):
        return "pdf"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content.startswith(b"\xff\xd8\xff"):
        return "jpg"
    return None


def remove_bank_details(lines: list[str]) -> tuple[list[str], int]:
    """Drops each line that names or looks like a bank detail, and a value below its label."""
    kept, removed, label_only = [], 0, False
    for line in lines:
        named = _BANK_LABEL.search(line)
        if named or _BANK_VALUE.search(line) or (label_only and re.search(r"\d", line)):
            kept.append(REMOVED)
            removed += 1
            # "IBAN" alone on a line means that its value comes next.
            label_only = bool(named) and not re.search(r"\d", line)
        else:
            kept.append(line)
            label_only = False
    return kept, removed


# --- Inside the separate process


def _readable(text: str) -> int:
    return sum(c.isalnum() for c in text)


def _lines(textpage_dict: dict[str, Any]) -> list[tuple[str, float]]:
    """Text lines from top to bottom, each with its largest font size."""
    found = []
    for block in textpage_dict["blocks"]:
        for line in block.get("lines", []):
            text = "".join(s["text"] for s in line["spans"]).strip()
            if text:
                size = max(s["size"] for s in line["spans"])
                found.append((round(line["bbox"][1]), line["bbox"][0], text, size))
    found.sort(key=lambda item: item[:2])
    return [(text, size) for _, _, text, size in found]


def _headings(lines: list[tuple[str, float]]) -> list[str]:
    if not lines:
        return []
    sizes = sorted(size for _, size in lines)
    normal = sizes[len(sizes) // 2]
    return [text for text, size in lines if size >= normal * 1.2 and len(text) <= 120]


def _parse(content: bytes, kind: str, max_pages: int, dpi: int, tessdata: str) -> dict[str, Any]:
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    try:
        document = pymupdf.open(stream=content, filetype=kind)
        if document.needs_pass:
            raise ParseError("PASSWORD_PROTECTED")
        if document.page_count == 0:
            raise ParseError("CORRUPT")
        if document.page_count > max_pages:
            raise ParseError("TOO_MANY_PAGES")
        if not document.is_pdf:  # A photo becomes a one-page PDF, so one route handles both.
            document = pymupdf.open(stream=document.convert_to_pdf(), filetype="pdf")
        pages, removed = [], 0
        for number, page in enumerate(document, 1):
            method: Method = "TEXT"
            tables = []
            layout = page.get_text("dict")
            if _readable(page.get_text()) < MIN_READABLE and page.get_images():
                if not (Path(tessdata) / "eng.traineddata").is_file():
                    raise ParseError("OCR_UNAVAILABLE")
                method = "OCR"
                scan = page.get_textpage_ocr(language="eng", dpi=dpi, full=True, tessdata=tessdata)
                layout = page.get_text("dict", textpage=scan)
            else:
                # Tables are found by their lines. Looking for them takes most of the time,
                # so a page without any drawing is not searched.
                found = page.find_tables().tables if page.get_cdrawings() else []
                for table in found:
                    rows = [[(c or "").strip() for c in row] for row in table.extract()]
                    clean = []
                    for row in rows:
                        if remove_bank_details([" ".join(row)])[1]:
                            row = [REMOVED]
                        clean.append(row)
                    tables.append({"rows": clean})
            lines = _lines(layout)
            text, count = remove_bank_details([text for text, _ in lines])
            removed += count
            # Font sizes from OCR are guesses, so headings come only from real text.
            headings = _headings(lines) if method == "TEXT" else []
            pages.append(
                {
                    "page": number,
                    "method": method,
                    "text": "\n".join(text)[:MAX_PAGE_CHARACTERS],
                    "headings": remove_bank_details(headings)[0],
                    "tables": tables,
                }
            )
    except ParseError:
        raise
    except Exception as exc:
        raise ParseError("CORRUPT") from exc
    methods = {p["method"] for p in pages}
    if sum(_readable(p["text"]) for p in pages) < MIN_READABLE:
        raise ParseError("UNREADABLE_SCAN" if "OCR" in methods else "NO_TEXT")
    return {
        "method": methods.pop() if len(methods) == 1 else "MIXED",
        "pages": pages,
        "bank_lines_removed": removed,
    }


def main() -> None:
    kind, max_pages, dpi, tessdata = sys.argv[1:]
    try:
        result = _parse(sys.stdin.buffer.read(), kind, int(max_pages), int(dpi), tessdata)
    except ParseError as exc:
        result = {"error": exc.code}
    sys.stdout.buffer.write(json.dumps(result).encode())


# --- In the worker


def parse(content: bytes, settings: Settings) -> Parsed:
    """Blocks until the separate process ends. Call it through asyncio.to_thread."""
    kind = file_type(content)
    if not kind:
        raise ParseError("CORRUPT")
    command = [
        sys.executable,
        "-m",
        "app.parsing",
        kind,
        str(settings.max_pages),
        str(settings.ocr_dpi),
        str(settings.tessdata_dir or "missing"),
    ]
    # Only what Python needs to start: no password or key reaches the parser.
    environment = {k: v for k in ("PATH", "SYSTEMROOT") if (v := os.environ.get(k))}
    try:
        done = subprocess.run(  # noqa: S603 - fixed command, and the file arrives on stdin
            command,
            input=content,
            capture_output=True,
            timeout=settings.parse_timeout_seconds,
            env=environment,
            cwd=Path(__file__).resolve().parents[1],
        )
    except subprocess.TimeoutExpired as exc:
        raise ParseError("TOOK_TOO_LONG") from exc
    if done.returncode:
        raise ParseError("CORRUPT")
    # Libraries may print notices, so only the last line is the answer.
    result = json.loads(done.stdout.splitlines()[-1])
    if "error" in result:
        raise ParseError(result["error"])
    return Parsed(**result)


if __name__ == "__main__":
    main()
