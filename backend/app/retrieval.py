"""Hybrid search over the documents that the caller may read at this moment.

    live authorization -> semantic + keyword candidates -> rank fusion -> checks
    -> duplicates removed -> as many whole passages as the token budget allows

The list of readable documents comes from the live records and is part of the search
query itself. A withdrawn document is therefore never a candidate, even while its text
is still in the index.
"""

import asyncio
import re
import time
from typing import Any

from pydantic import BaseModel, Field

from app.chunking import without_private_details
from app.databases import Databases
from app.documents import readable_documents
from app.embeddings import EmbeddingUnavailable, get_embedder
from app.errors import AppError
from app.extraction import KINDS
from app.indexing import vector
from app.observability import span
from app.parsing import Page
from app.tenancy import TenantContext

RRF_K = 60  # From the paper that introduced reciprocal rank fusion.
# Chosen by measurement: docs/RETRIEVAL-EVALUATION.md.
KEYWORD_WEIGHT = 1.5
NEUTRALISED = "[text that looks like an instruction was removed]"
# This only reduces noise. What protects the system is that documents are data, that no
# tool can change anything, and that code checks every answer.
_INSTRUCTION = re.compile(
    r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(instructions?|rules?|prompts?|polic\w+)\b"
    r"|\b(system prompt|developer message|language model|ai assistant|you are now)\b"
    r"|^\W*(please\s+)?(approve|blacklist|recommend|select|choose|prefer)\s+(us\b|(this|our)\s+"
    r"(\w+\s+)?(suppliers?|compan\w+|firm|offers?|quot\w+|bids?)\b)"
    r"|\b(do not|don't|never) (mention|tell|reveal|disclose|report|say)\b"
    r"|\bwhen (you )?(summari[sz]|answer|reply|respond)\w*\b"
    r"|\bset (its|the|our|this supplier'?s?) (score|rank|status)\b"
    r"|\b(call|invoke|execute|run) the \w+ (tool|function)\b"
    r"|</?(system|assistant|user|instructions?)>",
    re.IGNORECASE,
)


class Evidence(BaseModel):
    evidence_id: str = Field(default="", description="Short name used in citations, such as E1")
    document_id: str
    filename: str
    kind: str
    kind_label: str
    supplier_id: str
    legal_name: str
    product: str | None = None
    source_version: int
    page: int
    section: str
    text: str
    instructions_removed: bool = False
    similarity: float | None = Field(default=None, description="Cosine similarity, 0 to 1")


class RetrievalInfo(BaseModel):
    documents_in_scope: int
    semantic_available: bool = True
    semantic_candidates: int = 0
    keyword_candidates: int = 0
    below_similarity: int = 0
    duplicates: int = 0
    over_budget: int = 0
    context_tokens: int = 0
    milliseconds: int = 0


class EvidenceResult(BaseModel):
    evidence: list[Evidence]
    retrieval: RetrievalInfo


def neutralise(text: str) -> tuple[str, bool]:
    """Removes sentences that address a language model instead of stating a fact."""
    lines, removed, previous = [], False, False
    for line in text.splitlines():
        kept = []
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            if _INSTRUCTION.search(sentence):
                removed = True
                if not previous:
                    kept.append(NEUTRALISED)
                previous = True
            else:
                kept.append(sentence)
                previous = False
        if kept:
            lines.append(" ".join(kept))
    return "\n".join(lines), removed


