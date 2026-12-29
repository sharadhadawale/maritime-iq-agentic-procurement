"""P1 acceptance tests: the native ERP workflow, over HTTP and a real worker."""

import asyncio
import json
import uuid
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from conftest import wait_for

from app import projections
from app.databases import Databases
from app.demo_data import USERS
from app.messaging import Event
from app.procurement import rank_quotations
from app.security import issue_token
from app.tenancy import TenantContext

pytestmark = pytest.mark.integration
NORTH, BLUE = "northstar", "bluewake"
STAFF = {NORTH: "nina.northstar", BLUE: "ben.bluewake"}
FINANCE = {NORTH: ("fay.northstar", "finn.northstar"), BLUE: ("gia.bluewake", "gus.bluewake")}
APPROVER = {NORTH: "petra.northstar", BLUE: "paul.bluewake"}
VESSEL = {NORTH: "VSL-N1", BLUE: "VSL-B1"}


def day(offset: int) -> str:
    return str(datetime.now(UTC).date() + timedelta(days=offset))


class Erp:
    def __init__(self, api, live, worker):
        self.api, self.live, self.worker = api, live, worker

    def call(self, user, method, path, client=None, body=None, expect=None):
        if user in USERS:
            token = issue_token(self.live, user, USERS[user])
        else:
            token = self.api.post("/api/v1/demo/token", json={"user_id": user}).json()[
                "access_token"
            ]
        headers = {"Authorization": f"Bearer {token}"}
        if client:
            headers["X-Client-ID"] = client
        response = self.api.request(method, f"/api/v1{path}", headers=headers, json=body)
        if expect is None:
            assert response.is_success, (path, response.text)
        else:
            assert response.status_code == expect, (path, response.text)
        return response.json()

    def database(self, work):
        """Runs `await work(databases)`, for looking behind the API or simulating time passing."""

        async def run():
            databases = Databases(self.live)
            try:
                return await work(databases)
            finally:
                await databases.close()

        return asyncio.run(run())

    # --- Steps

    def submit(self, client=NORTH, **details):
        unique = uuid.uuid4().hex[:8].upper()
        details = {
            "legal_name": f"Supplier {unique} (fictional)",
            "country": "Singapore",
            "category": "Deck stores",
            "tax_reference": f"TAX-{unique}",
            "registration_number": f"REG-{unique}",
            "certificate_expiry": day(365),
        } | details
        body = {"type": "NEW", "details": details}
        request = self.call(STAFF[client], "POST", "/registration-requests", client, body)
        path = f"/registration-requests/{request['request_id']}/submit"
        return self.call(STAFF[client], "POST", path, client)

    def jcds_request(self, request_id, status="SUBMITTED"):
        def find():
            found = self.call("joan.jcds", "GET", "/jcds/registration-requests")
            return next(
                (r for r in found if (r["request_id"], r["status"]) == (request_id, status)), None
            )

        return wait_for(find)

    def decide(self, request, user, action, reason="", expect=None):
        path = f"/jcds/registration-requests/{request['request_id']}/decision"
        body = {"action": action, "expected_version": request["version"], "reason": reason}
        return self.call(user, "POST", path, body=body, expect=expect)

    def approve(self, request_id):
        received = self.jcds_request(request_id)
        self.settle_duplicates(received["supplier_id"])
        verified = self.decide(received, "joan.jcds", "VERIFY")
        return self.decide(verified, "arun.jcds", "APPROVE")

    def settle_duplicates(self, supplier_id, decision="DIFFERENT_COMPANIES"):
        """The random names in these tests may look alike by chance."""
        for pair in self.call("joan.jcds", "GET", "/jcds/duplicates"):
            if supplier_id in pair["pair_id"].split(":") and pair["status"] == "PENDING":
                body = {"decision": decision, "expected_version": pair["version"], "reason": "Test"}
                path = f"/jcds/duplicates/{pair['pair_id']}/decision"
                self.call("joan.jcds", "POST", path, body=body)

    def client_request(self, request_id, status, client=NORTH):
        def find():
            found = self.call(STAFF[client], "GET", "/registration-requests", client)
            return next(
                (r for r in found if (r["request_id"], r["status"]) == (request_id, status)), None
            )

        return wait_for(find)

    def register(self, client=NORTH, **details):
        request = self.submit(client, **details)
        supplier_id = self.approve(request["request_id"])["supplier_id"]
        self.client_request(request["request_id"], "APPROVED", client)
        return supplier_id

    def save_card(self, supplier_id, client=NORTH, version=0, vessels=None, expect=None, **contact):
        body = {
            "expected_version": version,
            "contact": {"name": "Asha Demo", "email": "asha@supplier.example"} | contact,
            "vessel_ids": [VESSEL[client]] if vessels is None else vessels,
        }
        path = f"/suppliers/{supplier_id}/contact-card"
        return self.call(STAFF[client], "PUT", path, client, body, expect)

    def enter_bank(self, supplier_id, client=NORTH, version=1, reference=None, expect=None):
        body = {
            "expected_version": version,
            "bank_code": "FICTSGHB",
            "account_reference": reference or f"FICT-{uuid.uuid4().hex[:8].upper()}",
            "currency": "USD",
        }
        path = f"/suppliers/{supplier_id}/finance"
        return self.call(FINANCE[client][0], "PUT", path, client, body, expect)

    def account(self, supplier_id, client=NORTH, status="PENDING"):
        def find():
            found = self.call(FINANCE[client][0], "GET", "/accounting/accounts", client)
            return next(
                (a for a in found if (a["supplier_id"], a["status"]) == (supplier_id, status)), None
            )

        return wait_for(find)

    def verify_bank(self, supplier_id, client=NORTH):
        account = self.account(supplier_id, client)
        path = f"/accounting/accounts/{account['account_id']}/decision"
        return self.call(FINANCE[client][1], "POST", path, client, {"decision": "VERIFY"})

    def onboard(self, client=NORTH, **details):
        supplier_id = self.register(client, **details)
        self.save_card(supplier_id, client)
        self.enter_bank(supplier_id, client)
        self.verify_bank(supplier_id, client)
        return supplier_id

    def reconciled(self, supplier_id, version, client=NORTH):
        def find():
            rows = self.call(STAFF[client], "GET", "/sync/reconciliation", client)
            row = next((r for r in rows if r["supplier_id"] == supplier_id), None)
            ok = row and (row["result"], row["card_version"]) == ("IN_SYNC", version)
            return row if ok else None

        return wait_for(find)

    def rfq(self, supplier_ids, client=NORTH, expect=None, **values):
        body = {
            "title": "Mooring ropes",
            "vessel_id": VESSEL[client],
            "currency": "USD",
            "quote_due": day(7),
            "required_by": day(30),
            "budget": "91827.36",
            "lines": [
                {"item": "Rope 40 mm", "quantity": "2.5", "unit": "M"},
                {"item": "Shackle", "quantity": "4", "unit": "EA"},
            ],
            "supplier_ids": supplier_ids,
        } | values
        return self.call(STAFF[client], "POST", "/rfqs", client, body, expect)

    def portal(self, supplier_id, kind, key, value, status):
        user = f"portal.{supplier_id.lower()}"

        def find():
            found = self.call(user, "GET", f"/portal/{kind}")
            return next((r for r in found if (r[key], r["status"]) == (value, status)), None)

        return wait_for(find)

    def quote(self, supplier_id, rfq_id, prices=("10.01", "20.00"), client=NORTH, expect=None, **v):
        body = {
            "lines": [{"line_no": n, "unit_price": p} for n, p in enumerate(prices, 1)],
            "lead_days": 5,
            "warranty_months": 12,
            "valid_until": day(60),
        } | v
        path = f"/portal/rfqs/{client}/{rfq_id}/quotation"
        return self.call(f"portal.{supplier_id.lower()}", "POST", path, body=body, expect=expect)

    def quotations(self, rfq_id, count, client=NORTH):
        def find():
            rfq = self.call(STAFF[client], "GET", f"/rfqs/{rfq_id}", client)
            return rfq["quotations"] if len(rfq["quotations"]) == count else None

        return wait_for(find)

    def order(self, quotation_id, client=NORTH, expect=None):
        body = {"quotation_id": quotation_id}
        return self.call(STAFF[client], "POST", "/purchase-orders", client, body, expect)

    def decide_order(self, po_id, decision="APPROVE", client=NORTH, user=None, expect=None):
        path = f"/purchase-orders/{po_id}/decision"
        user = user or APPROVER[client]
        return self.call(user, "POST", path, client, {"decision": decision}, expect)

    def supplier(self, supplier_id, client=NORTH):
        return self.call(STAFF[client], "GET", f"/suppliers/{supplier_id}", client)

    def quoted_rfq(self):
        supplier_id = self.onboard()
        rfq_id = self.rfq([supplier_id])["rfq_id"]
        self.portal(supplier_id, "rfqs", "rfq_id", rfq_id, "OPEN")
        self.quote(supplier_id, rfq_id)
        return supplier_id, rfq_id, self.quotations(rfq_id, 1)[0]["quotation_id"]


