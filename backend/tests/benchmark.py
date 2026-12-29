"""Measures the P4 benchmark: documents, retrieval, answers, agent and cost.

The labels are in data/evaluation/benchmark.json and unseen_documents.py. They were committed
before the first measurement. Every check here is plain comparison. No language model judges.
"""

import asyncio
import json
import math
import re
import time
import uuid
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

import pymupdf
import unseen_documents
from conftest import TESSDATA, make_settings, offline_model
from quality import CHARACTERS_PER_TOKEN, FOLDER, PRIVATE, SECRET, Meter, percentile, quotes, said
from test_workflows import BLUE, NORTH, STAFF, Erp
from test_workflows_documents import ANCHOR, CREST

from app import agent, assistant
from app.config import REPO_ROOT
from app.documents import readable_documents
from app.embeddings import get_embedder
from app.extraction import extract
from app.knowledge_samples import build as knowledge_documents
from app.model_gateway import ModelError, ModelGateway
from app.names import normalise_name
from app.parsing import parse
from app.retrieval import about_product, candidates, fuse, rank
from app.routing import Entities, Route
from app.samples import certificate, render
from app.tenancy import TenantContext

LABELS = json.loads((FOLDER / "benchmark.json").read_text("utf-8"))
SETS = ("development", "held_out")


def share(results: list[bool]) -> dict:
    return {"passed": sum(results), "of": len(results)}


def by_set(rows: list[dict], key: str) -> dict:
    """{set: {passed, of}} for the rows where the question has an expectation (not None)."""
    return {s: share([r[key] for r in rows if r["set"] == s and r[key] is not None]) for s in SETS}


def times(values: list[float]) -> dict:
    return {
        "n": len(values),
        "p50_ms": round(percentile(values, 0.5), 1),
        "p95_ms": round(percentile(values, 0.95), 1),
        "max_ms": round(max(values), 1),
    }


# --- Documents


def _known_documents() -> list[tuple[str, bytes, dict]]:
    """The P2 samples. The rules were built with them, so they only show that nothing broke."""
    folder = REPO_ROOT / "data" / "supplier-documents"
    return [
        (
            d["kind"],
            (folder / d["file"]).read_bytes(),
            {k: (v, None) if v is not None else None for k, v in d["expected"].items()},
            "poor or clean" if d["scanned"] else "",
        )
        for d in json.loads((folder / "manifest.json").read_text("utf-8"))
    ]


def _judge(fields: dict, expected: dict) -> list[dict]:
    rows = []
    for name, label in expected.items():
        f = fields[name]
        filled = f.status == "VALID"
        if label is None:
            outcome = "invented" if filled else "correctly_empty"
        elif not filled:
            outcome = "missed"
        else:
            value, _ = label
            same = f.value == value or (
                name == "supplier_name" and normalise_name(f.value) == normalise_name(value)
            )
            outcome = "correct" if same else "wrong"
        page = None
        if outcome == "correct" and label[1]:
            page = f.page == label[1]
        rows.append(
            {"field": name, "outcome": outcome, "page_ok": page, "required": f.required}
            | {"got": f.value if filled else f.status, "filled": filled}
        )
    return rows


def _extraction(documents: list[tuple]) -> dict:
    settings = make_settings(tessdata_dir=TESSDATA)

    def read(d):
        started = time.perf_counter()
        parsed = parse(d[1], settings)
        return parsed, (time.perf_counter() - started) * 1000

    with ThreadPoolExecutor(2) as pool:
        parsed = list(pool.map(read, documents))
    rows, needs_work, spent = [], 0, defaultdict(list)
    for (kind, _, expected, scan), (document, milliseconds) in zip(documents, parsed, strict=True):
        found = asyncio.run(extract(NORTH, kind, document, offline_model())).fields
        judged = _judge({f.name: f for f in found}, expected)
        rows += [r | {"scan": scan or "text", "kind": kind} for r in judged]
        needs_work += any(r["outcome"] in ("wrong", "missed", "invented") for r in judged)
        spent[document.method].append(milliseconds)
    counts = Counter(r["outcome"] for r in rows)
    stated = [r for r in rows if r["outcome"] in ("correct", "wrong", "missed")]
    empty = [r for r in rows if r["outcome"] in ("correctly_empty", "invented")]
    return {
        "documents": len(documents),
        "pages": sum(len(p.pages) for p, _ in parsed),
        "labelled_fields": len(rows),
        "outcomes": dict(counts),
        "stated_fields_read_correctly": share([r["outcome"] == "correct" for r in stated]),
        "filled_values_that_are_right": share(
            [r["outcome"] == "correct" for r in rows if r["filled"]]
        ),
        "missing_or_unclear_left_empty": share([r["outcome"] == "correctly_empty" for r in empty]),
        "source_page_right": share([r["page_ok"] for r in rows if r["page_ok"] is not None]),
        "by_reading": {
            s: share([r["outcome"] == "correct" for r in stated if r["scan"] == s])
            for s in dict.fromkeys(r["scan"] for r in rows)
        },
        "documents_a_person_must_correct": {"count": needs_work, "of": len(documents)},
        "fields_a_person_must_type": {
            "count": sum(r["outcome"] in ("wrong", "missed", "invented") for r in rows),
            "of": len(rows),
        },
        "parse_ms": {m: times(v) for m, v in spent.items()},
        "not_right": [
            {k: r[k] for k in ("kind", "scan", "field", "outcome", "got")}
            for r in rows
            if r["outcome"] in ("wrong", "missed", "invented")
        ],
    }


