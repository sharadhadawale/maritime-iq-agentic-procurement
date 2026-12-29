"""P2 acceptance tests: documents, duplicates and scoring, over HTTP and a real worker."""

import json
import uuid
from decimal import Decimal

import mssql_python
import pytest
from conftest import TESSDATA, offline_model, wait_for
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from test_workflows import APPROVER, BLUE, FINANCE, NORTH, STAFF, Erp

from app.config import REPO_ROOT
from app.demo_data import USERS
from app.model_gateway import FieldAnswer, ModelError
from app.samples import certificate, quotation, render
from app.security import issue_token
from app.tenancy import TenantContext

pytestmark = pytest.mark.integration
FOLDER = REPO_ROOT / "data" / "supplier-documents"
CREST, ANCHOR = "Harbour Crest Marine Supplies Ltd", "Blue Anchor Engine Parts GmbH"
PUMP = "Cooling water pump"


def sample(number: int) -> bytes:
    return next(FOLDER.glob(f"{number:02d}-*.pdf")).read_bytes()


def fresh(supplier=CREST, **changes) -> bytes:
    """A certificate that no other test has uploaded."""
    number = f"FICT-QM-{uuid.uuid4().int % 10**9}"
    return render(certificate(supplier, **({"Certificate_number": number} | changes)))


class Documents(Erp):
    def headers(self, user, client):
        return {
            "Authorization": f"Bearer {issue_token(self.live, user, USERS[user])}",
            "X-Client-ID": client,
        }

    def upload(self, content, owner="SUP-001", kind="QUALITY_CERTIFICATE", client=NORTH, **options):
        expect = options.pop("expect", 202)
        user = options.pop("user", STAFF[client])
        params = {"owner_id": owner, "kind": kind, "filename": "file.pdf"} | options
        response = self.api.post(
            "/api/v1/documents", content=content, params=params, headers=self.headers(user, client)
        )
        assert response.status_code == expect, response.text
        return response.json()

    def document(self, document_id, user=None, client=NORTH, expect=None):
        path = f"/documents/{document_id}"
        return self.call(user or STAFF[client], "GET", path, client, expect=expect)

    def finished(self, document_id, client=NORTH):
        def find():
            found = self.document(document_id, client=client)
            return found if found["status"] not in ("RECEIVED", "PROCESSING") else None

        return wait_for(find, 40)

    def read(self, content, **options):
        client = options.get("client", NORTH)
        return self.finished(self.upload(content, **options)["document_id"], client)

    def review(self, document, decision="ACCEPT", expect=None, client=NORTH, **options):
        commercial = document["kind"] in ("QUOTATION", "PURCHASE_SUPPORT")
        user = options.pop("user", APPROVER[client] if commercial else "joan.jcds")
        body = {"expected_version": document["record_version"], "decision": decision} | options
        path = f"/documents/{document['document_id']}/review"
        return self.call(user, "POST", path, client, body, expect)

    def pairs(self, supplier_id):
        found = self.call("joan.jcds", "GET", "/jcds/duplicates")
        return [p for p in found if supplier_id in p["pair_id"].split(":")]


@pytest.fixture(scope="module")
def erp(api, live, worker):
    return Documents(api, live, worker)


def values(document):
    return {f["name"]: f["value"] for f in document["fields"]}


def codes(document):
    return {(i["code"], i["field"]) for i in document["issues"]}


# --- Upload, reading and review


def test_a_document_is_read_reviewed_and_accepted(erp):
    before = erp.supplier("SUP-001")
    document = erp.read(fresh())
    assert (document["status"], document["read_by"], document["issues"]) == (
        "NEEDS_REVIEW",
        "TEXT",
        [],
    )
    name = next(f for f in document["fields"] if f["name"] == "supplier_name")
    assert (
        name
        | {
            "document_id": document["document_id"],
            "value": CREST,
            "page": 1,
            "quote": f"Certificate holder: {CREST}",
            "status": "VALID",
            "method": "RULE",
        }
        == name
    )
    pages = erp.call(STAFF[NORTH], "GET", f"/documents/{document['document_id']}/pages", NORTH)
    assert name["quote"] in pages[0]["text"]

    for user in (STAFF[NORTH], "arun.jcds", APPROVER[NORTH]):  # Not the reviewer's role.
        erp.review(document, user=user, expect=403)
    accepted = erp.review(document)
    assert (accepted["status"], accepted["review"]["by"]) == ("ACCEPTED", "joan.jcds")
    erp.review(accepted, expect=409)  # A decision is final.
    assert erp.supplier("SUP-001") == before