@pytest.fixture(scope="module")
def erp(api, live, worker):
    return Erp(api, live, worker)


# --- Registration and approval


def test_registration_is_approved_by_two_people_and_reaches_the_client(erp):
    request = erp.submit()
    received = erp.jcds_request(request["request_id"])
    assert received["supplier_state"] == "PENDING_VERIFICATION"
    erp.decide(received, "arun.jcds", "VERIFY", expect=403)  # The approver cannot verify.
    verified = erp.decide(received, "joan.jcds", "VERIFY")
    assert verified["supplier_state"] == "PENDING_APPROVAL"
    erp.decide(verified, "joan.jcds", "APPROVE", expect=403)
    erp.decide(received, "arun.jcds", "APPROVE", expect=409)  # An outdated version.
    approved = erp.decide(verified, "arun.jcds", "APPROVE")
    assert approved["supplier_state"] == "APPROVED"

    copy = erp.client_request(request["request_id"], "APPROVED")
    assert [h["status"] for h in copy["history"]] == ["DRAFT", "SUBMITTED", "APPROVED"]
    supplier = erp.supplier(approved["supplier_id"])
    assert supplier["state"] == "APPROVED"
    assert supplier["eligibility"]["reasons"] == ["FINANCE_UNVERIFIED"]


def test_rejected_registration_creates_no_supplier_for_the_client(erp):
    request = erp.submit()
    received = erp.jcds_request(request["request_id"])
    erp.decide(received, "joan.jcds", "REJECT", expect=422)  # A reason is needed.
    rejected = erp.decide(received, "joan.jcds", "REJECT", "Certificate cannot be confirmed")
    assert rejected["supplier_state"] == "REJECTED"
    copy = erp.client_request(request["request_id"], "REJECTED")
    assert copy["history"][-1]["note"] == "Certificate cannot be confirmed"
    path = f"/suppliers/{rejected['supplier_id']}"
    erp.call(STAFF[NORTH], "GET", path, NORTH, expect=404)
    erp.save_card(rejected["supplier_id"], expect=404)