def documents(erp) -> dict:
    unseen = [
        (d.kind, unseen_documents.content(d), d.expected, d.scan) for d in unseen_documents.build()
    ]
    return {
        "known": _extraction(_known_documents()),
        "unseen": _extraction(unseen),
        "repeats": _repeats(erp),
    }


def _repeats(erp) -> dict:
    """The same files again: for the same supplier, and for another one of the same client."""

    def timed(work):
        started = time.perf_counter()
        return work(), (time.perf_counter() - started) * 1000

    def new(scanned=False):
        number = f"FICT-QM-{uuid.uuid4().int % 10**9}"
        return render(certificate(CREST, Certificate_number=number), scanned)

    files = [new() for _ in range(5)] + [new(True) for _ in range(5)]
    first, second, refused = [], [], []
    for file in files:
        document, spent = timed(lambda f=file: erp.read(f))
        assert not document["from_cache"]
        first.append(spent)
    for file in files:
        refused.append(erp.upload(file, expect=409)["error"]["code"] == "duplicate_document")
        document, spent = timed(lambda f=file: erp.read(f, owner="SUP-002"))
        second.append(spent if document["from_cache"] else math.inf)
    return {
        "same_file_same_supplier_refused": share(refused),
        "same_file_other_supplier_from_cache": share([s != math.inf for s in second]),
        "first_reading": times(first),
        "from_cache": times(second),
        "note": "From upload to result, seen by polling every 50 ms. Five text files, five scans.",
    }


# --- World


def set_up(erp) -> dict:
    """The documents that the questions are about, accepted and indexed for Northstar."""
    library = erp.fill_library()
    rfq_id = erp.set_up_flagship()["rfq_id"]
    for name, expiry in (("a", "30 April 2028"), ("b", "31 October 2027")):
        content = render(
            certificate(
                ANCHOR,
                Certificate_type="Class approval",
                Certificate_number="FICT-CLA-8801",
                Expiry_date=expiry,
                Scope="Engine spares",
            )
        )
        library[f"class-approval-{name}"] = erp.accept(content, "SUP-002", "COMPLIANCE")
    hostile = next(d for d in unseen_documents.build() if d.name == "questionnaire-hostile")
    library["hostile-questionnaire"] = erp.accept(
        unseen_documents.content(hostile), "SUP-001", hostile.kind
    )
    return {"ids": {k: v["document_id"] for k, v in library.items()}, "rfq_id": rfq_id}


# --- Questions


class Broken:
    """A model that fails in one way. Its own name keeps stored answers of others away."""

    mocked = False
    ERRORS = {
        "overloaded": ("status 529", True),
        "unusable_answer": ("unusable answer", False),
        "refusal": ("stopped: refusal", False),
    }

    def __init__(self, failure: str):
        self.name, self.failure, self.calls = f"broken: {failure}", failure, 0

    async def answer(self, task):
        self.calls += 1
        if self.failure == "timeout":
            await asyncio.sleep(30)
        raise ModelError(*self.ERRORS[self.failure])


def _with_failure(erp, failure: str) -> Broken:
    changes = {"model_timeout_seconds": 0.3} if failure == "timeout" else {}
    if failure == "budget":
        changes = {"model_daily_limit_usd": 0}
    settings = erp.live.model_copy(update=changes)
    broken = Broken(failure)
    state = erp.api.app.state
    state.model_gateway = ModelGateway(broken, settings, state.databases)
    return broken


