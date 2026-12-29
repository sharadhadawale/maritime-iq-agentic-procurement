"""Supplier documents, duplicates and scoring, over the public API only.

Upload -> reading in the worker -> human review -> duplicate question -> RFQ with
requirements -> quotation documents -> eligibility -> scores.

Each run uses new copies of the files and one new fictional company, so it can be
repeated. --save-examples writes the answers of the API to data/extracted.
"""

import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.samples import quotation, render  # noqa: E402
from demo import API, day, onboard, refused, request, say, send, tokens, wait  # noqa: E402

NINA, PETRA, JOAN, NORTH = "nina.northstar", "petra.northstar", "joan.jcds", "northstar"
PUMP = "Cooling water pump"
examples: dict[str, dict | list] = {}


def sample(number: int) -> bytes:
    """A sample file. The comment after its end makes it a new file for the ERP."""
    folder = ROOT / "data" / "supplier-documents"
    content = next(folder.glob(f"{number:02d}-*")).read_bytes()
    return content + f"\n% copy {uuid.uuid4()}\n".encode()


def read(filename: str, content: bytes, owner: str, kind: str, **options) -> dict:
    """Uploads a file as Nina and waits until the worker has read it."""
    send("GET", "/me", NINA)  # signs Nina in
    query = urlencode({"owner_id": owner, "kind": kind, "filename": filename} | options)
    headers = {"Authorization": f"Bearer {tokens[NINA]}", "X-Client-ID": NORTH}
    upload = urllib.request.Request(f"{API}/documents?{query}", content, headers, method="POST")
    try:
        with urllib.request.urlopen(upload, timeout=20) as response:
            path = f"/documents/{json.load(response)['document_id']}"
    except urllib.error.HTTPError as exc:
        exc.detail = json.load(exc)["error"]
        raise

    def finished():
        found = send("GET", path, NINA, NORTH)
        return found if found["status"] not in ("RECEIVED", "PROCESSING") else None

    return wait(f"{filename} to be read", finished)


def review(document: dict, decision: str, reviewer: str, reason: str = "") -> dict:
    body = {
        "expected_version": document["record_version"],
        "decision": decision,
        "reason": reason,
    }
    path = f"/documents/{document['document_id']}/review"
    done = send("POST", path, reviewer, NORTH, body)
    say(f"{reviewer}: {document['filename']} is {done['status']}")
    return done


def value(document: dict, name: str):
    return next(f["value"] for f in document["fields"] if f["name"] == name)


def documents() -> None:
    print("1. Nina uploads documents and the worker reads them")
    form = read("registration-form.pdf", sample(1), "SUP-001", "REGISTRATION")
    say(f"Form: {value(form, 'supplier_name')}, read by {form['read_by']}")
    pages = send("GET", f"/documents/{form['document_id']}/pages", NINA, NORTH)
    assert form["bank_lines_removed"] and "FICT-BANK" not in json.dumps([form, pages])
    say(f"{form['bank_lines_removed']} lines with bank details were removed from the text")
    scan = read("certificate-scan.pdf", sample(3), "SUP-002", "QUALITY_CERTIFICATE")
    assert scan["read_by"] == "OCR"
    say(f"Scan: number {value(scan, 'certificate_number')}, read by OCR")
    certificate = read("certificate.pdf", sample(2), "SUP-001", "QUALITY_CERTIFICATE")
    say(f"Certificate: {value(certificate, 'certificate_type')}, read by {certificate['read_by']}")
    conflict = read("conflicting.pdf", sample(12), "SUP-001", "QUALITY_CERTIFICATE")
    for issue in conflict["issues"]:
        say(f"{issue['code']}: {issue['message']}")
    broken = read("corrupted.pdf", sample(15), "SUP-001", "QUALITY_CERTIFICATE")
    assert broken["status"] == "FAILED"
    say(f"Damaged file: {broken['failure']}")

    print("2. A person reviews each draft")
    before = send("GET", "/suppliers/SUP-001", NINA, NORTH)
    path = f"/documents/{conflict['document_id']}/review"
    body = {
        "expected_version": conflict["record_version"],
        "decision": "ACCEPT",
        "reason": "Fine",
    }
    say(f"Nina cannot review it: {refused(403, 'POST', path, NINA, NORTH, body)}")
    say(f"Joan cannot accept the conflict: {refused(409, 'POST', path, JOAN, NORTH, body)}")
    review(conflict, "REJECT", JOAN, "Two expiry dates and another company's name")
    examples["registration-form"] = review(form, "ACCEPT", JOAN, "Checked against the form")
    review(certificate, "ACCEPT", JOAN, "Checked against the certificate")
    examples["certificate-scan"] = review(scan, "ACCEPT", JOAN, "Checked against the scan")
    examples["conflicting-certificate"] = conflict
    assert send("GET", "/suppliers/SUP-001", NINA, NORTH) == before
    say("The approved supplier record did not change")
    path = f"/documents/{form['document_id']}"
    say(f"BlueWake asks for the form: {refused(404, 'GET', path, 'ben.bluewake', 'bluewake')}")


