"""One complete journey for two fictional clients, over the public API only.

Registration -> JCDS approval -> Contact Card -> bank check -> RFQ -> quotations ->
comparison -> order -> approval -> supplier acknowledgement.

Each run registers a new fictional company, so it can be repeated.
"""

import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta

API = "http://127.0.0.1:8000/api/v1"
CLIENTS = {
    "northstar": {
        "staff": "nina.northstar",
        "finance": ("fay.northstar", "finn.northstar"),
        "approver": "petra.northstar",
        "price": "11.50",
    },
    "bluewake": {
        "staff": "ben.bluewake",
        "finance": ("gia.bluewake", "gus.bluewake"),
        "approver": "paul.bluewake",
        "price": "12.25",
    },
}
tokens: dict[str, str] = {}


def day(offset: int) -> str:
    return str(datetime.now(UTC).date() + timedelta(days=offset))


def send(method, path, user=None, client=None, body=None):
    headers = {"Content-Type": "application/json"}
    if user:
        if user not in tokens:
            tokens[user] = send("POST", "/demo/token", body={"user_id": user})["access_token"]
        headers["Authorization"] = f"Bearer {tokens[user]}"
    if client:
        headers["X-Client-ID"] = client
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(API + path, data, headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        exc.detail = json.load(exc)["error"]
        raise


def refused(status, *args, **kwargs) -> str:
    try:
        send(*args, **kwargs)
    except urllib.error.HTTPError as exc:
        if exc.code == status:
            return f"{exc.code}: {exc.detail['message']}"
        raise
    raise AssertionError(f"{args} should have been refused")


def wait(what, find):
    end = time.monotonic() + 30
    while time.monotonic() < end:
        if found := find():
            return found
        time.sleep(0.3)
    raise AssertionError(f"Timed out waiting for {what}")


def one(rows, **match):
    return next((r for r in rows if all(r[k] == v for k, v in match.items())), None)


def say(text):
    print(f"  {text}", flush=True)


def settle_duplicates(supplier_id):
    """Demo companies have similar names, so the verifier is asked about them."""
    asked = [
        p
        for p in send("GET", "/jcds/duplicates", "joan.jcds")
        if p["status"] == "PENDING" and supplier_id in p["pair_id"].split(":")
    ]
    for pair in asked:
        body = {
            "decision": "DIFFERENT_COMPANIES",
            "expected_version": pair["version"],
            "reason": "Separate demo companies with different registration numbers",
        }
        send(
            "POST",
            f"/jcds/duplicates/{pair['pair_id']}/decision",
            "joan.jcds",
            body=body,
        )
    if asked:
        say(f"joan.jcds answered {len(asked)} question(s) about similar company names")


def approve_request(request_id):
    path = f"/jcds/registration-requests/{request_id}/decision"
    received = wait(
        "JCDS to receive the request",
        lambda: one(
            send("GET", "/jcds/registration-requests", "joan.jcds"),
            request_id=request_id,
            status="SUBMITTED",
        ),
    )
    settle_duplicates(received["supplier_id"])
    body = {"action": "VERIFY", "expected_version": received["version"]}
    verified = send("POST", path, "joan.jcds", body=body)
    say("joan.jcds verified it")
    body = {"action": "APPROVE", "expected_version": verified["version"]}
    say(f"The verifier cannot approve: {refused(403, 'POST', path, 'joan.jcds', body=body)}")
    approved = send("POST", path, "arun.jcds", body=body)
    say(f"arun.jcds approved it as {approved['supplier_id']}")
    return approved["supplier_id"]


def request(client, body):
    staff = CLIENTS[client]["staff"]
    created = send("POST", "/registration-requests", staff, client, body)
    path = f"/registration-requests/{created['request_id']}/submit"
    send("POST", path, staff, client)
    say(f"{staff} sent {created['type'].lower()} request {created['request_id']}")
    supplier_id = approve_request(created["request_id"])
    wait(
        "the client to receive the decision",
        lambda: one(
            send("GET", "/registration-requests", staff, client),
            request_id=created["request_id"],
            status="APPROVED",
        ),
    )
    return supplier_id


def onboard(client, supplier_id):
    people = CLIENTS[client]
    staff, (maker, checker) = people["staff"], people["finance"]
    vessels = [v["vessel_id"] for v in send("GET", "/vessels", staff, client)]
    body = {
        "expected_version": 0,
        "contact": {
            "name": "Asha Demo",
            "email": f"asha.{client}@supplier.example",
            "phone": "",
        },
        "vessel_ids": vessels[:1],
    }
    send("PUT", f"/suppliers/{supplier_id}/contact-card", staff, client, body)
    say(f"{staff} saved the Contact Card for {vessels[0]}")
    body = {
        "expected_version": 1,
        "bank_code": "FICTSGHB",
        "account_reference": f"FICT-{uuid.uuid4().hex[:8].upper()}",
        "currency": "USD",
    }
    send("PUT", f"/suppliers/{supplier_id}/finance", maker, client, body)
    account = wait(
        "Accounting",
        lambda: one(
            send("GET", "/accounting/accounts", checker, client),
            supplier_id=supplier_id,
            status="PENDING",
        ),
    )
    path, body = (
        f"/accounting/accounts/{account['account_id']}/decision",
        {"decision": "VERIFY"},
    )
    refused(403, "POST", path, maker, client, body)
    send("POST", path, checker, client, body)
    ending = account["account_reference"][-4:]
    say(f"{maker} entered bank details, {checker} verified the account ending {ending}")
    row = wait(
        "every system to match",
        lambda: one(
            send("GET", "/sync/reconciliation", staff, client),
            supplier_id=supplier_id,
            result="IN_SYNC",
            card_version=2,
        ),
    )
    on_board = send("GET", f"/vessels/{vessels[0]}/suppliers", staff, client)
    assert one(on_board, supplier_id=supplier_id, status="ACTIVE")
    say(
        f"Version {row['card_version']} reached Procurement, Accounting and {vessels[0]} "
        "(vessel link simulated)"
    )
    return vessels[0]


def buy(client, supplier_id, vessel_id):
    people = CLIENTS[client]
    staff, portal = people["staff"], f"portal.{supplier_id.lower()}"
    suppliers = send("GET", "/suppliers", staff, client)
    rival = one([s for s in suppliers if vessel_id in s["vessel_ids"]], supplier_id="SUP-001")
    bidders = {portal: (people["price"], 5)}
    if rival and rival["eligibility"]["eligible"]:
        bidders["sam.supplier"] = ("14.00", 12)
    rfq = send(
        "POST",
        "/rfqs",
        staff,
        client,
        {
            "title": f"Mooring ropes for {vessel_id}",
            "vessel_id": vessel_id,
            "currency": "USD",
            "quote_due": day(7),
            "required_by": day(30),
            "budget": "4000.00",
            "lines": [{"item": "Mooring rope 40 mm", "quantity": "220", "unit": "M"}],
            "supplier_ids": [supplier_id] + (["SUP-001"] if len(bidders) > 1 else []),
        },
    )
    rfq_id = rfq["rfq_id"]
    say(f"{staff} sent {rfq_id} to {rfq['invited']} suppliers")
    for bidder, (price, days) in bidders.items():
        seen = wait(
            "the portal",
            lambda bidder=bidder: one(
                send("GET", "/portal/rfqs", bidder), client_id=client, rfq_id=rfq_id
            ),
        )
        assert "budget" not in json.dumps(seen)
        body = {
            "lines": [{"line_no": 1, "unit_price": price}],
            "lead_days": days,
            "warranty_months": 12,
            "valid_until": day(60),
        }
        sent = send("POST", f"/portal/rfqs/{client}/{rfq_id}/quotation", bidder, body=body)
        say(f"{bidder} quoted {sent['quotation']['total']} USD, {days} days")
    ranked = wait(
        "the quotations",
        lambda: (
            (q := send("GET", f"/rfqs/{rfq_id}", staff, client)["quotations"])
            and len(q) == len(bidders)
            and q
        ),
    )
    say("Ranking: " + ", ".join(f"{q['rank']}. {q['supplier_id']} {q['score']}" for q in ranked))
    assert ranked[0]["supplier_id"] == supplier_id

    body = {"quotation_id": ranked[0]["quotation_id"]}
    order = send("POST", "/purchase-orders", staff, client, body)
    path = f"/purchase-orders/{order['po_id']}/decision"
    say(f"{staff} created {order['po_id']} for {order['total']} USD")
    refused(403, "POST", path, staff, client, {"decision": "APPROVE"})
    send("POST", path, people["approver"], client, {"decision": "APPROVE"})
    say(f"{people['approver']} approved it (the buyer cannot)")
    wait(
        "the order in the portal",
        lambda: one(
            send("GET", "/portal/orders", portal),
            client_id=client,
            po_id=order["po_id"],
        ),
    )
    send("POST", f"/portal/orders/{client}/{order['po_id']}/acknowledge", portal)
    done = wait(
        "the acknowledgement",
        lambda: one(
            send("GET", "/purchase-orders", staff, client),
            po_id=order["po_id"],
            status="ACKNOWLEDGED",
        ),
    )
    say(f"{done['acknowledged_by']} acknowledged it")
    return done


def main() -> int:
    started = time.monotonic()
    code = uuid.uuid4().hex[:6].upper()
    print("1. Northstar registers a new supplier")
    details = {
        "legal_name": f"Demo Chandlers {code} (fictional)",
        "country": "Singapore",
        "category": "Deck stores",
        "tax_reference": f"TAX-{code}",
        "registration_number": f"REG-{code}",
        "certificate_expiry": day(365),
    }
    supplier_id = request("northstar", {"type": "NEW", "details": details})
    print("2. BlueWake subscribes to the same supplier")
    path = f"/suppliers/{supplier_id}"
    say(f"Before approval: {refused(404, 'GET', path, 'ben.bluewake', 'bluewake')}")
    request("bluewake", {"type": "SUBSCRIPTION", "supplier_id": supplier_id})
    orders = []
    for number, client in enumerate(CLIENTS, 3):
        print(f"{number}. {client}: onboard the supplier, then buy")
        orders.append(buy(client, supplier_id, onboard(client, supplier_id)))
    print("5. Separation")
    seen = send("GET", "/portal/orders", f"portal.{supplier_id.lower()}")
    assert sorted(o["client_id"] for o in seen) == sorted(CLIENTS)
    say("The supplier sees its orders from both clients in one portal")
    message = refused(403, "GET", "/purchase-orders", "ben.bluewake", "northstar")
    say(f"BlueWake staff asking for Northstar's orders: {message}")
    totals = {o["total"] for o in send("GET", "/purchase-orders", "ben.bluewake", "bluewake")}
    assert orders[0]["total"] not in totals
    say("Northstar's order does not appear in BlueWake's list")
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