def test_returned_request_can_be_corrected_and_sent_again(erp):
    request = erp.submit()
    erp.decide(erp.jcds_request(request["request_id"]), "joan.jcds", "RETURN", "Wrong country")
    returned = erp.client_request(request["request_id"], "RETURNED")
    path = f"/registration-requests/{request['request_id']}"
    body = {
        "expected_version": returned["version"],
        "details": returned["details"] | {"country": "Germany"},
    }
    erp.call(STAFF[NORTH], "PUT", path, NORTH, body)
    erp.call(STAFF[NORTH], "POST", f"{path}/submit", NORTH)
    approved = erp.approve(request["request_id"])
    assert approved["details"]["country"] == "Germany"
    erp.client_request(request["request_id"], "APPROVED")


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"tax_reference": None}, "incomplete_request"),
        ({"certificate_expiry": "2020-01-01"}, "certificate_expired"),
    ],
)
def test_incomplete_registration_cannot_be_submitted(erp, changes, code):
    details = {
        "legal_name": "Unfinished Co (fictional)",
        "country": "Germany",
        "category": "Paint",
        "tax_reference": "TAX-UNFINISHED",
        "registration_number": "REG-UNFINISHED",
        "certificate_expiry": day(100),
    } | changes
    details = {k: v for k, v in details.items() if v}
    request = erp.call(
        STAFF[NORTH], "POST", "/registration-requests", NORTH, {"type": "NEW", "details": details}
    )
    path = f"/registration-requests/{request['request_id']}/submit"
    assert erp.call(STAFF[NORTH], "POST", path, NORTH, expect=422)["error"]["code"] == code


def test_exact_duplicate_is_linked_to_the_existing_supplier(erp):
    tax = f"SG-{uuid.uuid4().hex[:8]}"
    first = erp.register(NORTH, tax_reference=tax)
    # The same number, written differently, from the other client.
    second = erp.submit(BLUE, tax_reference=tax.upper().replace("-", " "))
    received = erp.jcds_request(second["request_id"])
    assert received["matched_supplier_id"] == first
    assert erp.approve(second["request_id"])["supplier_id"] == first
    erp.client_request(second["request_id"], "APPROVED", BLUE)
    assert erp.supplier(first, BLUE)["state"] == "APPROVED"


def test_abandoned_request_does_not_block_the_company(erp):
    tax = f"DE-{uuid.uuid4().hex[:8]}"
    request = erp.submit(NORTH, tax_reference=tax)
    erp.decide(erp.jcds_request(request["request_id"]), "joan.jcds", "RETURN", "Please correct")
    erp.client_request(request["request_id"], "RETURNED")
    path = f"/registration-requests/{request['request_id']}/withdraw"
    erp.call(STAFF[NORTH], "POST", path, NORTH)
    assert erp.register(BLUE, tax_reference=tax)


def test_subscription_adds_an_approved_supplier_to_another_client(erp):
    supplier_id = erp.register(NORTH)
    erp.call(STAFF[BLUE], "GET", f"/suppliers/{supplier_id}", BLUE, expect=404)
    body = {"type": "SUBSCRIPTION", "supplier_id": supplier_id}
    request = erp.call(STAFF[BLUE], "POST", "/registration-requests", BLUE, body)
    path = f"/registration-requests/{request['request_id']}/submit"
    erp.call(STAFF[BLUE], "POST", path, BLUE)
    erp.approve(request["request_id"])
    erp.client_request(request["request_id"], "APPROVED", BLUE)
    assert erp.supplier(supplier_id, BLUE)["state"] == "APPROVED"


def renew(erp, supplier_id, **details):
    current = erp.supplier(supplier_id)
    assert current
    body = {"type": "RENEWAL", "supplier_id": supplier_id, "details": details}
    request = erp.call(STAFF[NORTH], "POST", "/registration-requests", NORTH, body)
    path = f"/registration-requests/{request['request_id']}/submit"
    erp.call(STAFF[NORTH], "POST", path, NORTH)
    return request["request_id"]