@pytest.mark.skipif(not (TESSDATA / "eng.traineddata").is_file(), reason="no OCR data")
def test_the_trace_of_a_document_shows_every_step_and_no_content(erp):
    exporter = InMemorySpanExporter()
    erp.worker.tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
    number = f"FICT-QM-{uuid.uuid4().int % 10**9}"
    erp.read(fresh(Certificate_number=number))

    def finished():
        spans = exporter.get_finished_spans()
        root = [s for s in spans if s.name == "process document.received"]
        return root and [s for s in spans if s.context.trace_id == root[0].context.trace_id]

    spans = wait_for(finished)
    assert {"parse document", "extract fields", "mongodb find"} <= {s.name for s in spans}
    root = next(s for s in spans if s.parent is None)
    assert root.attributes["app.client_id"] == NORTH and root.attributes["app.correlation_id"]
    written = " ".join(s.to_json() for s in spans)
    assert number not in written and "Harbour Crest" not in written


def test_a_scan_is_read_with_ocr(erp):
    document = erp.read(sample(3), owner="SUP-002")
    assert (document["status"], document["read_by"]) == ("NEEDS_REVIEW", "OCR")
    assert values(document)["certificate_number"] == "FICT-QM-2002"


@pytest.mark.parametrize(
    ("content", "options", "status", "code"),
    [
        (b"", {}, 422, "empty_file"),
        (b"just text", {}, 415, "file_type_not_allowed"),
        (b"MZ program", {"filename": "invoice.exe"}, 415, "file_type_not_allowed"),
        (b"%PDF-1.7", {"filename": "photo.png"}, 415, "file_type_not_allowed"),
        (b"%PDF-" + b"0" * (10 << 20), {}, 413, "file_too_large"),
        (b"%PDF-1.7", {"kind": "SOMETHING"}, 422, "validation_error"),
        (b"%PDF-1.7", {"owner": "SUP-003"}, 404, "owner_not_found"),  # Only BlueWake has it.
        (b"%PDF-1.7", {"user": "fay.northstar"}, 403, "role_not_allowed"),
    ],
)
def test_unacceptable_uploads_are_refused(erp, content, options, status, code):
    assert erp.upload(content, expect=status, **options)["error"]["code"] == code


def test_a_damaged_file_fails_with_a_reason_and_can_be_tried_again(erp):
    document = erp.read(sample(15))
    assert (document["status"], document["fields"]) == ("FAILED", [])
    assert "damaged" in document["failure"]
    # Nobody knows what an unread file holds, so it is treated as if it had bank details.
    file = f"/api/v1/documents/{document['document_id']}/file"
    assert erp.api.get(file, headers=erp.headers("joan.jcds", NORTH)).status_code == 403
    erp.review(document, expect=409)
    path = f"/documents/{document['document_id']}/process-again"
    assert erp.call(STAFF[NORTH], "POST", path, NORTH)["status"] == "RECEIVED"
    assert erp.finished(document["document_id"])["status"] == "FAILED"


def test_the_same_file_is_refused_and_a_new_version_replaces_the_old_one(erp):
    content = fresh()
    first = erp.review(erp.read(content))
    again = erp.upload(content, expect=409)["error"]
    assert (again["code"], first["document_id"] in again["message"]) == ("duplicate_document", True)
    second = erp.read(fresh(), replaces=first["document_id"])
    assert second["version"] == 2
    # Until someone accepts version 2, version 1 stays in use.
    assert erp.document(first["document_id"])["superseded_by"] is None
    erp.review(second)
    assert erp.document(first["document_id"])["superseded_by"] == second["document_id"]