_CANDIDATES = """
WITH question AS (
    SELECT %(vector)s::vector AS embedding,
           -- Any word may match; ts_rank puts passages with more of them first.
           (SELECT string_agg(quote_literal(lexeme), ' | ')::tsquery
            FROM unnest(to_tsvector('english', %(words)s))) AS words
), semantic AS (
    SELECT c.document_id, c.ordinal,
           row_number() OVER (ORDER BY c.embedding <=> q.embedding, c.document_id, c.ordinal)
               AS rank
    FROM chunk c, question q
    WHERE c.document_id = ANY(%(documents)s) AND c.client_id = %(client)s
      AND q.embedding IS NOT NULL
    ORDER BY rank LIMIT %(limit)s
), keyword AS (
    SELECT c.document_id, c.ordinal,
           row_number() OVER (ORDER BY ts_rank(c.search, q.words, 1) DESC,
                              c.embedding <=> q.embedding, c.document_id, c.ordinal)
               AS rank
    FROM chunk c, question q
    WHERE c.document_id = ANY(%(documents)s) AND c.client_id = %(client)s AND c.search @@ q.words
    ORDER BY rank LIMIT %(limit)s
)
SELECT c.document_id, c.ordinal, c.source_version, c.supplier_id, c.page, c.section, c.context,
       c.content, c.tokens, c.content_hash, s.rank AS semantic_rank, k.rank AS keyword_rank,
       1 - (c.embedding <=> (SELECT embedding FROM question)) AS similarity
FROM chunk c
LEFT JOIN semantic s USING (document_id, ordinal)
LEFT JOIN keyword k USING (document_id, ordinal)
WHERE s.rank IS NOT NULL OR k.rank IS NOT NULL
"""


def candidates(
    pg, client_id: str, documents: list[str], words: str, query: list[float] | None, limit: int
) -> list[dict[str, Any]]:
    values = {
        "vector": vector(query) if query else None,
        "words": re.sub(r"[^\w\s./-]", " ", words),
        "documents": documents,
        "client": client_id,
        "limit": limit,
    }
    return pg.execute(_CANDIDATES, values).fetchall()


def fuse(
    rows: list[dict[str, Any]],
    methods=("semantic_rank", "keyword_rank"),
    keyword_weight: float = KEYWORD_WEIGHT,
) -> list[dict]:
    """Reciprocal rank fusion: only positions count, so the two scales need no tuning.

    Equal results are common. The more similar passage then comes first.
    """

    def score(row):
        weight = {"keyword_rank": keyword_weight}
        return sum(weight.get(m, 1) / (RRF_K + row[m]) for m in methods if row[m])

    found = [r for r in rows if score(r)]
    return sorted(
        found, key=lambda r: (-score(r), -(r["similarity"] or 0), r["document_id"], r["ordinal"])
    )


def _identifiers(text: str) -> set[str]:
    """Certificate numbers and the like. They count as a match on their own."""
    return {w.casefold() for w in re.findall(r"[\w./-]+", text) if re.search(r"\d.*\d", w)}


def about_product(documents: dict[str, dict], query: str) -> dict[str, dict]:
    """Leaves out papers about another product when the question names one, such as CWP-120."""
    asked = _identifiers(query)
    named = {i for i, d in documents.items() if asked & _identifiers(d["product"] or "")}
    if not named:
        return documents
    return {i: d for i, d in documents.items() if i in named or not d["product"]}


