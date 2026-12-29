"""The central Supplier Portal, on the JCDS side.

Suppliers read and write JCDS copies only. The worker carries RFQs and orders in,
and quotations and acknowledgements out.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from app.databases import Databases, Sql, mongo_transaction
from app.demo_data import CLIENTS
from app.dependencies import Db, Limit, OwnSupplier, SupplierUser
from app.eligibility import supplier_state, today
from app.errors import AppError
from app.messaging import Event
from app.outbox import add_audit, add_event, add_sql_audit, now
from app.procurement import Line, Money, OrderLine, Requirement, line_total
from app.projections import supplier_key
from app.tenancy import TenantContext

router = APIRouter(prefix="/api/v1/portal", tags=["supplier portal"])


class PortalClient(BaseModel):
    id: str
    name: str


class PriceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line_no: int
    unit_price: Money


class QuotationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lines: list[PriceIn] = Field(min_length=1, max_length=20)
    lead_days: int = Field(ge=0, le=365)
    warranty_months: int = Field(ge=0, le=120)
    valid_until: date


class PortalQuotation(BaseModel):
    revision: int
    lines: list[PriceIn]
    lead_days: int
    warranty_months: int
    valid_until: date
    total: Decimal


class PortalRfq(BaseModel):
    client_id: str
    rfq_id: str
    title: str
    vessel_name: str
    currency: str
    quote_due: date
    required_by: date
    status: str
    lines: list[Line]
    delivery_terms: str | None = None
    requirements: list[Requirement] = []
    quotation: PortalQuotation | None = None


class PortalOrder(BaseModel):
    client_id: str
    po_id: str
    rfq_id: str
    vessel_name: str
    currency: str
    total: Decimal
    status: str
    lines: list[OrderLine]


class PortalTransaction(BaseModel):
    transaction_id: str
    client_id: str
    kind: str
    issued_on: date
    item: str
    quantity: int


ClientFilter = Annotated[str | None, Query(max_length=31)]


async def _clients(db: Databases, supplier_id: str, client_id: str | None = None) -> list[str]:
    subscriptions = db.jcds.supplier_subscriptions.find({"supplier_id": supplier_id})
    allowed = {s["client_id"] async for s in subscriptions} & set(CLIENTS)
    if client_id is None:
        return sorted(allowed)
    if client_id not in allowed:
        raise AppError(403, "client_not_authorized", "You do not have access to this client.")
    return [client_id]


def _plain(value: Any) -> Any:
    """MongoDB has no plain date, and Decimal is kept as text to stay exact."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, Decimal) or (isinstance(value, date) and not isinstance(value, datetime)):
        return str(value)
    return value


@router.get("/clients")
async def portal_clients(supplier_id: OwnSupplier, db: Db) -> list[PortalClient]:
    return [PortalClient(id=c, name=CLIENTS[c]) for c in await _clients(db, supplier_id)]


@router.get("/transactions")
async def list_portal_transactions(
    supplier_id: OwnSupplier, db: Db, client_id: ClientFilter = None, limit: Limit = 20
) -> list[PortalTransaction]:
    """Purchase history from before the portal."""
    allowed = await _clients(db, supplier_id, client_id)
    cursor = (
        db.jcds.portal_transactions.find(
            {"supplier_id": supplier_id, "client_id": {"$in": allowed}}
        )
        .sort([("issued_on", -1), ("_id", 1)])
        .limit(limit)
    )
    return [PortalTransaction(transaction_id=d.pop("_id"), **d) async for d in cursor]


@router.get("/rfqs")
async def list_portal_rfqs(
    supplier_id: OwnSupplier, db: Db, client_id: ClientFilter = None
) -> list[PortalRfq]:
    query = {
        "supplier_id": supplier_id,
        "client_id": {"$in": await _clients(db, supplier_id, client_id)},
    }
    found = db.jcds.portal_rfqs.find(query).sort("rfq_id", -1).limit(200)
    return [PortalRfq(**r) async for r in found]