def test_renewal_keeps_the_approved_profile_until_it_is_approved(erp):
    supplier_id = erp.onboard()
    # A rejected renewal changes nothing.
    rejected = renew(erp, supplier_id, legal_name="Wrong Name (fictional)")
    request = erp.jcds_request(rejected)
    assert erp.supplier(supplier_id)["eligibility"]["eligible"]
    erp.decide(request, "joan.jcds", "REJECT", "Name does not match")
    erp.client_request(rejected, "REJECTED")
    after = erp.supplier(supplier_id)
    assert after["eligibility"]["eligible"] and after["legal_name"] != "Wrong Name (fictional)"

    # An approved one also reaches the SQL supplier master.
    approved = renew(
        erp, supplier_id, legal_name="Renewed Name (fictional)", certificate_expiry=day(900)
    )
    erp.approve(approved)
    erp.client_request(approved, "APPROVED")
    assert erp.supplier(supplier_id)["certificate_expiry"] == day(900)
    wait_for(
        lambda: (
            erp.account(supplier_id, status="VERIFIED")["legal_name"] == "Renewed Name (fictional)"
        )
    )


# --- Contact card first, then SQL Server


def sql_supplier(erp, supplier_id, client=NORTH):
    query = "SELECT * FROM procurement.supplier_master WHERE jcds_supplier_id = ?"
    rows = erp.database(lambda db: db.sql(TenantContext(client), query, (supplier_id,)))
    return rows[0] if rows else None


def test_card_is_saved_in_mongodb_before_sql_has_a_supplier(erp):
    supplier_id = erp.register()
    assert sql_supplier(erp, supplier_id) is None  # Approval alone creates nothing.
    erp.enter_bank(supplier_id, version=1, expect=409)  # Nor can the bank come first.
    erp.worker.stop()
    try:
        assert erp.save_card(supplier_id)["version"] == 1
        assert sql_supplier(erp, supplier_id) is None
        events = erp.call(STAFF[NORTH], "GET", "/sync/events?status=PENDING", NORTH)
        assert [e["event_type"] for e in events if e["aggregate_id"] == supplier_id] == [
            "contact_card.saved"
        ]
    finally:
        erp.worker.start()
    # The intent survived the interruption.
    erp.reconciled(supplier_id, 1)
    master = sql_supplier(erp, supplier_id)
    assert master["jcds_supplier_id"] == supplier_id
    assert (master["source_version"], master["contact_name"]) == (1, "Asha Demo")
    assert isinstance(master["supplier_key"], int)


def test_card_versions_and_history(erp):
    supplier_id = erp.register()
    erp.save_card(supplier_id)
    erp.save_card(supplier_id, version=1, name="Bo Demo")
    erp.save_card(supplier_id, version=1, name="Late Demo", expect=409)
    history = erp.call(STAFF[NORTH], "GET", f"/suppliers/{supplier_id}/contact-card/history", NORTH)
    assert [(h["version"], h["contact"]["name"]) for h in history] == [
        (2, "Bo Demo"),
        (1, "Asha Demo"),
    ]
    erp.save_card(supplier_id, version=2, vessels=["VSL-B1"], expect=422)  # Not our vessel.


def test_each_client_has_its_own_card_and_sql_key_for_one_supplier(erp):
    tax = f"SG-{uuid.uuid4().hex[:8]}"
    supplier_id = erp.onboard(NORTH, tax_reference=tax)
    assert erp.onboard(BLUE, tax_reference=tax) == supplier_id
    erp.save_card(supplier_id, BLUE, version=2, name="Blue Contact")
    erp.reconciled(supplier_id, 3, BLUE)
    assert sql_supplier(erp, supplier_id, NORTH)["contact_name"] == "Asha Demo"
    assert sql_supplier(erp, supplier_id, BLUE)["contact_name"] == "Blue Contact"


# --- Bank details


def test_unverified_bank_details_never_become_a_payment_destination(erp):
    supplier_id = erp.register()
    erp.save_card(supplier_id)
    erp.enter_bank(supplier_id, reference="REAL-12345678", expect=422)  # Synthetic only.
    card = erp.enter_bank(supplier_id, reference="FICT-SECRET1234")
    assert card["finance"]["account_reference"] == "••••1234"
    account = erp.account(supplier_id)
    assert not account["approved_for_payment"]
    erp.rfq([supplier_id], expect=409)  # And purchasing waits for it.

    path = f"/accounting/accounts/{account['account_id']}/decision"
    body = {"decision": "VERIFY"}
    erp.call(FINANCE[NORTH][0], "POST", path, NORTH, body, expect=403)  # Who entered it.
    erp.call(STAFF[NORTH], "POST", path, NORTH, body, expect=403)  # Not finance.

    async def bypass(db):
        await db.sql_transaction(
            TenantContext(NORTH),
            lambda sql: sql.run(
                "INSERT INTO accounting.supplier_payment_account (supplier_key, account_id, "
                "approved_by) SELECT supplier_key, account_id, 'x' FROM accounting.bank_account "
                "WHERE account_id = ?",
                account["account_id"],
            ),
        )

    with pytest.raises(Exception, match="fk_payment_verified_account"):
        erp.database(bypass)
    assert erp.verify_bank(supplier_id)["approved_for_payment"]
    assert erp.supplier(supplier_id)["eligibility"]["eligible"]