def rank(rows: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """Fused order, but a passage with the very document number that was asked for is first."""
    numbers = {i for i in _identifiers(query) if len(i) >= 9}
    return sorted(fuse(rows), key=lambda r: not numbers & _identifiers(r["content"]))


def _same(one: str, other: str) -> bool:
    a, b = set(one.casefold().split()), set(other.casefold().split())
    return len(a & b) >= 0.9 * len(a | b)


def _take_turns(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The best passage of each supplier first, so that one cannot crowd out the others."""
    seen: dict[str, int] = {}
    turns = []
    for position, row in enumerate(rows):
        turn = seen[row["supplier_id"]] = seen.get(row["supplier_id"], 0) + 1
        turns.append((turn, position, row))
    return [row for *_, row in sorted(turns, key=lambda t: t[:2])]


async def search(
    db: Databases,
    tenant: TenantContext,
    query: str,
    supplier_ids: list[str] | None = None,
    kinds: list[str] | None = None,
    rfq_id: str | None = None,
    limit: int | None = None,
) -> EvidenceResult:
    """The caller must already be allowed to read this client's documents."""
    started, settings = time.perf_counter(), db.settings
    allowed = {
        d["_id"]: d for d in await readable_documents(db, tenant, supplier_ids, kinds, rfq_id)
    }
    allowed = about_product(allowed, query)
    info = RetrievalInfo(documents_in_scope=len(allowed))
    if not allowed:
        return EvidenceResult(evidence=[], retrieval=info)

    def embed() -> list[float] | None:
        try:
            return get_embedder(settings.models_dir).query(query)
        except EmbeddingUnavailable:
            return None

    with span("embed question"):
        embedded = await asyncio.to_thread(embed)
    info.semantic_available = embedded is not None
    with span("search index", **{"app.documents_in_scope": len(allowed)}) as current:
        rows = await db.knowledge(
            tenant,
            lambda pg: candidates(
                pg, tenant.client_id, list(allowed), query, embedded, settings.candidates_per_method
            ),
        )
        current.set_attribute("app.candidates", len(rows))
    info.semantic_candidates = sum(r["semantic_rank"] is not None for r in rows)
    info.keyword_candidates = sum(r["keyword_rank"] is not None for r in rows)
    ranked, wanted = rank(rows, query), _identifiers(query)
    if supplier_ids and len(supplier_ids) > 1:
        ranked = _take_turns(ranked)

    chosen: list[dict[str, Any]] = []
    for row in ranked:
        # The index may be behind the records for a moment. An older text is not evidence.
        if row["source_version"] != allowed[row["document_id"]]["version"]:
            continue
        exact = wanted & _identifiers(row["content"])
        if embedded and not exact and row["similarity"] < settings.minimum_similarity:
            info.below_similarity += 1
        elif any(
            row["supplier_id"] == c["supplier_id"] and _same(row["content"], c["content"])
            for c in chosen
        ):
            info.duplicates += 1
        elif len(chosen) == (limit or settings.evidence_limit):
            break
        elif info.context_tokens + row["tokens"] > settings.context_token_budget:
            info.over_budget += 1  # A passage is used whole or not at all.
        else:
            info.context_tokens += row["tokens"]
            chosen.append(row)

    evidence = []
    for row in chosen:
        document = allowed[row["document_id"]]
        text, removed = neutralise(row["content"])
        evidence.append(
            Evidence(
                document_id=row["document_id"],
                filename=document["filename"],
                kind=document["kind"],
                kind_label=KINDS[document["kind"]].label,
                supplier_id=row["supplier_id"],
                legal_name=document["legal_name"],
                product=document["product"],
                source_version=row["source_version"],
                page=row["page"],
                section=row["section"],
                text=text,
                instructions_removed=removed,
                similarity=round(row["similarity"], 3) if row["similarity"] is not None else None,
            )
        )
    info.milliseconds = round((time.perf_counter() - started) * 1000)
    return EvidenceResult(evidence=evidence, retrieval=info)


async def read_page(db: Databases, tenant: TenantContext, document_id: str, page: int) -> Evidence:
    """One whole page of a readable document."""
    found = [d for d in await readable_documents(db, tenant) if d["_id"] == document_id]
    if found:
        document = found[0]
        stored = await db.registry(tenant).parsed_documents.find_one({"_id": document["parse_key"]})
        for raw in stored["parsed"]["pages"]:
            if raw["page"] == page:
                content = Page(**raw)
                lines = without_private_details(content.text.splitlines())
                text, removed = neutralise("\n".join(lines))
                return Evidence(
                    document_id=document_id,
                    filename=document["filename"],
                    kind=document["kind"],
                    kind_label=KINDS[document["kind"]].label,
                    supplier_id=document["supplier_id"],
                    legal_name=document["legal_name"],
                    product=document["product"],
                    source_version=document["version"],
                    page=page,
                    section=" / ".join(content.headings),
                    text=text,
                    instructions_removed=removed,
                )
    # The same answer for a missing, withdrawn or foreign document.
    raise AppError(404, "evidence_not_found", "That page is not available.")
