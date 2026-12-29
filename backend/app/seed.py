"""Fictional, reproducible data. The same code always produces the same records.

python -m app.seed <folder> writes the data set and documents for review.
"""

import hashlib
import json
import random
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

VESSELS = [
    {"vessel_id": "VSL-N1", "client_id": "northstar", "name": "MV Northern Ember"},
    {"vessel_id": "VSL-N2", "client_id": "northstar", "name": "MV Polar Thistle"},
    {"vessel_id": "VSL-B1", "client_id": "bluewake", "name": "MV Azure Finch"},
    {"vessel_id": "VSL-B2", "client_id": "bluewake", "name": "MV Cobalt Heron"},
]

# Added in P3. Kept apart, because the reproducible history above draws from VESSELS.
LATER_VESSELS = [
    {"vessel_id": "VSL-N3", "client_id": "northstar", "name": "MV Ocean Star"},
]

# id, name, country, category, certificate expiry, overrides
_SUPPLIERS = [
    ("001", "Harbour Crest Marine Supplies Ltd", "Singapore", "Pumps", "2031-06-30", {}),
    ("002", "Blue Anchor Engine Parts GmbH", "Germany", "Engine spares", "2030-11-30", {}),
    ("003", "Tidewater Safety Equipment BV", "Netherlands", "Safety", "2031-03-31", {}),
    ("004", "Coral Bay Lubricants Pte", "Singapore", "Lubricants", "2025-09-30", {}),
    (
        "005",
        "Iron Gull Ship Chandlers",
        "Panama",
        "Provisions",
        "2030-01-31",
        {"status": "BLACKLISTED", "blacklisted_on": "2025-03-01"},
    ),
    (
        "006",
        "Harbor Crest Marine Supply Limited",
        "Singapore",
        "Pumps",
        "2031-06-30",
        {"possible_duplicate_of": "SUP-001"},
    ),
    (
        "007",
        "Lantern Point Electronics",
        "Japan",
        "Navigation",
        "2030-08-31",
        {"tax_reference": None},
    ),
    ("008", "Westquay Valves and Fittings", "United Kingdom", "Valves", "2030-12-31", {}),
    (
        "009",
        "Silver Keel Paints",
        "Norway",
        "Coatings",
        "2031-01-31",
        {"status": "PENDING_VERIFICATION"},
    ),
    ("010", "Polar Mast Rigging", "Canada", "Rigging", None, {}),
]
_SUBSCRIPTIONS = {
    "northstar": ["001", "002", "004", "005", "006", "007", "008", "010"],
    "bluewake": ["001", "003", "004", "005", "008"],
}
# Finance is checked by each client separately, so the answers can differ.
_FINANCE_UNVERIFIED = {("northstar", "008"), ("northstar", "006")}
_BUYS_FROM = {"northstar": ["001", "002", "004", "005"], "bluewake": ["001", "003", "004"]}
_LAST_ORDER = {"004": date(2025, 9, 1), "005": date(2025, 2, 1)}
_ITEMS = {
    "001": [("Cooling water pump", 1850), ("Pump seal kit", 240)],
    "002": [("Fuel injector nozzle", 410), ("Piston ring set", 980)],
    "003": [("Immersion suit", 320), ("Fire hose 20 m", 145)],
    "004": [("Cylinder oil drum", 690), ("Hydraulic oil drum", 520)],
    "005": [("Dry provisions pallet", 760)],
}


def _transactions() -> list[dict]:
    rng = random.Random(33)  # noqa: S311 - reproducible test data, not security
    start, rows = date(2024, 1, 8), []
    for number in range(1, 101):
        client = "northstar" if number % 2 else "bluewake"
        supplier = rng.choice(_BUYS_FROM[client])
        last = _LAST_ORDER.get(supplier, date(2026, 11, 30))
        item, price = rng.choice(_ITEMS[supplier])
        vessel = rng.choice([v["vessel_id"] for v in VESSELS if v["client_id"] == client])
        rows.append(
            {
                "transaction_id": f"PT-{number:04d}",
                "client_id": client,
                "supplier_id": f"SUP-{supplier}",
                "vessel_id": vessel,
                "order_date": str(start + timedelta(days=rng.randint(0, (last - start).days))),
                "item": item,
                "quantity": rng.randint(1, 12),
                "unit_price": f"{price * rng.uniform(0.92, 1.12):.2f}",
                "currency": "USD",
            }
        )
    return rows