def test_new_bank_details_do_not_replace_the_approved_account(erp):
    supplier_id = erp.onboard()
    first = erp.account(supplier_id, status="VERIFIED")
    erp.enter_bank(supplier_id, version=2)
    second = erp.account(supplier_id)
    assert not second["approved_for_payment"]
    assert erp.account(supplier_id, status="VERIFIED") == first
    assert erp.verify_bank(supplier_id)["approved_for_payment"]
    found = erp.call(FINANCE[NORTH][0], "GET", "/accounting/accounts", NORTH)
    approved = [
        a["account_id"]
        for a in found
        if a["supplier_id"] == supplier_id and a["approved_for_payment"]
    ]
    assert approved == [second["account_id"]]


# --- Client isolation


def test_another_clients_records_cannot_be_reached(erp):
    supplier_id, rfq_id, quotation_id = erp.quoted_rfq()
    po_id = erp.order(quotation_id)["po_id"]
    staff = STAFF[BLUE]
    erp.call(staff, "GET", f"/suppliers/{supplier_id}", NORTH, expect=403)  # The client header.
    erp.call(staff, "GET", f"/suppliers/{supplier_id}/contact-card", BLUE, expect=404)
    erp.save_card(supplier_id, BLUE, expect=404)
    # Numbers can repeat between clients, so the content is compared.
    for path in ("/rfqs", "/purchase-orders", "/registration-requests", "/sync/events?limit=100"):
        own = {json.dumps(r, sort_keys=True) for r in erp.call(staff, "GET", path, BLUE)}
        other = {json.dumps(r, sort_keys=True) for r in erp.call(STAFF[NORTH], "GET", path, NORTH)}
        assert other and not own & other
    account = erp.account(supplier_id, status="VERIFIED")
    assert supplier_id not in {
        a["supplier_id"] for a in erp.call(FINANCE[BLUE][0], "GET", "/accounting/accounts", BLUE)
    }
    assert account["supplier_id"] == supplier_id
    assert po_id


# --- Messages


def event_for(erp, supplier_id, version, **changes):
    values = {
        "event_id": uuid.uuid4(),
        "event_type": "contact_card.saved",
        "client_id": NORTH,
        "aggregate_id": supplier_id,
        "aggregate_version": version,
        "occurred_at": datetime.now(UTC),
        "correlation_id": f"test-{uuid.uuid4().hex[:8]}",
    }
    return Event(**(values | changes))


def projections_done(erp, supplier_id):
    query = "SELECT COUNT(*) AS n FROM procurement.audit_log WHERE entity = ? AND action = ?"
    args = (supplier_id, "SUPPLIER_PROJECTED")
    return erp.database(lambda db: db.sql(TenantContext(NORTH), query, args))[0]["n"]


def test_duplicate_events_have_one_effect(erp):
    supplier_id = erp.register()
    erp.save_card(supplier_id)
    erp.reconciled(supplier_id, 1)
    event = event_for(erp, supplier_id, 1)
    asyncio.run(erp.worker.send(event, event, event))

    def handled():
        async def count(db):
            registry = db.registry(TenantContext(NORTH))
            return await registry.outbox.count_documents(
                {"correlation_id": event.correlation_id, "event_type": "vessel.sync_requested"}
            )

        return erp.database(count) == 3

    wait_for(handled)  # All three were processed...
    assert projections_done(erp, supplier_id) == 1  # ...and only the original changed anything.
    accounts = erp.call(FINANCE[NORTH][0], "GET", "/accounting/accounts", NORTH)
    assert not [a for a in accounts if a["supplier_id"] == supplier_id]


def test_late_events_do_not_bring_back_old_data(erp):
    supplier_id = erp.register()
    erp.save_card(supplier_id, name="Old Demo")
    erp.save_card(supplier_id, version=1, name="New Demo")
    erp.reconciled(supplier_id, 2)

    async def replay_old(db):
        tenant = TenantContext(NORTH)
        registry = db.registry(tenant)
        old = await registry.contact_card_history.find_one({"_id": f"{supplier_id}:1"})
        profile = await registry.suppliers.find_one({"_id": supplier_id})
        card = old | {"_id": supplier_id}
        return [
            await db.sql_transaction(tenant, lambda sql, p=project: p(sql, card, profile))
            for project in (projections.project_procurement, projections.project_accounting)
        ]

    assert erp.database(replay_old) == [False, False]
    master = sql_supplier(erp, supplier_id)
    assert (master["source_version"], master["contact_name"]) == (2, "New Demo")


def test_accounting_failure_is_retried_without_repeating_procurement(erp, monkeypatch):
    supplier_id = erp.register()
    real, calls = projections.project_accounting, []

    def fails_once(sql, card, profile):
        if card["_id"] == supplier_id:
            calls.append(1)
            if len(calls) == 1:
                raise ConnectionError
        return real(sql, card, profile)

    monkeypatch.setattr(projections, "project_accounting", fails_once)
    erp.save_card(supplier_id)
    erp.reconciled(supplier_id, 1)
    assert len(calls) == 2
    assert projections_done(erp, supplier_id) == 1