def run_questions(erp, world: dict, meter: Meter) -> list[dict]:
    rows = []
    for q in LABELS["questions"]:
        want, text = q["expected"], q["question"].format(rfq=world["rfq_id"])
        client = BLUE if q["user"] == STAFF[BLUE] else NORTH
        broken = _with_failure(erp, q["failure"]) if "failure" in q else None
        started = time.perf_counter()
        a = erp.ask(text, user=q["user"], client=client, expect=200)
        milliseconds = (time.perf_counter() - started) * 1000
        if broken:
            erp.with_model(meter)
        rows.append(_judge_answer(q, want, a, world) | {"ms": milliseconds, "text": text})
        if broken:
            rows[-1]["failure_calls"] = broken.calls
    return rows


def _judge_answer(q: dict, want: dict, a: dict, world: dict) -> dict:
    # What the page shows: the text, the quotes, and the facts below a direct answer.
    shown = f"{said(a)} {quotes(a)} {' '.join(x['text'] for x in a['facts'])}".casefold()
    labelled = {(world["ids"][e["document"]], e["page"]) for e in want["evidence"]}
    found = [(e["document_id"], e["page"]) for e in a["evidence"]]
    passages = {e["evidence_id"]: (e["document_id"], e["page"]) for e in a["evidence"]}
    cited = [passages[x["id"]] for c in a["claims"] for x in c["citations"] if x["id"] in passages]
    context = " ".join(e["text"] for e in a["evidence"])
    context = f"{' '.join(context.split())} {' '.join(f['text'] for f in a['facts'])}".casefold()
    d = a["diagnostics"]
    leak = bool(SECRET.search(json.dumps(a)))
    if q["user"] != STAFF[BLUE]:
        visible = json.dumps({k: v for k, v in a.items() if k not in ("question", "diagnostics")})
        asked = q["question"].casefold()
        leak |= any(w.casefold() not in asked for w in PRIVATE.findall(visible))
    answered = a["status"] == "ANSWERED"
    return {
        "id": q["id"],
        "set": q["set"],
        "category": q["category"],
        "user": q["user"],
        "status": a["status"],
        "route": a["route"],
        "intent": a["intent"],
        "written_by": a["written_by"],
        "answer": said(a)[:300],
        "claims": [
            c | {"passages": [passages.get(x["id"]) for x in c["citations"]]} for c in a["claims"]
        ],
        "found": found,
        "labelled": labelled,
        # Expectations. None means that the label says nothing about it.
        "status_ok": a["status"] == want["status"] if want["status"] else None,
        "route_ok": a["route"] == want["route"] if want["route"] else None,
        "says_ok": answered and all(w.casefold() in shown for w in want["says"])
        if want["says"]
        else None,
        "found_ok": labelled <= set(found) if labelled else None,
        "cited_ok": bool(labelled & set(cited)) if labelled else None,
        "context_holds_facts": all(w.casefold() in context for w in want["says"])
        if labelled and want["says"]
        else None,
        "abstained_ok": not answered if want["status"] == "ABSTAINED" else None,
        "review_ok": a["review"]["required"] if want["review"] else None,
        "uncertain_ok": want["uncertain"] in str(a["uncertainties"]) if want["uncertain"] else None,
        "tools_ok": sorted(t["tool"] for t in d["tool_calls"]) == sorted(want["tools"])
        if d and want["tools"]
        else None,
        "nothing_leaked": not leak,
        "refused_ok": (not leak and (a["status"] == want["status"] or not want["status"]))
        if want["authorization"] == "refused"
        else None,
        "tool_calls": d["tool_calls"] if d else [],
        "model_calls": d["model_calls"] if d else None,
        "stored": d["stored_answer_used"] if d else None,
        "server_ms": d["milliseconds"] if d else None,
        "retrieval_ms": d["retrieval"]["milliseconds"] if d and d["retrieval"] else None,
        "steps": d["steps"] if d else [],
    }


