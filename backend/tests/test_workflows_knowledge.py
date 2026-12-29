"""P3 acceptance tests: the search index, access to evidence, and the MCP server.

Real PostgreSQL, the real local embedding model, and the official MCP client over HTTP.
"""

import asyncio
import json
import uuid

import httpx2
import jwt
import psycopg
import pytest
from assistant_steps import OCEAN_STAR, Assistant
from conftest import wait_for
from test_workflows import BLUE, NORTH, STAFF
from test_workflows_documents import CREST

from app import indexing, knowledge_samples, retrieval
from app.config import REPO_ROOT
from app.demo_data import USERS
from app.samples import certificate, render
from app.security import AUDIENCE, MCP_AUDIENCE, Principal, issue_mcp_token, issue_token
from app.tenancy import TenantContext
from app.tools import TOOLS

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def erp(api, live, worker, mcp_server):
    return Assistant(api, live, worker)


@pytest.fixture(scope="module")
def library(erp):
    return erp.fill_library()


@pytest.fixture(scope="module")
def flagship(erp, library):
    return erp.set_up_flagship()


# --- Indexing


def test_index_holds_only_accepted_documents_and_never_bank_details(erp, library):
    form = (REPO_ROOT / "data/supplier-documents/01-registration-form.pdf").read_bytes()
    waiting = erp.read(form + f"\n% {uuid.uuid4()}".encode(), kind="REGISTRATION")
    assert waiting["status"] == "NEEDS_REVIEW"
    done = erp.accept(form + f"\n% {uuid.uuid4()}".encode(), "SUP-001", "REGISTRATION")
    indexed = erp.indexed()
    assert waiting["document_id"] not in indexed and done["document_id"] in indexed

    async def read(db):
        query = (
            "SELECT client_id, supplier_id, source_version, page, section, context, content "
            "FROM chunk WHERE document_id = %s"
        )
        rows = await db.knowledge(
            TenantContext(NORTH), lambda pg: pg.execute(query, (done["document_id"],)).fetchall()
        )
        return rows

    rows = erp.database(read)
    assert CREST in json.dumps(rows)
    for secret in ("FICT-BANK", "5678", "IBAN", "Harbour Bank", "Asha", "@", "+65"):
        assert secret not in json.dumps(rows, default=str)
    first = rows[0]
    assert (first["client_id"], first["supplier_id"], first["source_version"]) == (
        NORTH,
        "SUP-001",
        1,
    )
    assert first["page"] == 1 and first["section"]


def test_indexing_again_changes_nothing_and_reuses_vectors(erp, library):
    tenant = TenantContext(NORTH)

    async def twice(db):
        first = await indexing.refresh_index(db, tenant)
        # The same documents again, as if two workers had received the event.
        both = await asyncio.gather(
            indexing.refresh_index(db, tenant), indexing.refresh_index(db, tenant)
        )
        return first, both

    before = erp.indexed()
    _, both = erp.database(twice)
    assert [c.model_dump() for c in both] == [indexing.IndexChange().model_dump()] * 2
    assert erp.indexed() == before
    # A copy under another number has the same text, so nothing is embedded again.
    blocks = next(d for d in knowledge_samples.build() if d["file"].startswith("lubricant"))
    copy = render(blocks["blocks"]) + b"\n% copy"
    document = erp.read(copy, owner="SUP-004", kind="COMPLIANCE")
    erp.worker.stop()
    try:
        erp.review(document, reason="Same text")
        change = erp.database(lambda db: indexing.refresh_index(db, tenant))
    finally:
        erp.worker.start()
    assert (change.added, change.embedded) == (1, 0) and change.chunks > 0


def test_a_new_version_replaces_the_old_text(erp):
    marker = uuid.uuid4().hex[:8].upper()
    first = erp.accept(
        render(certificate(CREST, Certificate_number=f"FICT-A{marker}")),
        "SUP-001",
        "QUALITY_CERTIFICATE",
    )
    second = erp.accept(
        render(certificate(CREST, Certificate_number=f"FICT-B{marker}")),
        "SUP-001",
        "QUALITY_CERTIFICATE",
        replaces=first["document_id"],
    )
    wait_for(lambda: first["document_id"] not in erp.indexed())
    found = erp.tool("search_evidence", query=f"FICT-B{marker}").structured_content["evidence"]
    assert found[0]["document_id"] == second["document_id"]
    assert found[0]["source_version"] == 2
    old = erp.tool("search_evidence", query=f"FICT-A{marker}").structured_content["evidence"]
    assert first["document_id"] not in [e["document_id"] for e in old]


