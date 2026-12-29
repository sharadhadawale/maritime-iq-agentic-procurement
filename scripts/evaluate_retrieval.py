"""Measures retrieval settings on the synthetic documents, with the real model and database.

Uses a throw-away PostgreSQL database (prefix "eval_") and the application's own code.
--rerank also tries a cross-encoder, which is downloaded once (about 80 MB).
--held-out uses the questions that were kept apart, instead of those used for choices.
"""

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from psycopg import sql  # noqa: E402

from app import bootstrap  # noqa: E402
from app.config import AdminSettings, get_settings  # noqa: E402
from app.databases import postgres_connect  # noqa: E402
from app.embeddings import get_embedder  # noqa: E402
from app.extraction import extract_by_rules  # noqa: E402
from app.indexing import store_document  # noqa: E402
from app.parsing import parse  # noqa: E402
from app.retrieval import about_product, candidates, fuse, rank  # noqa: E402
from app.tenancy import TenantContext  # noqa: E402

TENANT = TenantContext("northstar")
NAMES = {
    "SUP-001": "Harbour Crest Marine Supplies Ltd",
    "SUP-002": "Blue Anchor Engine Parts GmbH",
    "SUP-004": "Coral Bay Lubricants Pte",
}


def load(settings) -> list[tuple[dict, list]]:
    """The four long documents, and the readable short ones from P2 as distractors."""
    found = []
    for folder in ("knowledge-documents", "supplier-documents"):
        for d in json.loads((ROOT / "data" / folder / "manifest.json").read_text("utf-8")):
            if d.get("scanned"):
                continue
            record = {
                "_id": d["file"].removesuffix(".pdf"),
                "kind": d["kind"],
                "supplier_id": d["supplier_id"],
                "legal_name": NAMES[d["supplier_id"]],
                "version": 1,
                "rfq_id": None,
                "parse_key": d["file"],
            }
            found.append((record, ROOT / "data" / folder / d["file"]))
    with ThreadPoolExecutor(4) as pool:  # Each file is read in a process of its own.
        parsed = list(pool.map(lambda item: parse(item[1].read_bytes(), settings), found))
    result = []
    for (record, _), p in zip(found, parsed, strict=True):
        fields = {f.name: f.value for f in extract_by_rules(record["kind"], p.pages)}
        result.append((record | {"product": fields.get("product")}, p.pages))
    return result


def load_questions(chosen: str) -> list[dict]:
    data = ROOT / "data"
    cases = json.loads((data / "evaluation" / "cases.json").read_text("utf-8"))["search"]
    found = [c | {"supplier_id": None} for c in cases if c["set"] == chosen]
    if chosen == "development":
        path = data / "knowledge-documents" / "questions.json"
        found = json.loads(path.read_text("utf-8")) + found
    return found


def measure(rows_for, questions: list[dict], order, limit: int) -> dict:
    hits, reciprocal, tokens, answerable = 0, 0.0, 0, 0
    for q in questions:
        if not q["expected_words"]:
            continue
        answerable += 1
        ranked = order(q, rows_for(q))[:limit]
        tokens += sum(r["tokens"] for r in ranked)
        for position, r in enumerate(ranked, 1):
            text = " ".join(r["content"].split())
            if r["document_id"] == q["document"] and q["expected_words"] in text:
                hits += 1
                reciprocal += 1 / position
                break
    return {
        "found": f"{hits}/{answerable}",
        "mrr": round(reciprocal / answerable, 3),
        "tokens": round(tokens / answerable),
    }