# Share of late deliveries and of rejected items, so that the scores differ.
_LATE = {"001": 0.1, "002": 0.35, "003": 0.05, "004": 0.3, "005": 0.6}
_REJECTED = {"001": 0.02, "002": 0.01, "003": 0.03, "004": 0.1, "005": 0.2}


def _deliveries(transactions: list[dict]) -> list[dict]:
    """What happened to each earlier purchase. Fictional, but recorded as observed facts."""
    rng = random.Random(34)  # noqa: S311 - reproducible test data, not security
    rows = []
    for t in transactions:
        supplier = t["supplier_id"][-3:]
        promised = date.fromisoformat(t["order_date"]) + timedelta(days=rng.randint(10, 20))
        late = rng.random() < _LATE[supplier]
        delivered = promised + timedelta(days=rng.randint(1, 9) if late else -rng.randint(0, 4))
        rejected = sum(rng.random() < _REJECTED[supplier] for _ in range(t["quantity"]))
        rows.append(
            {
                "transaction_id": t["transaction_id"],
                "client_id": t["client_id"],
                "promised_on": str(promised),
                "delivered_on": str(delivered),
                "accepted_quantity": t["quantity"] - rejected,
            }
        )
    return rows


def build_dataset() -> dict[str, list[dict]]:
    suppliers = [
        {
            "supplier_id": f"SUP-{n}",
            "legal_name": name,
            "country": country,
            "category": category,
            "tax_reference": f"FICT-TAX-{n}",
            "registration_number": f"FICT-REG-{n}",
            "certificate_expiry": expiry,
            "status": "APPROVED",
            "possible_duplicate_of": None,
        }
        | overrides
        for n, name, country, category, expiry, overrides in _SUPPLIERS
    ]
    names = {s["supplier_id"]: s["legal_name"] for s in suppliers}
    vessels = {c: [v["vessel_id"] for v in VESSELS if v["client_id"] == c] for c in _SUBSCRIPTIONS}
    links, cards = [], []
    for client, numbers in _SUBSCRIPTIONS.items():
        for n in numbers:
            # SUP-008 serves one vessel per client; the others serve both.
            assigned = vessels[client][:1] if n == "008" else vessels[client]
            key = {"client_id": client, "supplier_id": f"SUP-{n}"}
            links.append(key | {"vessel_ids": assigned})
            verified = (client, n) not in _FINANCE_UNVERIFIED
            cards.append(
                key
                | {
                    "contact_name": f"Contact {n} for {client.title()}",
                    "email": f"{client}.sup{n}@example.com",
                    "finance": {
                        "bank_reference": f"FICT-BANK-{client[:1].upper()}{n}",
                        "status": "VERIFIED" if verified else "UNVERIFIED",
                    },
                }
            )
    requests = [
        {
            "request_id": f"REG-{client[:1].upper()}{n}",
            "client_id": client,
            "supplier_id": f"SUP-{n}",
            "legal_name": names[f"SUP-{n}"],
            "status": "SUBMITTED" if n == "009" else "APPROVED",
        }
        for client, numbers in (_SUBSCRIPTIONS | {"bluewake": ["003", "008", "009"]}).items()
        for n in numbers
    ]
    transactions = _transactions()
    return {
        "vessels": VESSELS + LATER_VESSELS,
        "suppliers": suppliers,
        "supplier_links": links,
        "contact_cards": cards,
        "registration_requests": requests,
        "purchase_transactions": transactions,
        "delivery_records": _deliveries(transactions),
    }