# --- Search and access


def search(erp, query, client=NORTH, **options):
    return erp.database(lambda db: retrieval.search(db, TenantContext(client), query, **options))


def test_semantic_keyword_and_hybrid_search(erp, library):
    tenant, embedder = TenantContext(NORTH), indexing.get_embedder(erp.live.models_dir)

    def ranks(words):
        async def read(db):
            ids = list(await indexed_ids(db))
            vector = embedder.query(words)
            return await db.knowledge(
                tenant, lambda pg: retrieval.candidates(pg, NORTH, ids, words, vector, 10)
            )

        async def indexed_ids(db):
            return [d["_id"] for d in await indexing.readable_documents(db, tenant)]

        return erp.database(read)

    manual = library["cwp-120-manual"]["document_id"]
    rows = ranks("Which part should I inspect if hardly any liquid comes out?")  # Other words.
    best = min((r for r in rows if r["semantic_rank"]), key=lambda r: r["semantic_rank"])
    assert "Low flow" in best["content"]
    rows = ranks("FICT-CWP-KIT-2")
    best = min((r for r in rows if r["keyword_rank"]), key=lambda r: r["keyword_rank"])
    assert (best["document_id"], best["page"]) == (manual, 3)
    result = search(erp, "Tightening torque for the CWP-120 foundation bolts")
    assert any("210 Nm" in e.text and e.document_id == manual for e in result.evidence[:3])
    assert result.retrieval.semantic_candidates and result.retrieval.keyword_candidates
    assert len(result.evidence) <= erp.live.evidence_limit


def test_scope_and_kind_filters_apply_to_the_candidates(erp, library):
    result = search(erp, "How often is the seal changed?", supplier_ids=["SUP-002"])
    assert {e.supplier_id for e in result.evidence} == {"SUP-002"}
    result = search(erp, "marine type approval", kinds=["COMPLIANCE"])
    assert {e.kind for e in result.evidence} == {"COMPLIANCE"}
    assert search(erp, "seal", supplier_ids=["SUP-003"]).retrieval.documents_in_scope == 0


def test_evidence_never_crosses_clients(erp, library):
    """BlueWake also trades with SUP-001, but Northstar's documents are not BlueWake's."""
    document_id = library["cwp-120-manual"]["document_id"]
    found = erp.tool("search_evidence", "ben.bluewake", BLUE, query="CWP-120 seal change")
    assert found.structured_content["evidence"] == []
    found = erp.tool("fetch_evidence", "ben.bluewake", BLUE, document_id=document_id)
    assert found.is_error and "not available" in found.content[0].text
    answer = erp.ask("How often is the seal changed on the CWP-120?", "ben.bluewake", BLUE)
    assert (answer["status"], answer["evidence"]) == ("ABSTAINED", [])
    assert "8,000" not in json.dumps(answer)


def test_database_accounts_cannot_open_the_other_index(erp):
    live = erp.live
    with pytest.raises(psycopg.OperationalError):
        psycopg.connect(
            host=live.postgres_host,
            port=live.postgres_port,
            dbname=live.database_prefix + TenantContext(NORTH).knowledge_database,
            user=live.database_prefix + TenantContext(BLUE).knowledge_user,
            password=live.knowledge_password(BLUE),
        )


def test_a_withdrawn_document_is_gone_at_once_with_its_stored_answers(erp):
    marker = f"FICT-W{uuid.uuid4().hex[:8].upper()}"
    document = erp.accept(
        render(certificate(CREST, Certificate_number=marker)), "SUP-001", "QUALITY_CERTIFICATE"
    )
    question = f"What does the document say about certificate {marker}?"
    answer = erp.ask(question)
    assert answer["evidence"][0]["document_id"] == document["document_id"]
    assert erp.ask(question)["diagnostics"]["stored_answer_used"] is True

    erp.withdraw(document, user=STAFF[NORTH], expect=403)
    # The worker is stopped: the text is still in the index, but nobody can find it.
    erp.worker.stop()
    try:
        assert erp.withdraw(document)["status"] == "WITHDRAWN"
        assert document["document_id"] in erp.indexed()
        found = erp.tool("search_evidence", query=marker).structured_content["evidence"]
        assert document["document_id"] not in [e["document_id"] for e in found]
        page = erp.tool("fetch_evidence", document_id=document["document_id"])
        assert page.is_error
        assert marker not in json.dumps(erp.ask(question)["evidence"])
    finally:
        erp.worker.start()
    wait_for(lambda: document["document_id"] not in erp.indexed())

    async def stored(db):
        query = "SELECT count(*) AS n FROM answer_cache WHERE document_ids && %s"
        ids = [document["document_id"]]
        return await db.knowledge(
            TenantContext(NORTH), lambda pg: pg.execute(query, (ids,)).fetchone()["n"]
        )

    assert erp.database(stored) == 0