def main() -> None:
    settings = get_settings()
    admin = AdminSettings(database_prefix="eval_")
    bootstrap.set_up_knowledge(admin, TENANT)
    embedder = get_embedder(settings.models_dir)
    questions = load_questions("held_out" if "--held-out" in sys.argv else "development")
    answerable = sum(bool(q["expected_words"]) for q in questions)
    print(f"{answerable} answerable and {len(questions) - answerable} other questions")
    documents = load(settings)
    vectors = {q["question"]: embedder.query(q["question"]) for q in questions}
    password = settings.knowledge_password(TENANT.client_id)
    name = "eval_" + TENANT.knowledge_database
    fused = lambda q, rows: rank(rows, q["question"])  # noqa: E731
    semantic = lambda q, rows: fuse(rows, ("semantic_rank",))  # noqa: E731
    keyword = lambda q, rows: fuse(rows, ("keyword_rank",))  # noqa: E731
    try:
        with postgres_connect(settings, name, "eval_" + TENANT.knowledge_user, password) as pg:

            def rows_for(limit):
                def find(q):
                    allowed = {
                        d["_id"]: d
                        for d, _ in documents
                        if q["supplier_id"] in (None, d["supplier_id"])
                    }
                    allowed = list(about_product(allowed, q["question"]))
                    vector = vectors[q["question"]]
                    return candidates(pg, TENANT.client_id, allowed, q["question"], vector, limit)

                return find

            def index(size: int, overlap: int) -> int:
                pg.execute("DELETE FROM indexed_document")
                used = settings.model_copy(
                    update={"chunk_tokens": size, "chunk_overlap_tokens": overlap}
                )
                return sum(
                    store_document(pg, TENANT, d, p, used, embedder)[0] for d, p in documents
                )

            print("Chunk size (hybrid, 10 candidates per method)")
            for size, overlap in ((600, 100), (300, 50), (200, 40), (120, 20)):
                count = index(size, overlap)
                for limit in (3, 5):
                    result = measure(rows_for(10), questions, fused, limit)
                    print(f"  {size:>4}/{overlap:<4} {count:>3} chunks, top {limit}: {result}")

            size, overlap = settings.chunk_tokens, settings.chunk_overlap_tokens
            index(size, overlap)
            print(f"Method ({size}/{overlap}, 10 candidates per method, top 5)")
            for label, order in (
                ("semantic", semantic),
                ("keyword", keyword),
                ("hybrid", fused),
            ):
                print(f"  {label:<9}{measure(rows_for(10), questions, order, 5)}")
            print("Weight of the keyword rank (hybrid, 10 candidates)")
            for weight in (1, 1.5, 2, 3):
                weighted = lambda q, rows, w=weight: fuse(rows, keyword_weight=w)  # noqa: E731
                results = [measure(rows_for(10), questions, weighted, n) for n in (1, 3, 5)]
                shown = ", ".join(f"top {n} {r['found']}" for n, r in zip((1, 3, 5), results, strict=True))
                print(f"  {weight:>3}: {shown}, mrr {results[2]['mrr']}")
            print("Candidates per method (hybrid)")
            for count in (3, 5, 10, 20):
                results = [measure(rows_for(count), questions, fused, n) for n in (1, 3, 5)]
                print(f"  {count:>2}: top 1 {results[0]}, top 3 {results[1]}, top 5 {results[2]}")

            print("Best similarity per question")
            best = {True: [], False: []}
            for q in questions:
                rows = rows_for(10)(q)
                best[bool(q["expected_words"])].append(max(r["similarity"] for r in rows))
            for label, values in (
                ("answerable", best[True]),
                ("no answer", best[False]),
            ):
                print(f"  {label}: {min(values):.3f} to {max(values):.3f}")

            for limit in (0.5, 0.55, 0.58, 0.6, 0.65):
                kept, refused = (
                    sum(v >= limit for v in best[True]),
                    sum(v < limit for v in best[False]),
                )
                print(
                    f"  minimum {limit}: keeps {kept}/{answerable} answerable, "
                    f"refuses {refused}/{len(questions) - answerable} others"
                )

            started = time.perf_counter()
            for q in questions:
                rows_for(10)(q)
            each = (time.perf_counter() - started) * 1000 / len(questions)
            print(f"Database time per search: {each:.1f} ms")

            if "--rerank" in sys.argv:
                from fastembed.rerank.cross_encoder import TextCrossEncoder

                model = TextCrossEncoder(
                    "Xenova/ms-marco-MiniLM-L-6-v2",
                    cache_dir=str(settings.models_dir),
                    threads=2,
                )
                spent, known = [], {}

                def rerank(q, rows):
                    if q["question"] in known:
                        return known[q["question"]]
                    first, begin = fuse(rows), time.perf_counter()
                    texts = [f"{r['context']}\n{r['content']}" for r in first]
                    scores = list(model.rerank(q["question"], texts))
                    spent.append(time.perf_counter() - begin)
                    order = sorted(range(len(first)), key=lambda i: -scores[i])
                    known[q["question"]] = [first[i] for i in order]
                    return known[q["question"]]

                print("Reranking (hybrid candidates, then a cross-encoder)")
                for limit in (1, 3, 5):
                    without = measure(rows_for(10), questions, fused, limit)
                    print(f"  top {limit}: without {without}")
                    print(f"         with    {measure(rows_for(10), questions, rerank, limit)}")
                print(f"  extra time per search: {sum(spent) / len(spent) * 1000:.0f} ms")
    finally:
        password = admin.postgres_password.get_secret_value()
        with postgres_connect(admin, "knowledge", "erp", password, autocommit=True) as server:
            server.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
            user = sql.Identifier("eval_" + TENANT.knowledge_user)
            server.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(user))


if __name__ == "__main__":
    main()