def test_lasting_accounting_failure_is_visible_and_can_be_replayed(erp, monkeypatch):
    supplier_id = erp.register()
    real = projections.project_accounting

    def always_fails(sql, card, profile):
        if card["_id"] == supplier_id:
            raise ConnectionError
        return real(sql, card, profile)

    monkeypatch.setattr(projections, "project_accounting", always_fails)
    erp.save_card(supplier_id)

    def failed():
        found = erp.call(STAFF[NORTH], "GET", "/sync/events?status=FAILED", NORTH)
        return next((e for e in found if e["aggregate_id"] == supplier_id), None)

    event = wait_for(failed)
    assert (event["attempts"], event["error"]) == (3, "ConnectionError")
    receipts = {
        r["target"]: r
        for r in erp.call(STAFF[NORTH], "GET", "/sync/receipts", NORTH)
        if r["supplier_id"] == supplier_id
    }
    assert receipts["PROCUREMENT"]["version"] == 1
    assert receipts["ACCOUNTING"]["version"] == 0
    assert receipts["ACCOUNTING"]["last_error"] == "ConnectionError"
    rows = erp.call(STAFF[NORTH], "GET", "/sync/reconciliation", NORTH)
    row = next(r for r in rows if r["supplier_id"] == supplier_id)
    assert (row["result"], row["accounting_version"]) == ("BEHIND", None)
    # The vessel waits for both receipts.
    deliveries = erp.call(STAFF[NORTH], "GET", "/vessel-deliveries", NORTH)
    assert supplier_id not in {d["supplier_id"] for d in deliveries}

    monkeypatch.setattr(projections, "project_accounting", real)
    path = f"/sync/events/registry/{event['event_id']}/replay"
    erp.call(APPROVER[NORTH], "POST", path, NORTH, expect=403)  # Needs the right role...
    erp.call(STAFF[BLUE], "POST", path, BLUE, expect=409)  # ...at the right client.
    erp.call(STAFF[NORTH], "POST", path, NORTH)
    erp.reconciled(supplier_id, 1)


def test_reconciliation_repairs_a_supplier_whose_event_was_lost(erp):
    supplier_id = erp.register()
    erp.worker.stop()
    try:
        erp.save_card(supplier_id)

        async def lose(db):
            outbox = db.registry(TenantContext(NORTH)).outbox
            await outbox.update_many(
                {"aggregate_id": supplier_id, "status": "PENDING"},
                {"$set": {"status": "PROCESSED"}},
            )

        erp.database(lose)
    finally:
        erp.worker.start()
    assert erp.call(STAFF[NORTH], "POST", "/sync/reconciliation", NORTH)["requested"] >= 1
    erp.reconciled(supplier_id, 1)


# --- Vessels (simulated adapter)


def on_board(erp, vessel_id, supplier_id):
    found = erp.call(STAFF[NORTH], "GET", f"/vessels/{vessel_id}/suppliers", NORTH)
    return next((s for s in found if s["supplier_id"] == supplier_id), None)


def test_offline_vessel_gets_the_newest_card_when_it_returns(erp):
    supplier_id = erp.register()
    path = "/vessels/VSL-N2/connectivity"
    erp.call(STAFF[NORTH], "POST", path, NORTH, {"online": False})
    try:
        erp.save_card(supplier_id, vessels=["VSL-N1", "VSL-N2"])

        def waiting():
            found = erp.call(STAFF[NORTH], "GET", "/vessel-deliveries", NORTH)
            mine = {d["vessel_id"]: d for d in found if d["supplier_id"] == supplier_id}
            ready = mine.get("VSL-N2", {}).get("attempts", 0) >= 2
            return mine if ready and mine["VSL-N1"]["status"] == "DELIVERED" else None

        assert wait_for(waiting)["VSL-N2"]["status"] == "OFFLINE"
        assert on_board(erp, "VSL-N1", supplier_id)["status"] == "ACTIVE"
        assert on_board(erp, "VSL-N2", supplier_id) is None
        erp.save_card(supplier_id, version=1, vessels=["VSL-N1", "VSL-N2"], name="Newest Demo")
    finally:
        erp.call(STAFF[NORTH], "POST", path, NORTH, {"online": True})
    erp.reconciled(supplier_id, 2)
    assert on_board(erp, "VSL-N2", supplier_id)["contact"]["name"] == "Newest Demo"


def test_vessel_holds_no_bank_details_and_follows_the_assignment(erp):
    supplier_id = erp.onboard()
    erp.reconciled(supplier_id, 2)

    async def stored(db):
        registry = db.registry(TenantContext(NORTH))
        query = {"supplier_id": supplier_id}
        found = [d async for d in registry.vessel_store.find(query)]
        return found + [d async for d in registry.vessel_deliveries.find(query)]

    text = json.dumps(erp.database(stored), default=str)
    assert supplier_id in text and "FICT" not in text and "finance" not in text
    erp.save_card(supplier_id, version=2, vessels=["VSL-N2"])
    erp.reconciled(supplier_id, 3)
    assert on_board(erp, "VSL-N1", supplier_id)["status"] == "WITHDRAWN"
    assert on_board(erp, "VSL-N2", supplier_id)["status"] == "ACTIVE"
    erp.rfq([supplier_id], expect=409)  # No longer assigned to VSL-N1.