def duplicates(code: str) -> tuple[str, str]:
    print("3. Duplicate check, then a new low-price supplier")
    body = {"legal_name": "Harbour Crest Marine Supply Limited", "country": "Singapore"}
    found = send("POST", "/jcds/duplicates/check", JOAN, body=body)
    assert found[0]["classification"] == "POTENTIAL_DUPLICATE"
    say(f"'{body['legal_name']}' looks like {found[0]['legal_name']}: {found[0]['reasons'][0]}")
    name = f"Cheapest Pumps {code} (fictional)"
    details = {
        "legal_name": name,
        "country": "Singapore",
        "category": "Pumps",
        "tax_reference": f"TAX-{code}",
        "registration_number": f"REG-{code}",
        "certificate_expiry": day(365),
    }
    supplier_id = request(NORTH, {"type": "NEW", "details": details})
    return supplier_id, name


def scores(cheap: str, cheap_name: str) -> None:
    vessel = onboard(NORTH, cheap)
    print("4. RFQ with a mandatory requirement, and three quotation documents")
    rfq = {
        "title": "Cooling water pumps",
        "vessel_id": vessel,
        "currency": "USD",
        "quote_due": day(7),
        "required_by": day(60),
        "delivery_terms": "DAP",
        "lines": [{"item": PUMP, "quantity": "2", "unit": "EA"}],
        "requirements": [
            {
                "kind": "TECHNICAL",
                "name": "Maximum pressure",
                "operator": "MIN",
                "value": "10",
                "unit": "bar",
            },
            {
                "kind": "TECHNICAL",
                "name": "Flow rate",
                "operator": "MIN",
                "value": "120",
                "unit": "m3/h",
                "mandatory": False,
            },
        ],
        "supplier_ids": ["SUP-001", "SUP-002", cheap],
    }
    rfq_id = send("POST", "/rfqs", NINA, NORTH, rfq)["rfq_id"]
    names = {s["supplier_id"]: s["legal_name"] for s in send("GET", "/suppliers", NINA, NORTH)}
    offers = {
        "SUP-001": (names["SUP-001"], "1850.00", "3,700.00", "16 bar", "120 m3/h"),
        "SUP-002": (names["SUP-002"], "1790.00", "3,580.00", "12 bar", "110 m3/h"),
        cheap: (cheap_name, "500.00", "1,000.00", "6 bar", "120 m3/h"),
    }
    for supplier_id, (name, price, total, pressure, flow) in offers.items():
        number = f"FICT-Q-{uuid.uuid4().int % 10**8}"
        specs = [("Flow rate", flow), ("Maximum pressure", pressure)]
        content = render(quotation(name, number, [(PUMP, "2", "EA", price)], specs, total))
        filename = f"quotation-{supplier_id.lower()}.pdf"
        document = read(filename, content, supplier_id, "QUOTATION", rfq_id=rfq_id)
        say(f"{supplier_id}: {total} USD, {pressure}, {flow}")
        accepted = review(document, "ACCEPT", PETRA, "Checked against the quotation")
        examples.setdefault("quotation", accepted)

    print("5. Eligibility first, then scores")
    result = send("POST", f"/rfqs/{rfq_id}/evaluations", NINA, NORTH, {})
    examples["comparison"] = send("GET", f"/rfqs/{rfq_id}/comparison", NINA, NORTH)
    examples["evaluation"] = result
    for s in result["suppliers"]:
        say(f"{s['supplier_id']}: {s['status']}, total {s['total']}")
        for c in s["components"]:
            say(f"   {c['component']:<10} {c['score']:>6} x {c['weight']}%  {c['explanation']}")
        for c in s["eligibility"]["checks"]:
            if c["passed"] is False:
                say(f"   {c['check']}: {c['detail']}")
    by_id = {s["supplier_id"]: s for s in result["suppliers"]}
    assert (by_id[cheap]["status"], by_id[cheap]["total"]) == ("EXCLUDED", None)
    assert by_id["SUP-001"]["status"] == by_id["SUP-002"]["status"] == "COMPLETE"
    again = send("POST", f"/rfqs/{rfq_id}/evaluations", NINA, NORTH, {})
    assert [s["total"] for s in again["suppliers"]] == [s["total"] for s in result["suppliers"]]
    say("The lowest price was excluded, and a second calculation gave the same totals")


def main() -> int:
    started = time.monotonic()
    code = uuid.uuid4().hex[:6].upper()
    documents()
    scores(*duplicates(code))
    if "--save-examples" in sys.argv:
        folder = ROOT / "data" / "extracted"
        folder.mkdir(exist_ok=True)
        for name, content in examples.items():
            text = json.dumps(content, indent=2, ensure_ascii=False) + "\n"
            (folder / f"{name}.json").write_text(text, encoding="utf-8", newline="\n")
        say(f"Saved {len(examples)} examples in data/extracted")
    print(f"\nJOURNEY COMPLETE in {time.monotonic() - started:.1f} s")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.HTTPError as error:
        print(f"FAILED: {error.url} -> {error.code} {error.detail}")
    except (AssertionError, OSError) as error:
        print(f"FAILED: {error}")
    sys.exit(1)