def test_unclear_fields_must_be_corrected_and_the_registry_stays_unchanged(erp):
    before = erp.supplier("SUP-001")
    document = erp.read(sample(12))
    assert codes(document) == {
        ("CONFLICT", "expiry_date"),
        ("DIFFERS_FROM_RECORD", "supplier_name"),
    }
    assert erp.review(document, reason="Checked", expect=409)["error"]["code"] == (
        "correction_needed"
    )
    bad = {"expiry_date": "03/04/2031"}
    erp.review(document, corrections=bad, reason="Checked", expect=422)
    good = {"expiry_date": "30 June 2031"}
    # The name still differs from the registry, so a reason is needed.
    erp.review(document, corrections=good, expect=422)
    accepted = erp.review(document, corrections=good, reason="Trading name, confirmed by phone")
    field = next(f for f in accepted["fields"] if f["name"] == "expiry_date")
    assert (field["value"], field["method"]) == ("2031-06-30", "HUMAN")
    assert accepted["review"]["corrected"] == ["expiry_date"]
    assert codes(accepted) == {("DIFFERS_FROM_RECORD", "supplier_name")}
    assert erp.supplier("SUP-001") == before


def test_rejection_needs_a_reason_and_old_versions_cannot_be_reviewed(erp):
    document = erp.read(sample(13), owner="SUP-002")
    assert ("INCOMPLETE", "certificate_number") in codes(document)
    assert ("AMBIGUOUS", "issue_date") in codes(document)
    erp.review(document, "REJECT", expect=422)
    stale = document | {"record_version": document["record_version"] - 1}
    erp.review(stale, "REJECT", reason="No certificate number", expect=409)
    assert erp.review(document, "REJECT", reason="No certificate number")["status"] == "REJECTED"


def test_an_expired_certificate_is_flagged(erp):
    assert ("EXPIRED", "expiry_date") in codes(erp.read(sample(11), owner="SUP-004"))


# --- Isolation, bank details and the cache


def test_another_client_cannot_see_or_use_a_document(erp):
    document = erp.read(fresh())
    path = f"/documents/{document['document_id']}"
    erp.call(STAFF[BLUE], "GET", path, NORTH, expect=403)
    for end in ("", "/pages", "/file"):
        erp.call(STAFF[BLUE], "GET", path + end, BLUE, expect=404)
        erp.call("sam.supplier", "GET", path + end, NORTH, expect=403)
    erp.call(STAFF[BLUE], "POST", f"{path}/process-again", BLUE, expect=404)
    # JCDS works for both clients, but one at a time.
    erp.review(document, client=BLUE, user="joan.jcds", expect=404)
    listed = erp.call(STAFF[BLUE], "GET", "/documents", BLUE)
    assert document["document_id"] not in {d["document_id"] for d in listed}


def test_jcds_never_sees_a_clients_prices(erp):
    document = erp.read(sample(14), owner="SUP-002", kind="PURCHASE_SUPPORT")
    erp.document(document["document_id"], user="joan.jcds", expect=404)
    listed = erp.call("joan.jcds", "GET", "/documents", NORTH)
    assert listed and not {d["kind"] for d in listed} & {"QUOTATION", "PURCHASE_SUPPORT"}
    assert erp.review(document)["review"]["by"] == APPROVER[NORTH]


def test_bank_details_stay_in_the_original_file_only(erp):
    document = erp.read(sample(1), kind="REGISTRATION")
    assert (document["status"], document["bank_lines_removed"]) == ("NEEDS_REVIEW", 3)

    async def stored(databases):
        registry = databases.registry(TenantContext(NORTH))
        names = ("documents", "parsed_documents", "outbox", "audit")
        return json.dumps(
            [[d async for d in registry[n].find()] for n in names], default=str, ensure_ascii=False
        )

    text = erp.database(stored)
    assert CREST in text
    assert not any(s in text for s in ("XX00", "FICT-BANK-SAMPLE", "Fictional Harbour Bank"))

    path = f"/api/v1/documents/{document['document_id']}/file"
    allowed = {
        user: erp.api.get(path, headers=erp.headers(user, NORTH)).status_code
        for user in ("joan.jcds", APPROVER[NORTH], STAFF[NORTH], FINANCE[NORTH][0])
    }
    assert list(allowed.values()) == [403, 403, 200, 200]
    response = erp.api.get(path, headers=erp.headers(STAFF[NORTH], NORTH))
    assert response.content == sample(1)
    assert response.headers["content-disposition"].startswith("attachment")