# --- RFQ to acknowledged order


def test_full_rfq_to_order_workflow(erp):
    cheap, fast = erp.onboard(), erp.onboard()
    rfq = erp.rfq([cheap, fast])
    rfq_id = rfq["rfq_id"]
    assert rfq["budget"] == "91827.36"
    for supplier_id in (cheap, fast):
        erp.portal(supplier_id, "rfqs", "rfq_id", rfq_id, "OPEN")
    erp.quote(cheap, rfq_id, ("12.00", "25.00"))
    revised = erp.quote(cheap, rfq_id, ("10.01", "20.00"), lead_days=20)
    # 2.5 x 10.01 = 25.025, rounded half up to 25.03, plus 4 x 20.00.
    assert (revised["quotation"]["revision"], revised["quotation"]["total"]) == (2, "105.03")
    erp.quote(fast, rfq_id, ("20.00", "40.00"), lead_days=2)
    erp.quote(fast, rfq_id, ("20.00",), expect=422)  # Every line needs a price.

    def both():
        ranked = erp.quotations(rfq_id, 2)
        by = {q["supplier_id"]: q for q in ranked}
        return ranked if by[cheap]["revision"] == 2 else None

    ranked = wait_for(both)
    assert [q["rank"] for q in ranked] == [1, 2]
    best = next(q for q in ranked if q["supplier_id"] == cheap)
    assert best["total"] == "105.03"

    erp.call(APPROVER[NORTH], "POST", "/purchase-orders", NORTH, {"quotation_id": "x"}, expect=403)
    order = erp.order(best["quotation_id"])
    assert (order["status"], order["total"]) == ("PENDING_APPROVAL", "105.03")
    assert sum(Decimal(ln["line_total"]) for ln in order["lines"]) == Decimal("105.03")
    erp.order(best["quotation_id"], expect=409)  # One live order per RFQ.
    erp.decide_order(order["po_id"], user=STAFF[NORTH], expect=403)
    assert erp.decide_order(order["po_id"])["status"] == "ISSUED"

    erp.portal(cheap, "orders", "po_id", order["po_id"], "ISSUED")
    path = f"/portal/orders/{NORTH}/{order['po_id']}/acknowledge"
    erp.call(f"portal.{fast.lower()}", "POST", path, expect=404)
    erp.call(f"portal.{cheap.lower()}", "POST", path)
    erp.call(f"portal.{cheap.lower()}", "POST", path, expect=409)

    def acknowledged():
        found = erp.call(STAFF[NORTH], "GET", f"/purchase-orders/{order['po_id']}", NORTH)
        return found if found["status"] == "ACKNOWLEDGED" else None

    done = wait_for(acknowledged)
    assert done["acknowledged_by"] == f"portal.{cheap.lower()}"
    # The other supplier learns that it is closed, and nothing about who won.
    closed = erp.portal(fast, "rfqs", "rfq_id", rfq_id, "CLOSED")
    assert cheap not in json.dumps(closed)
    erp.quote(fast, rfq_id, expect=409)


def test_rejected_order_reopens_the_rfq(erp):
    supplier_id, rfq_id, quotation_id = erp.quoted_rfq()
    po_id = erp.order(quotation_id)["po_id"]
    assert erp.decide_order(po_id, "REJECT")["status"] == "REJECTED"
    erp.decide_order(po_id, expect=409)
    assert erp.call(STAFF[NORTH], "GET", f"/rfqs/{rfq_id}", NORTH)["status"] == "OPEN"
    assert erp.order(quotation_id)["po_id"] != po_id


def test_expired_quotation_cannot_become_an_order(erp):
    _, _, quotation_id = erp.quoted_rfq()

    def expire(value):
        query = "UPDATE procurement.quotation SET valid_until = ? WHERE quotation_id = ?"

        async def work(db):
            await db.sql_transaction(
                TenantContext(NORTH), lambda sql: sql.run(query, value, quotation_id)
            )

        erp.database(work)

    expire(date(2026, 1, 1))
    assert erp.order(quotation_id, expect=409)["error"]["code"] == "quotation_expired"
    expire(datetime.now(UTC).date())
    po_id = erp.order(quotation_id)["po_id"]
    expire(date(2026, 1, 1))
    assert erp.decide_order(po_id, expect=409)["error"]["code"] == "quotation_expired"


def test_ranking_is_repeatable_and_breaks_ties_by_price_then_number():
    def quote(number, total, lead, warranty):
        return {
            "quotation_id": f"Q{number}",
            "total": Decimal(total),
            "lead_days": lead,
            "warranty_months": warranty,
        }

    quotes = [quote(2, "100", 9, 12), quote(1, "100", 9, 12), quote(3, "200", 4, 0)]
    ranked = rank_quotations(quotes)
    assert [(q["quotation_id"], q["rank"], q["score"]) for q in ranked] == [
        ("Q1", 1, Decimal("85.00")),  # 60 + 30 x 5/10 + 10
        ("Q2", 2, Decimal("85.00")),
        ("Q3", 3, Decimal("60.00")),  # 30 + 30 + 0
    ]
    assert rank_quotations(quotes[::-1]) == ranked
    assert rank_quotations([]) == []


