"""Keeps each client's search index equal to its accepted documents.

The index is a copy. `refresh_index` compares it with the live records and changes only
what differs, so it is safe to repeat, to run twice at once, and to run after any outage.
A document that is replaced, withdrawn or no longer allowed is removed, together with
every stored model answer that used it.
"""

import asyncio
import hashlib
import logging
from typing import Any

from pydantic import BaseModel

from app.chunking import CHUNKER_VERSION, make_chunks
from app.config import Settings
from app.databases import Databases
from app.documents import readable_documents
from app.embeddings import MODEL, get_embedder
from app.extraction import KINDS
from app.messaging import Event
from app.parsing import Page
from app.tenancy import TenantContext

logger = logging.getLogger(__name__)
CACHE_DAYS = 7


class IndexChange(BaseModel):
    added: int = 0
    replaced: int = 0
    removed: int = 0
    chunks: int = 0
    embedded: int = 0  # The other chunks had the same text as one that is stored already.


def _hash(*parts: Any) -> str:
    return hashlib.sha256("\x1f".join(map(str, parts)).encode()).hexdigest()


def _index_key(record: dict[str, Any], settings: Settings) -> str:
    return _hash(
        CHUNKER_VERSION,
        MODEL,
        settings.chunk_tokens,
        settings.chunk_overlap_tokens,
        record["parse_key"],
        record["supplier_id"],
        record["legal_name"],
        record["product"],
    )


def vector(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.7g}" for v in values) + "]"


def store_document(pg, tenant: TenantContext, record: dict, pages: list[Page], settings, embedder):
    """Chunks, embeds and stores one document. Returns (chunks, newly embedded)."""
    key = _index_key(record, settings)
    # Two workers may see the same event. The second one waits here and finds it done.
    pg.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (record["_id"],))
    current = pg.execute(
        "SELECT index_key FROM indexed_document WHERE document_id = %s", (record["_id"],)
    ).fetchone()
    if current and current["index_key"] == key:
        return 0, 0
    chunks = make_chunks(pages, settings.chunk_tokens, settings.chunk_overlap_tokens, embedder)
    owner = f"{record['legal_name']} ({record['supplier_id']})"
    about = [f"{owner}. {KINDS[record['kind']].label}. {c.section}" for c in chunks]
    texts = [f"{a}\n{c.content}" for a, c in zip(about, chunks, strict=True)]
    # A page of a manual rarely repeats which product it is about, so the keyword search is
    # told. In the vectors the name made all pages of one manual alike and results worse.
    contexts = [f"{a}. {record['product']}" if record["product"] else a for a in about]
    hashes = [_hash(MODEL, t) for t in texts]
    known = {
        r["content_hash"]: r["embedding"]
        for r in pg.execute(
            "SELECT DISTINCT ON (content_hash) content_hash, embedding::text AS embedding "
            "FROM chunk WHERE content_hash = ANY(%s)",
            (hashes,),
        )
    }
    new = {h: t for h, t in zip(hashes, texts, strict=True) if h not in known}
    if new:
        found = embedder.passages(list(new.values()))
        known |= {h: vector(v) for h, v in zip(new, found, strict=True)}
    pg.execute("DELETE FROM indexed_document WHERE document_id = %s", (record["_id"],))
    pg.execute(
        "INSERT INTO indexed_document (document_id, client_id, supplier_id, source_version, "
        "index_key, chunk_count) VALUES (%s, %s, %s, %s, %s, %s)",
        (
            record["_id"],
            tenant.client_id,
            record["supplier_id"],
            record["version"],
            key,
            len(chunks),
        ),
    )
    rows = [
        (
            record["_id"],
            ordinal,
            tenant.client_id,
            record["supplier_id"],
            record["version"],
            record["kind"],
            record["rfq_id"],
            c.page,
            c.section,
            context,
            c.content,
            c.tokens,
            digest,
            known[digest],
        )
        for ordinal, (c, context, digest) in enumerate(zip(chunks, contexts, hashes, strict=True))
    ]
    with pg.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO chunk (document_id, ordinal, client_id, supplier_id, source_version, "
            "kind, rfq_id, page, section, context, content, tokens, content_hash, embedding) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)",
            rows,
        )
    return len(chunks), len(new)


def remove_documents(pg, document_ids: list[str]) -> None:
    pg.execute("DELETE FROM indexed_document WHERE document_id = ANY(%s)", (document_ids,))
    pg.execute("DELETE FROM answer_cache WHERE document_ids && %s", (document_ids,))


async def refresh_index(db: Databases, tenant: TenantContext) -> IndexChange:
    settings, change = db.settings, IndexChange()
    wanted = {d["_id"]: d for d in await readable_documents(db, tenant)}

    def read(pg) -> dict[str, str]:
        rows = pg.execute("SELECT document_id, index_key FROM indexed_document")
        return {r["document_id"]: r["index_key"] for r in rows}

    present = await db.knowledge(tenant, read)
    gone = sorted(set(present) - set(wanted))
    if gone:
        await db.knowledge(tenant, lambda pg: remove_documents(pg, gone))
        change.removed = len(gone)
    changed = [d for i, d in wanted.items() if present.get(i) != _index_key(d, settings)]
    if not changed:
        return change
    embedder = await asyncio.to_thread(get_embedder, settings.models_dir)
    for record in changed:
        stored = await db.registry(tenant).parsed_documents.find_one({"_id": record["parse_key"]})
        pages = [Page(**p) for p in stored["parsed"]["pages"]]
        chunks, embedded = await db.knowledge(
            tenant,
            lambda pg, r=record, p=pages: store_document(pg, tenant, r, p, settings, embedder),
        )
        if record["_id"] in present:
            change.replaced += 1
        else:
            change.added += 1
        change.chunks += chunks
        change.embedded += embedded
    logger.info("search index changed: %s", change.model_dump())
    return change


async def document_changed(db: Databases, event: Event) -> None:
    """Worker: a document was accepted or withdrawn."""
    await refresh_index(db, TenantContext(event.client_id))


async def sweep(db: Databases, tenant: TenantContext) -> None:
    """Finds what no event announces, such as a supplier that a client no longer has."""
    await refresh_index(db, tenant)
    old = "DELETE FROM answer_cache WHERE created_at < now() - make_interval(days => %s)"
    await db.knowledge(tenant, lambda pg: pg.execute(old, (CACHE_DAYS,)))