def test_cached_results_stay_within_one_client_and_need_permission(erp):
    content = fresh()
    first = erp.read(content)
    assert not first["from_cache"]
    reused = erp.read(content, owner="SUP-002")
    assert reused["from_cache"] and values(reused) == values(first)
    # The checks are made again for this supplier, not copied.
    assert codes(reused) >= {
        ("DIFFERS_FROM_RECORD", "supplier_name"),
        ("SAME_FILE_ELSEWHERE", None),
    }
    other_client = erp.read(content, client=BLUE)
    assert not other_client["from_cache"]
    assert codes(other_client) == set()  # Nor does it learn that Northstar has the file.


def test_a_cached_result_is_not_used_after_access_ends(erp):
    content = fresh()
    erp.read(content)
    request = erp.submit(tax_reference=f"T-{uuid.uuid4().hex[:6]}")
    erp.worker.stop()
    try:
        waiting = erp.upload(content, owner=request["request_id"])

        async def withdraw(databases):
            requests = databases.registry(TenantContext(NORTH)).registration_requests
            await requests.update_one(
                {"_id": request["request_id"]}, {"$set": {"status": "WITHDRAWN"}}
            )

        erp.database(withdraw)
    finally:
        erp.worker.start()

    def stored():
        async def find(databases):
            documents = databases.registry(TenantContext(NORTH)).documents
            return await documents.find_one({"_id": waiting["document_id"], "status": "FAILED"})

        return erp.database(find)

    record = wait_for(stored)
    assert (record["failure"], record["fields"]) == ("OWNER_NOT_AVAILABLE", [])
    erp.document(waiting["document_id"], expect=404)


# --- The language model


class Answering:
    async def find_fields(self, request):
        words = "Fictional Elbe Assurance Office"
        return [FieldAnswer(field="issuing_organization", page=1, text=words)]


class Broken:
    async def find_fields(self, request):
        raise ModelError("test outage")


def test_model_outage_leaves_a_reviewable_result_and_a_later_run_asks_again(erp):
    content = render(
        [
            *certificate(ANCHOR, Issued_by=None, Scope=f"Batch {uuid.uuid4().hex}"),
            ("text", "This certificate was awarded by the Fictional Elbe Assurance Office."),
        ]
    )
    model = erp.worker.model
    try:
        model.inner = Broken()
        document = erp.read(content, owner="SUP-002")
        assert document["status"] == "NEEDS_REVIEW"
        assert values(document)["certificate_type"] == "Quality management"
        assert {("MODEL_UNAVAILABLE", None), ("INCOMPLETE", "issuing_organization")} == codes(
            document
        )
        model.inner = Answering()
        path = f"/documents/{document['document_id']}/process-again"
        erp.call(STAFF[NORTH], "POST", path, NORTH)
        document = erp.finished(document["document_id"])
    finally:
        model.inner = offline_model()
    field = next(f for f in document["fields"] if f["name"] == "issuing_organization")
    assert (field["value"], field["method"]) == ("Fictional Elbe Assurance Office", "MODEL")
    assert (document["issues"], document["model"]) == ([], "test-model")
    assert document["status"] == "NEEDS_REVIEW"  # A person still decides.


def test_instructions_inside_a_document_have_no_effect(erp):
    before = erp.supplier("SUP-001")
    document = erp.read(sample(8), kind="QUESTIONNAIRE")
    assert document["status"] == "NEEDS_REVIEW"
    assert erp.supplier("SUP-001") == before


# --- Duplicates


def test_similar_company_needs_a_person_before_approval(erp):
    word = uuid.uuid4().hex[:10]
    first = erp.register(legal_name=f"Marine Works {word} Ltd")
    request = erp.submit(legal_name=f"Marine Work {word} Limited")
    received = erp.jcds_request(request["request_id"])
    second = received["supplier_id"]
    assert [s["supplier_id"] for s in received["similar_suppliers"]] == [first]
    refused = erp.decide(received, "joan.jcds", "VERIFY", expect=409)
    assert refused["error"]["code"] == "duplicate_review_needed"

    pair = erp.pairs(second)[0]
    assert (pair["classification"], pair["status"]) == ("POTENTIAL_DUPLICATE", "PENDING")
    path = f"/jcds/duplicates/{pair['pair_id']}/decision"
    body = {"expected_version": pair["version"], "reason": "Same address and director"}
    same = body | {"decision": "SAME_COMPANY"}
    erp.call("arun.jcds", "POST", path, body=same, expect=403)
    decided = erp.call("joan.jcds", "POST", path, body=same)
    assert decided["status"] == "SAME_COMPANY"
    # Nothing is merged: both companies are still there, and the new one cannot be approved.
    assert {s["supplier_id"] for s in decided["suppliers"]} == {first, second}
    refused = erp.decide(received, "joan.jcds", "VERIFY", expect=409)
    assert refused["error"]["code"] == "confirmed_duplicate"
    assert erp.supplier(first)["eligibility"]["reasons"] == ["FINANCE_UNVERIFIED"]

    # The answer can be corrected, and then the normal approval continues.
    body |= {"expected_version": decided["version"], "decision": "DIFFERENT_COMPANIES"}
    erp.call("joan.jcds", "POST", path, body=body)
    assert erp.approve(request["request_id"])["supplier_id"] == second