def test_a_supplier_the_client_no_longer_has_leaves_the_index(erp):
    supplier_id = erp.register()
    name = erp.supplier(supplier_id)["legal_name"]
    document = erp.accept(render(certificate(name)), supplier_id, "QUALITY_CERTIFICATE")

    async def remove(db):
        await db.registry(TenantContext(NORTH)).suppliers.delete_one({"_id": supplier_id})

    erp.database(remove)
    assert search(erp, name, supplier_ids=[supplier_id]).evidence == []
    wait_for(lambda: document["document_id"] not in erp.indexed())  # The regular sweep.


# --- MCP protocol


def test_mcp_discovery_shows_eight_read_only_tools(erp):
    found = erp.mcp(lambda c: c.list_tools()).tools
    assert {t.name for t in found} == set(TOOLS) and len(found) == 8
    assert all(t.annotations.read_only_hint and t.output_schema for t in found)
    schemas = json.dumps([t.input_schema for t in found])
    for word in ("client_id", "tenant", "sql", "bank", "account", "approve", "payment"):
        assert word not in schemas
    for t in found:  # The protocol and the service agree on the arguments.
        assert set(t.input_schema["properties"]) == set(TOOLS[t.name].arguments.model_fields)


def test_mcp_tools_return_typed_results(erp, flagship):
    rfq = {"rfq_id": flagship["rfq_id"]}
    calls = {
        "supplier_lookup": {"supplier": "harbour crest"},
        "eligible_supplier_list": {"vessel_id": OCEAN_STAR},
        "supplier_score": rfq,
        "quote_lookup": rfq,
        "procurement_history": {"item": "pump"},
        "search_evidence": {"query": "marine type approval"},
        "vessel_supplier_assignment_lookup": {"vessel_id": OCEAN_STAR},
    }

    async def work(session):
        found = {n: await session.call_tool(n, a) for n, a in calls.items()}
        passage = found["search_evidence"].structured_content["evidence"][0]
        where = {"document_id": passage["document_id"], "page": passage["page"]}
        return found | {"fetch_evidence": await session.call_tool("fetch_evidence", where)}

    results = erp.mcp(work)
    assert set(results) == set(TOOLS)
    for name, result in results.items():
        assert not result.is_error, (name, result.content)
        TOOLS[name].result.model_validate(result.structured_content)
        text = json.dumps(result.structured_content)
        for secret in ("FICT-BANK", "FICT-TAX", "@", "account_reference", "tax_"):
            assert secret not in text, name
    names = [s["supplier_id"] for s in results["supplier_lookup"].structured_content["suppliers"]]
    assert names == ["SUP-001"]


@pytest.mark.parametrize(
    ("name", "arguments", "message"),
    [
        ("supplier_score", {"rfq_id": "RFQ-1; DROP TABLE rfq"}, "pattern"),
        ("supplier_score", {}, "required"),
        ("supplier_lookup", {"supplier": "SUP-001", "client_id": BLUE}, "Unknown argument"),
        ("search_evidence", {"query": "x" * 501}, "500"),
        ("search_evidence", {"query": "seal", "limit": 1000}, "less than"),
        ("supplier_lookup", {"supplier": "SUP-003"}, "not found"),  # BlueWake's supplier
        ("vessel_supplier_assignment_lookup", {"vessel_id": "VSL-B1"}, "not found"),
        ("run_sql", {"query": "SELECT 1"}, "Unknown tool"),
        ("create_purchase_order", {"quotation_id": "Q-1"}, "Unknown tool"),
    ],
)
def test_mcp_refuses_invalid_and_foreign_requests(erp, name, arguments, message):
    result = erp.tool(name, **arguments)
    assert result.is_error and message in result.content[0].text