@router.get("/orders")
async def list_portal_orders(
    supplier_id: OwnSupplier, db: Db, client_id: ClientFilter = None
) -> list[PortalOrder]:
    query = {
        "supplier_id": supplier_id,
        "client_id": {"$in": await _clients(db, supplier_id, client_id)},
    }
    found = db.jcds.portal_orders.find(query).sort("po_id", -1).limit(200)
    return [PortalOrder(**o) async for o in found]


@router.post("/rfqs/{client_id}/{rfq_id}/quotation")
async def submit_quotation(
    client_id: str,
    rfq_id: str,
    body: QuotationIn,
    user: SupplierUser,
    supplier_id: OwnSupplier,
    db: Db,
) -> PortalRfq:
    """Submits a quotation, or a new revision while the RFQ is open."""
    await _clients(db, supplier_id, client_id)
    jcds, key = db.jcds, f"{client_id}:{rfq_id}:{supplier_id}"
    if body.valid_until < today():
        raise AppError(422, "invalid_dates", "The quotation must still be valid today.")

    async def work(session):
        rfq = await jcds.portal_rfqs.find_one({"_id": key}, session=session)
        if not rfq:
            raise AppError(404, "rfq_not_found", "RFQ not found.")
        if rfq["status"] != "OPEN" or date.fromisoformat(rfq["quote_due"]) < today():
            raise AppError(409, "rfq_closed", "This RFQ no longer accepts quotations.")
        supplier = await jcds.suppliers.find_one({"_id": supplier_id}, session=session)
        state = supplier_state(supplier, today())
        if state != "APPROVED":
            raise AppError(
                409, "supplier_not_approved", f"Your company's status is {state.lower()}."
            )
        prices = {p.line_no: p.unit_price for p in body.lines}
        if len(prices) != len(body.lines) or set(prices) != {ln["line_no"] for ln in rfq["lines"]}:
            raise AppError(422, "lines_mismatch", "Give one price for every line.")
        quotation = body.model_dump() | {
            "revision": (rfq.get("quotation") or {}).get("revision", 0) + 1,
            "submitted_at": now(),
            "submitted_by": user.user_id,
            "total": sum(
                line_total(Decimal(ln["quantity"]), prices[ln["line_no"]]) for ln in rfq["lines"]
            ),
        }
        rfq["quotation"] = _plain(quotation)
        await jcds.portal_rfqs.update_one(
            {"_id": key}, {"$set": {"quotation": rfq["quotation"]}}, session=session
        )
        await add_audit(jcds, session, user.user_id, "QUOTATION_SUBMITTED", key)
        await add_event(jcds, session, "quotation.submitted", client_id, key, quotation["revision"])
        return rfq

    return PortalRfq(**await mongo_transaction(jcds, work))


@router.post("/orders/{client_id}/{po_id}/acknowledge")
async def acknowledge_order(
    client_id: str, po_id: str, user: SupplierUser, supplier_id: OwnSupplier, db: Db
) -> PortalOrder:
    await _clients(db, supplier_id, client_id)
    jcds, key = db.jcds, f"{client_id}:{po_id}"

    async def work(session):
        order = await jcds.portal_orders.find_one(
            {"_id": key, "supplier_id": supplier_id}, session=session
        )
        if not order:
            raise AppError(404, "order_not_found", "Purchase order not found.")
        if order["status"] != "ISSUED":
            raise AppError(409, "already_acknowledged", "This order is already acknowledged.")
        supplier = await jcds.suppliers.find_one({"_id": supplier_id}, session=session)
        # A certificate that expires after ordering does not stop the order.
        if supplier["status"] == "BLACKLISTED":
            raise AppError(409, "supplier_not_approved", "Your company's status is blacklisted.")
        changes = {
            "status": "ACKNOWLEDGED",
            "acknowledged_by": user.user_id,
            "acknowledged_at": now(),
        }
        await jcds.portal_orders.update_one({"_id": key}, {"$set": changes}, session=session)
        await add_audit(jcds, session, user.user_id, "ORDER_ACKNOWLEDGED", key)
        await add_event(jcds, session, "order.acknowledged", client_id, key, 1)
        return order | changes

    return PortalOrder(**await mongo_transaction(jcds, work))