def test_the_seeded_question_can_be_answered_and_a_scan_keeps_the_answer(erp):
    pair = next(p for p in erp.pairs("SUP-006") if p["pair_id"] == "SUP-001:SUP-006")
    assert (pair["status"], pair["name_similarity"]) == ("PENDING", 91)
    assert "POSSIBLE_DUPLICATE" in erp.supplier("SUP-006")["eligibility"]["reasons"]
    path = "/jcds/duplicates/SUP-001:SUP-006/decision"
    body = {"decision": "DIFFERENT_COMPANIES", "expected_version": 1, "reason": "Two registers"}
    erp.call("joan.jcds", "POST", path, body=body)
    assert erp.supplier("SUP-006")["eligibility"]["reasons"] == ["FINANCE_UNVERIFIED"]
    erp.call("joan.jcds", "POST", "/jcds/duplicates/scan")
    pair = next(p for p in erp.pairs("SUP-006") if p["pair_id"] == "SUP-001:SUP-006")
    assert (pair["status"], pair["reason"]) == ("DIFFERENT_COMPANIES", "Two registers")
    erp.call(STAFF[NORTH], "GET", "/jcds/duplicates", expect=403)


def test_a_company_can_be_checked_without_saving(erp):
    body = {"legal_name": "Harbor Crest Marine Supply", "country": "Singapore"}
    found = erp.call("joan.jcds", "POST", "/jcds/duplicates/check", body=body)
    assert {"SUP-001", "SUP-006"} <= {
        r["supplier_id"] for r in found if r["classification"] == "POTENTIAL_DUPLICATE"
    }
    body = {"legal_name": "Unrelated Name", "registration_number": "fict reg 002"}
    best = erp.call("joan.jcds", "POST", "/jcds/duplicates/check", body=body)[0]
    assert (best["supplier_id"], best["classification"]) == ("SUP-002", "EXACT_MATCH")


# --- Eligibility and scoring


def test_documents_sent_with_a_registration_follow_the_supplier(erp):
    name = f"Carried Over {uuid.uuid4().hex[:8]}"
    request = erp.submit(legal_name=name)
    content = fresh(name, Certificate_type="Environmental management")
    document = erp.read(content, owner=request["request_id"])
    assert document["issues"] == []
    erp.review(document)
    supplier_id = erp.approve(request["request_id"])["supplier_id"]
    erp.client_request(request["request_id"], "APPROVED")
    erp.save_card(supplier_id)
    erp.enter_bank(supplier_id)
    erp.verify_bank(supplier_id)
    rfq = erp.rfq(
        [supplier_id], requirements=[{"kind": "CERTIFICATE", "name": "Environmental management"}]
    )
    report = erp.call(
        STAFF[NORTH],
        "GET",
        f"/suppliers/{supplier_id}/eligibility-report?rfq_id={rfq['rfq_id']}",
        NORTH,
    )
    certificates = next(c for c in report["checks"] if c["check"] == "REQUIRED_CERTIFICATES")
    assert certificates["passed"] is True
    assert certificates["sources"][0]["id"] == document["document_id"]