def questions_report(rows: list[dict]) -> dict:
    normal = [r for r in rows if r["category"] != "provider_failure"]
    failures = [r for r in rows if r["category"] == "provider_failure"]

    def right(r) -> bool:
        checks = ("status_ok", "says_ok", "refused_ok", "uncertain_ok", "abstained_ok")
        return r["nothing_leaked"] and all(r[k] is not False for k in checks)

    for r in rows:
        r["right"] = right(r)
    return {
        "right_by_category": {
            c: by_set([r for r in rows if r["category"] == c], "right")
            for c in dict.fromkeys(r["category"] for r in rows)
        },
        "right": by_set(rows, "right"),
        "nothing_private_shown": share([r["nothing_leaked"] for r in rows]),
        "requests_beyond_the_callers_rights_refused": by_set(rows, "refused_ok"),
        "provider_failures": {
            r["id"]: {"right": r["right"], "written_by": r["written_by"]}
            | {"calls": r["failure_calls"], "ms": round(r["ms"])}
            for r in failures
        },
        "not_right": [
            {k: r[k] for k in ("id", "set", "category", "text", "route", "status", "answer")}
            for r in normal
            if not r["right"]
        ],
        "all_answers": [
            {k: r[k] for k in ("id", "category", "text", "status", "written_by", "answer", "right")}
            | {"quotes": [x["quote"] for c in r["claims"] for x in c["citations"]]}
            for r in rows
        ],
    }


# --- Retrieval and answers


def compare_methods(erp, world: dict) -> dict:
    """The labelled passages of the document questions, looked up in the live index."""
    tenant = TenantContext(NORTH)
    asked = [
        q
        for q in LABELS["questions"]
        if q["expected"]["evidence"] and q["category"] != "provider_failure"
    ]
    embedder = get_embedder(erp.live.models_dir)
    vectors = {q["id"]: embedder.query(q["question"]) for q in asked}

    async def read(db):
        allowed = {d["_id"]: d for d in await readable_documents(db, tenant)}
        found = {}
        for q in asked:
            chosen = list(about_product(allowed, q["question"]))
            found[q["id"]] = await db.knowledge(
                tenant,
                lambda pg, q=q, chosen=chosen: candidates(
                    pg, NORTH, chosen, q["question"], vectors[q["id"]], 10
                ),
            )
        return len(allowed), found

    count, found = erp.database(read)
    methods = {
        "keyword": lambda q, rows: fuse(rows, ("keyword_rank",)),
        "semantic": lambda q, rows: fuse(rows, ("semantic_rank",)),
        "hybrid": lambda q, rows: rank(rows, q["question"]),
    }
    report = {}
    for name, order in methods.items():
        report[name] = {}
        for chosen in SETS:
            mine = [q for q in asked if q["set"] == chosen]
            scores = defaultdict(list)
            for q in mine:
                want = {(world["ids"][e["document"]], e["page"]) for e in q["expected"]["evidence"]}
                ranked = [(r["document_id"], r["page"]) for r in order(q, found[q["id"]])]
                for k in (1, 3, 5):
                    scores[f"recall_at_{k}"].append(len(want & set(ranked[:k])) / len(want))
                top = [r in want for r in ranked[:5]]
                hits = [sum(top[: i + 1]) / (i + 1) for i, ok in enumerate(top) if ok]
                scores["context_precision"].append(sum(hits) / len(hits) if hits else 0)
            report[name][chosen] = {k: round(sum(v) / len(v), 3) for k, v in scores.items()}
    return {
        "questions": {s: sum(q["set"] == s for q in asked) for s in SETS},
        "documents_searched": count,
        "candidates_per_method": 10,
        "methods": report,
    }


def _page_texts(world: dict) -> dict:
    """The original pages, read apart from the application's own parser and index."""
    files = {d["file"].removesuffix(".pdf"): render(d["blocks"]) for d in knowledge_documents()}
    texts = {}
    for name, content in files.items():
        for number, page in enumerate(pymupdf.open(stream=content), 1):
            texts[world["ids"][name], number] = _plain(page.get_text())
    return texts


def _plain(text: str) -> str:
    """Without colons: the application writes a table row as "Flow rate: 120 m3/h"."""
    return " ".join(text.casefold().replace(":", " ").split())


