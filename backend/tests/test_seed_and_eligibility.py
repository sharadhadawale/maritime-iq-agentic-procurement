import hashlib
import json
from collections import Counter
from datetime import date, timedelta

import pymupdf
import pytest

from app.config import REPO_ROOT
from app.eligibility import assess
from app.seed import _render, build_dataset, build_documents

DATA = build_dataset()
DOCUMENTS = build_documents()
SUPPLIERS = {s["supplier_id"]: s for s in DATA["suppliers"]}
CARDS = {(c["client_id"], c["supplier_id"]): c for c in DATA["contact_cards"]}
TODAY = date(2026, 12, 29)


def finance_verified(client_id: str, supplier_id: str) -> bool:
    card = CARDS.get((client_id, supplier_id))
    return bool(card) and card["finance"]["status"] == "VERIFIED"


def test_dataset_has_the_required_size():
    assert len(DATA["vessels"]) == 5
    assert Counter(v["client_id"] for v in DATA["vessels"]) == {"northstar": 3, "bluewake": 2}
    assert len(DATA["suppliers"]) == 10
    assert len(DATA["purchase_transactions"]) == 100
    assert len(DATA["delivery_records"]) == 100
    assert len(DOCUMENTS) == 30


def test_committed_files_match_the_generator():
    assert json.loads((REPO_ROOT / "data/dataset.json").read_text("utf-8")) == DATA
    manifest = json.loads((REPO_ROOT / "data/documents.json").read_text("utf-8"))
    for expected, committed in zip(DOCUMENTS, manifest, strict=True):
        assert committed | expected == committed
        content = (REPO_ROOT / "data/documents" / committed["file"]).read_bytes()
        assert hashlib.sha256(content).hexdigest() == committed["sha256"]


def test_rendering_is_reproducible():
    for document in (DOCUMENTS[0], next(d for d in DOCUMENTS if d["scanned"])):
        assert _render(document) == _render(document)


def test_scanned_documents_have_no_text_and_the_others_do():
    for document in json.loads((REPO_ROOT / "data/documents.json").read_text("utf-8")):
        text = pymupdf.open(REPO_ROOT / "data/documents" / document["file"])[0].get_text()
        if document["scanned"]:
            assert text.strip() == ""
        else:
            assert all(v in text for v in document["expected_fields"].values())


@pytest.mark.parametrize(
    ("client_id", "supplier_id", "reasons"),
    [
        ("northstar", "SUP-001", []),
        ("northstar", "SUP-004", ["CERTIFICATE_EXPIRED"]),
        ("northstar", "SUP-005", ["BLACKLISTED"]),
        ("northstar", "SUP-006", ["POSSIBLE_DUPLICATE", "FINANCE_UNVERIFIED"]),
        ("northstar", "SUP-007", ["MISSING_INFORMATION"]),
        ("northstar", "SUP-008", ["FINANCE_UNVERIFIED"]),
        ("bluewake", "SUP-008", []),
        ("northstar", "SUP-009", ["NOT_APPROVED", "FINANCE_UNVERIFIED"]),
        ("northstar", "SUP-010", ["CERTIFICATE_MISSING"]),
    ],
)
def test_eligibility(client_id, supplier_id, reasons):
    result = assess(SUPPLIERS[supplier_id], finance_verified(client_id, supplier_id), TODAY)
    assert result.reasons == reasons
    assert result.eligible is (not reasons)


def test_certificate_is_valid_on_its_last_day():
    supplier = SUPPLIERS["SUP-001"] | {"certificate_expiry": str(TODAY)}
    assert assess(supplier, True, TODAY).eligible
    assert not assess(supplier, True, TODAY + timedelta(days=1)).eligible


def test_transactions_respect_vessel_assignments_and_history():
    assigned = {
        (link["client_id"], link["supplier_id"], v)
        for link in DATA["supplier_links"]
        for v in link["vessel_ids"]
    }
    for t in DATA["purchase_transactions"]:
        assert (t["client_id"], t["supplier_id"], t["vessel_id"]) in assigned
        blocked_on = SUPPLIERS[t["supplier_id"]].get("blacklisted_on")
        assert blocked_on is None or t["order_date"] < blocked_on