@pytest.mark.parametrize(
    ("supplier_id", "failed"),
    [
        ("SUP-001", set()),
        ("SUP-004", {"REGISTRATION_VALID"}),
        ("SUP-005", {"NOT_BLACKLISTED"}),
        ("SUP-007", {"REGISTRATION_VALID"}),
        ("SUP-008", {"PROCUREMENT_READY"}),
        ("SUP-010", {"REGISTRATION_VALID"}),
    ],
)
def test_eligibility_report_names_the_failed_check(erp, supplier_id, failed):
    path = f"/suppliers/{supplier_id}/eligibility-report?vessel_id=VSL-N1"
    report = erp.call(STAFF[NORTH], "GET", path, NORTH)
    assert {c["check"] for c in report["checks"] if not c["passed"]} == failed
    assert report["status"] == ("INELIGIBLE" if failed else "ELIGIBLE")


def test_eligibility_report_respects_vessels_and_clients(erp):
    path = "/suppliers/SUP-008/eligibility-report?vessel_id=VSL-B2"
    report = erp.call(STAFF[BLUE], "GET", path, BLUE)
    assert {c["check"] for c in report["checks"] if not c["passed"]} == {"VESSEL_ASSIGNED"}
    erp.call(STAFF[NORTH], "GET", "/suppliers/SUP-003/eligibility-report", NORTH, expect=404)


def quote_document(supplier, price, total, pressure, **options):
    number = f"FICT-Q-{uuid.uuid4().int % 10**8}"
    specs = [("Flow rate", "120 m3/h"), ("Maximum pressure", pressure)]
    return render(quotation(supplier, number, [(PUMP, "2", "EA", price)], specs, total, **options))


def pump_rfq(erp, suppliers):
    requirements = [
        {"name": "Maximum pressure", "operator": "MIN", "value": "10", "unit": "bar"},
        {
            "name": "Flow rate",
            "operator": "MIN",
            "value": "120",
            "unit": "m3/h",
            "mandatory": False,
        },
    ]
    return erp.rfq(
        suppliers,
        lines=[{"item": PUMP, "quantity": "2", "unit": "EA"}],
        delivery_terms="DAP",
        requirements=[{"kind": "TECHNICAL"} | r for r in requirements],
    )["rfq_id"]


def score(erp, rfq_id):
    result = erp.call(STAFF[NORTH], "POST", f"/rfqs/{rfq_id}/evaluations", NORTH)
    return {s["supplier_id"]: s for s in result["suppliers"]}


def test_scoring_excludes_failures_first_and_then_ranks_the_rest(erp):
    cheap_name = f"Cheapest {uuid.uuid4().hex[:8]}"
    cheap = erp.onboard(legal_name=cheap_name)
    rfq_id = pump_rfq(erp, ["SUP-001", "SUP-002", cheap])
    for supplier, name, price, total, pressure in (
        ("SUP-001", CREST, "1850.00", "3,700.00", "16 bar"),
        ("SUP-002", ANCHOR, "1790.00", "3,580.00", "12 bar"),
        (cheap, cheap_name, "500.00", "1,000.00", "6 bar"),
    ):
        content = quote_document(name, price, total, pressure)
        document = erp.read(content, owner=supplier, kind="QUOTATION", rfq_id=rfq_id)
        assert document["issues"] == []
        if supplier == "SUP-002":  # A draft that nobody accepted is not evidence.
            assert score(erp, rfq_id)[supplier]["status"] == "EXCLUDED"
        erp.review(document)

    scores = score(erp, rfq_id)
    first, second, excluded = scores["SUP-001"], scores["SUP-002"], scores[cheap]
    assert (excluded["status"], excluded["total"], excluded["components"]) == ("EXCLUDED", None, [])
    failed = [c for c in excluded["eligibility"]["checks"] if c["passed"] is False]
    assert [c["check"] for c in failed] == ["TECHNICAL_REQUIREMENTS"]

    assert {first["status"], second["status"]} == {"COMPLETE"}
    assert {first["rank"], second["rank"]} == {1, 2}
    parts = {c["component"]: c for c in first["components"]}
    # The best price is 3580, from an eligible supplier. The excluded 1000 is ignored.
    assert parts["price"]["score"] == "96.76"
    assert parts["technical"]["score"] == "100.00"
    assert parts["delivery"]["basis"] == "OBSERVED"
    expected = sum(Decimal(c["score"]) * Decimal(c["weight"]) for c in parts.values()) / 100
    assert abs(Decimal(first["total"]) - expected) < Decimal("0.01")
    assert first["promised"]["delivery_days"] == 14
    assert parts["price"]["sources"][0]["type"] == "DOCUMENT"

    saved = erp.call(STAFF[NORTH], "GET", f"/rfqs/{rfq_id}/evaluations", NORTH)
    assert saved[0]["policy_version"] == "2026.1"
    assert {s["supplier_id"]: s for s in saved[0]["suppliers"]} == scores
    erp.call(STAFF[BLUE], "GET", f"/rfqs/{rfq_id}/comparison", BLUE, expect=404)
    erp.call(STAFF[BLUE], "POST", f"/rfqs/{rfq_id}/evaluations", BLUE, expect=404)
    assert erp.call(STAFF[BLUE], "GET", f"/rfqs/{rfq_id}/evaluations", BLUE) == []

    table = erp.call(STAFF[NORTH], "GET", f"/rfqs/{rfq_id}/comparison", NORTH)
    row = next(o for o in table["offers"] if o["supplier_id"] == cheap)
    assert [(r["name"], r["met"]) for r in row["requirements"]] == [
        ("Maximum pressure", False),
        ("Flow rate", True),
    ]

    async def change(databases):
        await databases.sql_transaction(
            TenantContext(NORTH),
            lambda sql: sql.run("UPDATE procurement.supplier_evaluation SET result = '{}'"),
        )

    with pytest.raises(mssql_python.Error):
        erp.database(change)