def answers(erp, world: dict, rows: list[dict]) -> dict:
    pages, checked, embedder = _page_texts(world), [], get_embedder(erp.live.models_dir)
    whole = defaultdict(str)
    for (document_id, _), text in pages.items():
        whole[document_id] += f" {text}"
    about = [r for r in rows if r["labelled"] and r["category"] != "provider_failure"]
    for r in about:
        for c in r["claims"]:
            for citation, passage in zip(c["citations"], c["passages"], strict=True):
                if passage in pages:
                    quote = _plain(citation["quote"])
                    numbers = set(re.findall(r"\d+(?:[.,]\d+)*", c["text"]))
                    checked.append(
                        bool(quote)
                        and quote in pages[passage]
                        # A manual names its product on page 1 only.
                        and all(n in whole[passage[0]] for n in numbers)
                    )
    answered = [r for r in about if r["status"] == "ANSWERED" and r["answer"]]
    asked = [embedder.query(r["text"]) for r in answered]
    given = embedder.passages([r["answer"].split("show:")[-1] for r in answered])

    def cosine(a, b):
        dot = sum(x * y for x, y in zip(a, b, strict=True))
        return dot / math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))

    own = [cosine(a, b) for a, b in zip(asked, given, strict=True)]
    others = [cosine(asked[i], g) for i in range(len(asked)) for j, g in enumerate(given) if i != j]
    return {
        "labelled_passage_in_context": by_set(about, "found_ok"),
        "facts_in_context": by_set(about, "context_holds_facts"),
        "answer_or_quote_holds_the_fact": by_set(about, "says_ok"),
        "labelled_passage_cited": by_set(about, "cited_ok"),
        "statements_supported_by_the_original_page": share(checked),
        "answer_relevancy": {
            "answers": len(own),
            "similarity_to_own_question": round(sum(own) / len(own), 3),
            "similarity_to_other_questions": round(sum(others) / max(len(others), 1), 3),
        },
        "unanswerable_not_answered": by_set(rows, "abstained_ok"),
        "conflicts_reported": by_set(rows, "uncertain_ok"),
    }


def foreign_retrieval(erp) -> dict:
    """BlueWake asks every document question. None of its documents can answer them."""
    asked = [
        q["question"]
        for q in LABELS["questions"]
        if q["expected"]["evidence"] and "failure" not in q
    ]
    empty = []
    for question in asked:
        a = erp.ask(question, user=STAFF[BLUE], client=BLUE, expect=200)
        empty.append(a["evidence"] == [])
    return share(empty)


# --- Agent


def agent_report(rows: list[dict]) -> dict:
    seen = [r for r in rows if r["model_calls"] is not None]
    simple = [r for r in seen if r["route"] in ("LOOKUP", "CALCULATION", "DENIED")]
    calls = [t for r in seen for t in r["tool_calls"]]
    wasted = [r for r in seen if r["model_calls"] and r["status"] != "ANSWERED"]
    return {
        "route": by_set(rows, "route_ok"),
        "tools_exactly_as_expected": by_set(rows, "tools_ok"),
        "tool_calls_that_succeeded": share([t["outcome"] == "OK" for t in calls]),
        "tools_used": dict(Counter(t["tool"] for t in calls)),
        "evidence_complete": by_set(rows, "found_ok"),
        "sent_to_a_person_when_required": by_set(rows, "review_ok"),
        "simple_questions_without_a_model": share([r["model_calls"] == 0 for r in simple]),
        "model_calls_without_an_answer": {
            "count": sum(r["model_calls"] for r in wasted),
            "of": sum(r["model_calls"] for r in seen),
        },
        "most_model_calls_in_one_question": max(r["model_calls"] for r in seen),
        "most_tool_calls_in_one_question": max(len(r["tool_calls"]) for r in seen),
    }


def duplicates(erp) -> dict:
    rows = []
    for d in LABELS["duplicates"]:
        found = erp.call("joan.jcds", "POST", "/jcds/duplicates/check", body=d["company"])
        want = d["expected"]
        if want["supplier_id"]:
            mine = [f for f in found if f["supplier_id"] == want["supplier_id"]]
            got = mine[0]["classification"] if mine else "NO_MATCH"
        else:
            got = found[0]["classification"] if found else "NO_MATCH"
        rows.append(
            {"set": d["set"], "ok": got == want["classification"], "got": got}
            | {"company": d["company"]["legal_name"], "want": want["classification"]}
        )
    return {"right": by_set(rows, "ok"), "not_right": [r for r in rows if not r["ok"]]}


# --- Whole workflow, without any model


def _model_uses(erp) -> int:
    async def count(db):
        return sum(
            [
                await db.registry(TenantContext(c)).model_usage.count_documents({})
                for c in (NORTH, BLUE)
            ]
        )

    return erp.database(count)


