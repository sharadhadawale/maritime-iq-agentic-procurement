"""Cuts parsed pages into passages for search.

Structure first: a passage never crosses a page, so its page reference is exact, and a
section that fits is never cut. Only a section that is too long is cut, at the point
where its meaning changes most, and only then do two passages overlap.
"""

import re
from typing import Protocol

import numpy as np
from pydantic import BaseModel

from app.parsing import REMOVED, Page, remove_bank_details

CHUNKER_VERSION = "2"
# Passages may be sent to a model, which never needs to know whom to call.
_CONTACT_LINE = re.compile(
    r"^(?:contact(?: person| name)?|e-?mail(?: address)?|contact e-?mail|(?:tele|contact )?phone"
    r"|mobile)(?: number)?\s*:",
    re.IGNORECASE,
)
_CONTACT_VALUE = re.compile(r"[^\s@<>]+@[^\s@<>]+\.\w+|\+\d[\d ()-]{6,}\d")


class Counter(Protocol):
    def tokens(self, text: str) -> int: ...

    def passages(self, texts: list[str]) -> list[list[float]]: ...


class Chunk(BaseModel):
    page: int
    section: str
    content: str
    tokens: int


def _row(header: list[str], cells: list[str]) -> str:
    if len(cells) == 2:
        return f"{cells[0]}: {cells[1]}"
    return "; ".join(f"{h}: {c}" for h, c in zip(header, cells, strict=False) if c)


def _with_tables(page: Page) -> list[str]:
    """Puts each table row on one line, so that a value stays with its label."""
    lines = page.text.splitlines()
    for table in page.tables:
        if len(table.rows) < 2 or any(len(r) != len(table.rows[0]) for r in table.rows):
            continue
        cells = [part.strip() for row in table.rows for c in row for part in c.splitlines() if part]
        for start in range(len(lines) - len(cells) + 1):
            if cells and lines[start : start + len(cells)] == cells:
                rows = [_row(table.rows[0], [" ".join(c.split()) for c in r]) for r in table.rows]
                lines[start : start + len(cells)] = rows[1:]
                break
    return lines


def units(lines: list[str]) -> list[str]:
    """Whole sentences and whole 'label: value' lines, without the page's line breaks."""
    joined: list[str] = []
    for line in lines:
        line = line.strip()
        if not line or line == REMOVED:
            continue
        # A sentence that was broken by the page width continues in lower case.
        if joined and not re.search(r"[.:;!?]$", joined[-1]) and line[0].islower():
            joined[-1] += f" {line}"
        else:
            joined.append(line)
    return [s for line in joined for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", line)]


def _sections(page: Page, current: str) -> list[tuple[str, list[str]]]:
    headings, found = set(page.headings), [(current, [])]
    for line in _with_tables(page):
        if line in headings:
            found.append((line, []))
        else:
            found[-1][1].append(line)
    # A page that opens with its own heading does not continue the section before it.
    return [(n, units(ls)) for i, (n, ls) in enumerate(found) if i or any(map(str.strip, ls))]


def _cut(parts: list[str], size: int, overlap: int, counter: Counter) -> list[list[str]]:
    """Cuts a long section where neighbouring sentences are least alike."""
    counts = [counter.tokens(p) for p in parts]
    vectors = np.array(counter.passages(parts))
    likeness = (vectors[:-1] * vectors[1:]).sum(axis=1)
    pieces, start = [], 0
    while start < len(parts):
        end, total = start, 0
        while end < len(parts) and (end == start or total + counts[end] <= size):
            total += counts[end]
            end += 1
        if end < len(parts):
            # Look only at the second half, so that no passage becomes very small.
            half, seen = start + 1, counts[start]
            while half < end and seen < size / 2:
                seen += counts[half]
                half += 1
            end = (
                min(range(half, end + 1), key=lambda i: (likeness[i - 1], -i))
                if half <= end
                else end
            )
        pieces.append(parts[start:end])
        if end >= len(parts):
            break
        following, shared = end, 0
        while following - 1 > start and shared + counts[following - 1] <= overlap:
            following -= 1
            shared += counts[following]
        start = following
    return pieces


def without_private_details(lines: list[str]) -> list[str]:
    """The parser removed bank details already. Nothing is indexed without this second check."""
    kept = [p for p in remove_bank_details(lines)[0] if p != REMOVED]
    return [_CONTACT_VALUE.sub("[contact]", p) for p in kept if not _CONTACT_LINE.match(p)]


def make_chunks(pages: list[Page], size: int, overlap: int, counter: Counter) -> list[Chunk]:
    chunks: list[Chunk] = []
    section = ""

    def add(page: int, names: list[str], parts: list[str]) -> None:
        content = "\n".join(without_private_details(parts))
        if content:
            name = " / ".join(dict.fromkeys(n for n in names if n))
            chunks.append(
                Chunk(page=page, section=name, content=content, tokens=counter.tokens(content))
            )

    for page in pages:
        names: list[str] = []
        waiting: list[str] = []
        for name, parts in _sections(page, section):
            section = name or section
            text = [name, *parts] if name and parts and name in page.headings else parts
            if waiting and counter.tokens("\n".join([*waiting, *text])) > size:
                add(page.page, names, waiting)
                names, waiting = [], []
            if parts and counter.tokens("\n".join(text)) > size:
                for piece in _cut(parts, size, min(overlap, size // 2), counter):
                    add(page.page, [name], piece)
            else:
                # Short neighbouring sections share a passage. A bare title only names it.
                names.append(name)
                waiting += text
        add(page.page, names, waiting)
    return chunks