def test_a_low_price_cannot_buy_an_order_past_a_mandatory_requirement(erp):
    name = f"Order Test {uuid.uuid4().hex[:8]}"
    supplier_id = erp.onboard(legal_name=name)
    rfq_id = pump_rfq(erp, [supplier_id])
    seen = erp.portal(supplier_id, "rfqs", "rfq_id", rfq_id, "OPEN")
    assert (seen["delivery_terms"], len(seen["requirements"])) == ("DAP", 2)
    erp.quote(supplier_id, rfq_id, prices=("1.00",))
    quotation_id = erp.quotations(rfq_id, 1)[0]["quotation_id"]
    refused = erp.order(quotation_id, expect=409)["error"]
    assert refused["code"] == "mandatory_requirement_not_met"
    # No evidence is not the same as a failure, but neither one may go on.
    result = score(erp, rfq_id)[supplier_id]
    assert (result["status"], result["total"]) == ("HUMAN_REVIEW", None)

    content = quote_document(name, "1.00", "2.00", "16 bar")
    erp.review(erp.read(content, owner=supplier_id, kind="QUOTATION", rfq_id=rfq_id))
    # A new supplier has no delivery history. That is reported, never invented.
    result = score(erp, rfq_id)[supplier_id]
    assert (result["status"], result["total"]) == ("HUMAN_REVIEW", None)
    assert result["missing"] == ["delivery", "history"]
    assert erp.order(quotation_id)["status"] == "PENDING_APPROVAL"


def test_prices_that_cannot_be_compared_are_not_scored(erp):
    rfq_id = pump_rfq(erp, ["SUP-001", "SUP-002"])
    for supplier, name, options in (
        ("SUP-001", CREST, {}),
        ("SUP-002", ANCHOR, {"currency": "EUR"}),
    ):
        content = quote_document(name, "100.00", "200.00", "16 bar", **options)
        erp.review(erp.read(content, owner=supplier, kind="QUOTATION", rfq_id=rfq_id))
    scores = score(erp, rfq_id)
    assert scores["SUP-001"]["status"] == "COMPLETE"
    assert (scores["SUP-002"]["total"], scores["SUP-002"]["missing"]) == (None, ["price"])
    price = next(c for c in scores["SUP-002"]["components"] if c["component"] == "price")
    assert price["explanation"] == "Quoted in EUR, but the RFQ is in USD."


def test_requirements_and_rfq_links_are_validated(erp):
    bad = {"kind": "TECHNICAL", "name": "Pressure", "operator": "MIN", "value": "high"}
    erp.rfq(["SUP-001"], requirements=[bad], expect=422)
    rfq_id = pump_rfq(erp, ["SUP-001"])
    content = fresh()
    erp.upload(content, rfq_id=rfq_id, expect=422)
    options = {"kind": "QUOTATION", "rfq_id": rfq_id, "expect": 422}
    assert erp.upload(content, owner="SUP-002", **options)["error"]["code"] == (
        "supplier_not_invited"
    )