def build_documents() -> list[dict]:
    """Thirty documents with the answers P2 will be measured against."""
    data = build_dataset()
    suppliers = {s["supplier_id"]: s for s in data["suppliers"]}
    clients: dict[str, list[str]] = {s: [] for s in suppliers}
    for link in data["supplier_links"]:
        clients[link["supplier_id"]].append(link["client_id"])
    documents: list[dict] = []

    def add(kind: str, title: str, fields: dict, allowed: list[str], supplier_id=None, scan=False):
        documents.append(
            {
                "document_id": f"DOC-{len(documents) + 1:03d}",
                "kind": kind,
                "title": title,
                "supplier_id": supplier_id,
                "allowed_clients": allowed,
                "scanned": scan,
                "expected_fields": fields,
            }
        )

    for s in suppliers.values():  # 9: SUP-010 has none on purpose
        if s["certificate_expiry"]:
            fields = {
                "Supplier": s["legal_name"],
                "Certificate type": "Quality management",
                "Product scope": s["category"],
                "Expiry date": s["certificate_expiry"],
            }
            scan = s["supplier_id"] in {"SUP-002", "SUP-004", "SUP-008"}
            allowed = clients[s["supplier_id"]]
            add("certificate", "Certificate of Conformity", fields, allowed, s["supplier_id"], scan)
    for n in ("001", "002", "003", "004", "008"):  # 5
        s = suppliers[f"SUP-{n}"]
        fields = {
            "Supplier": s["legal_name"],
            "Cover": "Product liability",
            "Limit": "USD 2,000,000",
            "Expiry date": "2027-12-31" if n != "004" else "2025-12-31",
        }
        add("insurance", "Insurance Certificate", fields, clients[f"SUP-{n}"], f"SUP-{n}")
    quoted: Counter = Counter()
    for row in data["purchase_transactions"]:  # 8, four per client
        if quoted[row["client_id"]] == 4:
            continue
        quoted[row["client_id"]] += 1
        fields = {
            "Supplier": suppliers[row["supplier_id"]]["legal_name"],
            "Quotation number": row["transaction_id"].replace("PT", "QT"),
            "Item": row["item"],
            "Quantity": str(row["quantity"]),
            "Unit price": f"USD {row['unit_price']}",
        }
        add("quotation", "Quotation", fields, [row["client_id"]], row["supplier_id"])
    for n, item, rating in (  # 4
        ("001", "Cooling water pump", "120 m3/h at 3 bar"),
        ("002", "Fuel injector nozzle", "Rated to 900 bar"),
        ("003", "Immersion suit", "Rated for 6 hours at 0 C"),
        ("008", "Globe valve DN50", "Rated to 16 bar"),
    ):
        fields = {
            "Supplier": suppliers[f"SUP-{n}"]["legal_name"],
            "Product": item,
            "Rating": rating,
        }
        add("datasheet", "Technical Datasheet", fields, clients[f"SUP-{n}"], f"SUP-{n}")
    for client in _SUBSCRIPTIONS:  # 4, two per client
        for title, rule in (
            ("Supplier Approval Policy", "A valid certificate is required before any order."),
            ("Bank Change Policy", "Bank changes need two people and a call to a known number."),
        ):
            add("policy", title, {"Company": client.title(), "Rule": rule}, [client])
    return documents


def as_scan(page):
    """A new PDF that holds only a picture of the page, so reading it needs OCR."""
    import pymupdf

    picture = page.get_pixmap(dpi=130, colorspace=pymupdf.csGRAY).tobytes("png")
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_image(page.rect, stream=picture)
    # The library gives the image a random name; fix it so files are reproducible.
    random_name = page.get_images()[0][7]
    for xref in range(1, pdf.xref_length()):
        source = pdf.xref_object(xref)
        if random_name in source:
            pdf.update_object(xref, source.replace(random_name, "Scan"))
    for xref in page.get_contents():
        stream = pdf.xref_stream(xref).replace(random_name.encode(), b"Scan")
        pdf.update_stream(xref, stream)
    return pdf


def _render(document: dict) -> bytes:
    import pymupdf

    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 90), document["title"], fontsize=20, fontname="hebo")
    page.insert_text((72, 112), "SYNTHETIC SAMPLE - NOT A REAL DOCUMENT", fontsize=9)
    for row, (label, value) in enumerate(document["expected_fields"].items()):
        page.insert_text((72, 160 + row * 26), f"{label}: {value}", fontsize=11)
    if document["scanned"]:
        pdf = as_scan(page)
    pdf.set_metadata({"title": f"{document['document_id']} {document['title']}"})
    return pdf.tobytes(garbage=4, deflate=True, no_new_id=True)


def write(folder: Path) -> None:
    (folder / "documents").mkdir(parents=True, exist_ok=True)
    manifest = build_documents()
    for document in manifest:
        content = _render(document)
        document["file"] = f"{document['document_id']}-{document['kind']}.pdf"
        document["sha256"] = hashlib.sha256(content).hexdigest()
        (folder / "documents" / document["file"]).write_bytes(content)
    for name, value in (("dataset", build_dataset()), ("documents", manifest)):
        text = json.dumps(value, indent=2) + "\n"
        (folder / f"{name}.json").write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    write(Path(sys.argv[1]))