# --- Supplier Portal isolation


def test_portal_shows_a_supplier_only_its_own_business(erp):
    first, second = erp.onboard(), erp.onboard()
    shared = erp.rfq([first, second], title="Shared RFQ")["rfq_id"]
    private = erp.rfq([second], title="Private RFQ")["rfq_id"]
    erp.portal(first, "rfqs", "rfq_id", shared, "OPEN")
    erp.portal(second, "rfqs", "rfq_id", private, "OPEN")
    erp.quote(second, shared, ("7.77", "8.88"))
    erp.quotations(shared, 1)

    seen = erp.call(f"portal.{first.lower()}", "GET", "/portal/rfqs")
    text = json.dumps(seen)
    assert [r["rfq_id"] for r in seen] == [shared]
    assert "7.77" not in text and second not in text and "91827" not in text
    assert "budget" not in text
    erp.quote(first, private, expect=404)  # Not invited.
    # First is not subscribed to BlueWake.
    user = f"portal.{first.lower()}"
    erp.call(user, "GET", f"/portal/rfqs?client_id={BLUE}", expect=403)
    erp.call(user, "GET", "/suppliers", NORTH, expect=403)  # And has no client screens.

    async def copies(db):
        return [r async for r in db.jcds.portal_rfqs.find({"rfq_id": shared})]

    stored = json.dumps(erp.database(copies), default=str)
    assert "budget" not in stored and "91827" not in stored


# --- Expired and blacklisted suppliers


def set_certificate(erp, supplier_id, value):
    async def work(db):
        await db.jcds.suppliers.update_one(
            {"_id": supplier_id}, {"$set": {"certificate_expiry": value}}
        )

    erp.database(work)


def test_expired_supplier_is_blocked_until_renewed(erp):
    supplier_id, rfq_id, quotation_id = erp.quoted_rfq()
    issued = erp.order(quotation_id)["po_id"]
    erp.decide_order(issued)
    erp.portal(supplier_id, "orders", "po_id", issued, "ISSUED")
    set_certificate(erp, supplier_id, day(-1))
    state = erp.supplier(supplier_id)
    assert (state["state"], state["eligibility"]["reasons"]) == ("EXPIRED", ["CERTIFICATE_EXPIRED"])
    erp.rfq([supplier_id], expect=409)
    # An order placed before the certificate expired still stands.
    path = f"/portal/orders/{NORTH}/{issued}/acknowledge"
    erp.call(f"portal.{supplier_id.lower()}", "POST", path)
    renewal = renew(erp, supplier_id, certificate_expiry=day(500))
    erp.approve(renewal)
    erp.client_request(renewal, "APPROVED")
    assert erp.supplier(supplier_id)["state"] == "APPROVED"
    assert erp.rfq([supplier_id])["status"] == "OPEN"


def test_blacklisting_stops_every_later_step(erp):
    supplier_id, rfq_id, quotation_id = erp.quoted_rfq()
    po_id = erp.order(quotation_id)["po_id"]
    erp.reconciled(supplier_id, 2)
    path = f"/jcds/suppliers/{supplier_id}"
    reason = {"reason": "Failed inspection"}
    erp.call("joan.jcds", "POST", f"{path}/blacklist", body=reason, expect=403)
    erp.call("arun.jcds", "POST", f"{path}/blacklist", body=reason)

    assert erp.supplier(supplier_id)["eligibility"]["reasons"] == ["BLACKLISTED"]
    assert erp.decide_order(po_id, expect=409)["error"]["code"] == "supplier_not_eligible"
    erp.rfq([supplier_id], expect=409)
    erp.save_card(supplier_id, version=2, expect=409)
    wait_for(lambda: on_board(erp, "VSL-N1", supplier_id)["status"] == "SUSPENDED")

    # A renewal cannot be used to lift it.
    request_id = renew(erp, supplier_id, certificate_expiry=day(900))
    verified = erp.decide(erp.jcds_request(request_id), "joan.jcds", "VERIFY")
    refused = erp.decide(verified, "arun.jcds", "APPROVE", expect=409)
    assert refused["error"]["code"] == "supplier_not_approved"
    assert erp.supplier(supplier_id)["state"] == "BLACKLISTED"

    erp.call("arun.jcds", "POST", f"{path}/reinstate", body={"reason": "Passed again"})
    assert erp.decide_order(po_id)["status"] == "ISSUED"


def test_every_event_is_accounted_for(erp):
    """Runs last: apart from the failures above, nothing is stuck."""

    def settled():
        statuses = Counter()
        for client in (NORTH, BLUE):
            for status in ("PENDING", "PUBLISHED", "RETRYING"):
                path = f"/sync/events?status={status}&limit=100"
                statuses[status] += len(erp.call(STAFF[client], "GET", path, client))
        return not sum(statuses.values())

    wait_for(settled)
    failed = [
        e
        for client in (NORTH, BLUE)
        for e in erp.call(STAFF[client], "GET", "/sync/events?status=FAILED", client)
    ]
    assert failed == []