# --- Worker


async def _publish(collection, key: str, version: int, record: dict[str, Any]) -> None:
    """Writes the portal copy unless it already holds this version or a newer one."""
    record = _plain(record) | {"version": version}
    if not await collection.find_one({"_id": key}, {"_id": 1}):
        await collection.update_one({"_id": key}, {"$setOnInsert": record}, upsert=True)
    await collection.update_one({"_id": key, "version": {"$lt": version}}, {"$set": record})


async def publish_rfq(db: Databases, event: Event) -> None:
    tenant = TenantContext(event.client_id)
    rfq_id, supplier_id = event.aggregate_id.split(":")

    def read(sql: Sql) -> dict[str, Any]:
        # The columns are listed on purpose: the budget must never be selected here.
        rfq = sql.one(
            "SELECT r.rfq_id, r.title, v.vessel_name, r.currency, r.quote_due, r.required_by, "
            "r.delivery_terms, r.status, r.version FROM procurement.rfq r "
            "JOIN procurement.vessel v ON v.vessel_id = r.vessel_id "
            "JOIN procurement.rfq_invitation i ON i.rfq_id = r.rfq_id "
            "JOIN procurement.supplier_master m ON m.supplier_key = i.supplier_key "
            "WHERE r.rfq_id = ? AND m.jcds_supplier_id = ?",
            rfq_id,
            supplier_id,
        )
        lines = sql.rows(
            "SELECT line_no, item, quantity, unit FROM procurement.rfq_line WHERE rfq_id = ? "
            "ORDER BY line_no",
            rfq_id,
        )
        requirements = sql.rows(
            "SELECT kind, name, operator, value, unit, mandatory "
            "FROM procurement.rfq_requirement WHERE rfq_id = ? ORDER BY requirement_no",
            rfq_id,
        )
        return rfq | {"lines": lines, "requirements": requirements}

    rfq = await db.sql_transaction(tenant, read)
    version = rfq.pop("version")
    # Says only that it is closed, not who won.
    rfq["status"] = "OPEN" if rfq["status"] == "OPEN" else "CLOSED"
    rfq |= {"client_id": tenant.client_id, "supplier_id": supplier_id}
    key = f"{tenant.client_id}:{rfq_id}:{supplier_id}"
    await _publish(db.jcds.portal_rfqs, key, version, rfq)


async def publish_order(db: Databases, event: Event) -> None:
    tenant, po_id = TenantContext(event.client_id), event.aggregate_id

    def read(sql: Sql) -> dict[str, Any]:
        order = sql.one(
            "SELECT p.po_id, p.rfq_id, m.jcds_supplier_id AS supplier_id, v.vessel_name, "
            "p.currency, p.total FROM procurement.purchase_order p "
            "JOIN procurement.supplier_master m ON m.supplier_key = p.supplier_key "
            "JOIN procurement.vessel v ON v.vessel_id = p.vessel_id "
            "WHERE p.po_id = ? AND p.status IN ('ISSUED', 'ACKNOWLEDGED')",
            po_id,
        )
        lines = sql.rows(
            "SELECT line_no, item, quantity, unit, unit_price, line_total "
            "FROM procurement.purchase_order_line WHERE po_id = ? ORDER BY line_no",
            po_id,
        )
        return order | {"lines": lines}

    order = await db.sql_transaction(tenant, read)
    order |= {"client_id": tenant.client_id, "status": "ISSUED"}
    key = f"{tenant.client_id}:{po_id}"
    await _publish(db.jcds.portal_orders, key, event.aggregate_version, order)