def test_mcp_needs_a_token_made_for_it(erp):
    live, nina = erp.live, erp.principal("nina.northstar", NORTH)
    good = issue_mcp_token(live, nina, TenantContext(NORTH))
    claims = jwt.decode(good, options={"verify_signature": False})
    secret = live.jwt_secret.get_secret_value()

    def forged(key=secret, **changes):
        return jwt.encode(claims | changes, key, "HS256")

    bad = {
        "an API token": issue_token(live, "nina.northstar", USERS["nina.northstar"]),
        "another key": forged(key="x" * 40),
        "expired": forged(exp=1),
        "two clients": forged(clients=[NORTH, BLUE]),
        "unknown client": forged(clients=["nobody"]),
    }
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    headers = {"Accept": "application/json, text/event-stream"}
    assert httpx2.post(live.mcp_url, json=body, headers=headers).status_code == 401
    for reason, token in bad.items():
        sent = headers | {"Authorization": f"Bearer {token}"}
        assert httpx2.post(live.mcp_url, json=body, headers=sent).status_code == 401, reason
    assert claims["aud"] == MCP_AUDIENCE != AUDIENCE
    response = erp.api.get("/api/v1/me", headers={"Authorization": f"Bearer {good}"})
    assert response.status_code == 401  # And an MCP token does not open the API.
    # JCDS and supplier users have no tools, even with a valid token.
    joan = Principal("joan.jcds", frozenset({"jcds_verifier"}), frozenset({NORTH}))
    token = issue_mcp_token(live, joan, TenantContext(NORTH))
    result = erp.mcp(lambda c: c.call_tool("supplier_lookup", {"supplier": "SUP-001"}), token=token)
    assert result.is_error and "role" in result.content[0].text


def test_mcp_refuses_another_host_name(erp):
    good = issue_mcp_token(erp.live, erp.principal("nina.northstar", NORTH), TenantContext(NORTH))
    headers = {"Authorization": f"Bearer {good}", "Host": "attacker.example"}
    assert httpx2.post(erp.live.mcp_url, json={}, headers=headers).status_code == 421


def test_mcp_token_endpoint_is_for_client_users(erp):
    token = erp.call(STAFF[NORTH], "POST", "/mcp-token", NORTH)
    assert token["url"] == erp.live.mcp_url
    result = erp.mcp(
        lambda c: c.call_tool("supplier_lookup", {"supplier": "SUP-001"}),
        token=token["access_token"],
    )
    assert not result.is_error
    erp.call(STAFF[NORTH], "POST", "/mcp-token", BLUE, expect=403)
    erp.call("joan.jcds", "POST", "/mcp-token", NORTH, expect=403)
    erp.call("sam.supplier", "POST", "/mcp-token", NORTH, expect=403)


def test_tool_calls_are_limited_per_user(erp):
    from app.errors import AppError
    from app.tools import Tools

    async def many(db):
        db.settings = erp.live.model_copy(update={"tool_calls_per_minute": 3})
        user = Principal(f"u-{uuid.uuid4()}", frozenset({"buyer"}), frozenset({NORTH}))
        tools = Tools(db, user, TenantContext(NORTH))
        for _ in range(3):
            await tools.call("eligible_supplier_list", {})
        with pytest.raises(AppError, match="Too many"):
            await tools.call("eligible_supplier_list", {})

    erp.database(many)


def test_history_totals_match_the_purchase_records(erp):
    found = erp.tool("procurement_history", supplier_id="SUP-001", limit=50).structured_content
    data = json.loads((REPO_ROOT / "data" / "dataset.json").read_text("utf-8"))
    own = [
        t
        for t in data["purchase_transactions"]
        if (t["client_id"], t["supplier_id"]) == (NORTH, "SUP-001")
    ]
    records = {d["transaction_id"]: d for d in data["delivery_records"]}
    late = [records[t["transaction_id"]] for t in own]
    assert found["orders"] == len(own)
    assert found["on_time"] == sum(d["delivered_on"] <= d["promised_on"] for d in late)
    spend = sum(round(float(t["unit_price"]) * 100) * t["quantity"] for t in own)
    assert float(found["spend"][0]["total"]) == pytest.approx(spend / 100)