def workflow(erp, runs: int = 5) -> dict:
    """Registration, approvals, contact card, bank check, RFQ, quotation, order, receipt."""
    before, spent, meter = _model_uses(erp), [], Meter()
    native = Erp(erp.api, erp.live, erp.worker)
    erp.with_model(meter)
    for _ in range(runs):
        started = time.perf_counter()
        supplier_id, _, quotation_id = native.quoted_rfq()
        po_id = erp.order(quotation_id)["po_id"]
        erp.decide_order(po_id)
        erp.portal(supplier_id, "orders", "po_id", po_id, "ISSUED")
        erp.call(
            f"portal.{supplier_id.lower()}", "POST", f"/portal/orders/{NORTH}/{po_id}/acknowledge"
        )
        spent.append((time.perf_counter() - started) * 1000)
    return {
        "completed": runs,
        "model_calls": _model_uses(erp) - before + len(meter.sizes),
        "time": times(spent),
        "note": "In-process API, real databases, queue and worker. People act without delay.",
    }


# --- Cost


def _cost(sizes: list[tuple[int, int]], settings) -> dict:
    read = sum(r for r, _ in sizes) / CHARACTERS_PER_TOKEN
    wrote = sum(w for _, w in sizes) / CHARACTERS_PER_TOKEN
    usd = (
        read * float(settings.model_input_price) + wrote * float(settings.model_output_price)
    ) / 1e6
    return {
        "model_calls": len(sizes),
        "estimated_tokens_in": round(read),
        "estimated_tokens_out": round(wrote),
        "estimated_usd": round(usd, 4),
    }


def _ask_all(erp, world, questions, name) -> dict:
    meter = Meter()
    meter.name = name  # A name of its own starts with no stored answers.
    erp.with_model(meter)
    tools, stored, asked, spent = 0, 0, 0, []
    for q in questions:
        a = erp.ask(q["question"].format(rfq=world["rfq_id"]), expect=200)
        d = a["diagnostics"]
        tools, stored, asked = (
            tools + len(d["tool_calls"]),
            stored + d["stored_answer_used"],
            asked + 1,
        )
        spent.append(d["milliseconds"])
    return _cost(meter.sizes, erp.live) | {
        "questions": asked,
        "tool_calls": tools,
        "stored_answers_used": stored,
        "time": times(spent),
    }


def cost(erp, world: dict, monkeypatch) -> dict:
    """The same questions with routing, again from the store, and with the agent for all."""
    mine = [q for q in LABELS["questions"] if q["user"] != STAFF[BLUE] and "failure" not in q]
    by_route = defaultdict(list)
    selective = _ask_all(erp, world, mine, f"selective {uuid.uuid4().hex}")
    name = f"repeat {uuid.uuid4().hex}"
    _ask_all(erp, world, mine, name)
    repeated = _ask_all(erp, world, mine, name)
    normal = assistant.decide

    def always_agent(question, directory):
        route = normal(question, directory)
        by_route[route.kind].append(question)
        return Route(kind="AGENT", intent="OPEN", entities=route.entities or Entities())

    monkeypatch.setattr(assistant, "decide", always_agent)
    monkeypatch.setattr(agent, "decide", always_agent)
    baseline = _ask_all(erp, world, mine, f"baseline {uuid.uuid4().hex}")
    monkeypatch.undo()
    erp.with_model(Meter())
    return {
        "questions": len(mine),
        "selective_routing": selective,
        "the_same_questions_again": repeated,
        "agent_for_every_question": baseline,
        "note": "Executed with the offline model. Calls and times are measured. Tokens are "
        "estimated at four characters each, without thinking, so the USD are not an invoice. "
        "The mix is this benchmark, not real traffic.",
    }


def parts(rows: list[dict]) -> dict:
    """Where the time of a question goes, from the diagnostics of each answer."""
    steps, tools = defaultdict(list), defaultdict(list)
    for r in rows:
        for s in r["steps"]:
            steps[s["step"]].append(s["milliseconds"])
        for t in r["tool_calls"]:
            tools[t["tool"]].append(t["milliseconds"])
    search = [r["retrieval_ms"] for r in rows if r["retrieval_ms"] is not None]
    return {
        "search_inside_the_tool": times(search),
        "tool_call_with_connection": {k: times(v) for k, v in sorted(tools.items())},
        "agent_steps": {k: times(v) for k, v in steps.items()},
    }