class LateQuotation(Exception):
    """The RFQ was awarded before the quotation arrived."""


async def receive_quotation(db: Databases, event: Event) -> None:
    client_id, rfq_id, supplier_id = event.aggregate_id.split(":")
    if client_id != event.client_id:
        raise LookupError("client mismatch")
    record = await db.jcds.portal_rfqs.find_one({"_id": event.aggregate_id})
    quotation = record["quotation"]
    prices = {p["line_no"]: Decimal(p["unit_price"]) for p in quotation["lines"]}
    quotation_id = f"QUO-{rfq_id}-{supplier_id}"

    def work(sql: Sql) -> None:
        rfq = sql.one(
            "SELECT status, currency FROM procurement.rfq WITH (UPDLOCK) WHERE rfq_id = ?", rfq_id
        )
        key = supplier_key(sql, supplier_id)
        current = sql.one(
            "SELECT revision FROM procurement.quotation WHERE quotation_id = ?", quotation_id
        )
        if current and current["revision"] >= quotation["revision"]:
            return
        if rfq["status"] != "OPEN":
            raise LateQuotation
        # The total is worked out again here rather than trusted.
        quantities = sql.rows(
            "SELECT line_no, quantity FROM procurement.rfq_line WHERE rfq_id = ?", rfq_id
        )
        total = sum(line_total(r["quantity"], prices[r["line_no"]]) for r in quantities)
        submitted = quotation["submitted_at"].astimezone(UTC).replace(tzinfo=None)
        values = (
            quotation["revision"],
            rfq["currency"],
            total,
            quotation["lead_days"],
            quotation["warranty_months"],
            date.fromisoformat(quotation["valid_until"]),
            submitted,
            quotation_id,
        )
        if current:
            sql.run(
                "UPDATE procurement.quotation SET revision = ?, currency = ?, total = ?, "
                "lead_days = ?, warranty_months = ?, valid_until = ?, submitted_at = ? "
                "WHERE quotation_id = ?",
                *values,
            )
        else:
            sql.run(
                "INSERT INTO procurement.quotation (revision, currency, total, lead_days, "
                "warranty_months, valid_until, submitted_at, quotation_id, rfq_id, supplier_key) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                *values,
                rfq_id,
                key,
            )
        for line_no, price in prices.items():
            if not sql.run(
                "UPDATE procurement.quotation_line SET unit_price = ? "
                "WHERE quotation_id = ? AND line_no = ?",
                price,
                quotation_id,
                line_no,
            ):
                sql.run(
                    "INSERT INTO procurement.quotation_line (quotation_id, line_no, unit_price) "
                    "VALUES (?, ?, ?)",
                    quotation_id,
                    line_no,
                    price,
                )
        add_sql_audit(
            sql, "procurement", quotation["submitted_by"], "QUOTATION_RECEIVED", quotation_id
        )

    await db.sql_transaction(TenantContext(client_id), work)


async def receive_acknowledgement(db: Databases, event: Event) -> None:
    client_id, po_id = event.aggregate_id.split(":")
    if client_id != event.client_id:
        raise LookupError("client mismatch")
    order = await db.jcds.portal_orders.find_one({"_id": event.aggregate_id})

    def work(sql: Sql) -> None:
        changed = sql.run(
            "UPDATE procurement.purchase_order SET status = 'ACKNOWLEDGED', acknowledged_by = ?, "
            "acknowledged_at = SYSUTCDATETIME() WHERE po_id = ? AND status = 'ISSUED'",
            order["acknowledged_by"],
            po_id,
        )
        if changed:
            add_sql_audit(sql, "procurement", order["acknowledged_by"], "ORDER_ACKNOWLEDGED", po_id)

    await db.sql_transaction(TenantContext(client_id), work)
