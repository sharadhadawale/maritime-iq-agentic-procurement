"""RFQs, quotation comparison and purchase orders, in the client's SQL Server database."""

import re
from collections.abc import Iterable
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.accounting import finance_verified
from app.databases import Databases, Sql
from app.demo_data import CURRENCIES, DELIVERY_TERMS, UNITS
from app.dependencies import Buyer, ClientUser, Db, PoApprover, Tenant
from app.eligibility import assess, today
from app.errors import AppError
from app.evaluation import require_mandatory
from app.outbox import add_sql_audit, add_sql_event
from app.tenancy import TenantContext

router = APIRouter(prefix="/api/v1", tags=["procurement"])
CENT = Decimal("0.01")
WEIGHTS = {"price": Decimal(60), "delivery": Decimal(30), "warranty": Decimal(10)}

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
Money = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
Quantity = Annotated[Decimal, Field(gt=0, max_digits=9, decimal_places=3)]


class LineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: Text
    quantity: Quantity
    unit: Literal[UNITS]


class Requirement(BaseModel):
    """A technical limit, or a certificate that the supplier must hold."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["TECHNICAL", "CERTIFICATE"]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]
    operator: Literal["MIN", "MAX", "EQUALS"] | None = None
    value: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    unit: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None
    mandatory: bool = True

    @model_validator(mode="after")
    def _complete(self):
        if self.kind == "CERTIFICATE":
            if self.operator or self.value or self.unit:
                raise ValueError("a certificate requirement has only a name")
        elif not self.operator or not self.value:
            raise ValueError("a technical requirement needs an operator and a value")
        elif self.operator != "EQUALS" and not re.fullmatch(r"\d{1,12}(\.\d{1,6})?", self.value):
            raise ValueError("a minimum or maximum must be a number")
        return self


class RfqIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Text
    vessel_id: Annotated[str, Field(max_length=20)]
    currency: Literal[CURRENCIES]
    quote_due: date
    required_by: date
    budget: Money | None = Field(default=None, description="Internal. Never shown to suppliers")
    lines: list[LineIn] = Field(min_length=1, max_length=20)
    supplier_ids: list[str] = Field(min_length=1, max_length=10)
    delivery_terms: Literal[DELIVERY_TERMS] | None = None
    requirements: list[Requirement] = Field(default=[], max_length=20)


class RfqSummary(BaseModel):
    rfq_id: str
    title: str
    vessel_id: str
    currency: str
    quote_due: date
    required_by: date
    delivery_terms: str | None
    budget: Decimal | None
    status: str
    invited: int
    quoted: int


class Line(BaseModel):
    line_no: int
    item: str
    quantity: Decimal
    unit: str


class RankedQuotation(BaseModel):
    rank: int
    score: Decimal
    quotation_id: str
    supplier_id: str
    legal_name: str
    revision: int
    currency: str
    total: Decimal
    lead_days: int
    warranty_months: int
    valid_until: date


class RfqDetail(RfqSummary):
    lines: list[Line]
    requirements: list[Requirement]
    invited_suppliers: list[str]
    quotations: list[RankedQuotation]


class OrderIn(BaseModel):
    quotation_id: str


class OrderDecision(BaseModel):
    decision: Literal["APPROVE", "REJECT"]


class OrderLine(Line):
    unit_price: Decimal
    line_total: Decimal


class Order(BaseModel):
    po_id: str
    rfq_id: str
    supplier_id: str
    legal_name: str
    vessel_id: str
    currency: str
    total: Decimal
    status: str
    created_by: str
    created_at: datetime
    decided_by: str | None
    acknowledged_by: str | None
    acknowledged_at: datetime | None
    lines: list[OrderLine] = []


def line_total(quantity: Decimal, unit_price: Decimal) -> Decimal:
    return (quantity * unit_price).quantize(CENT, ROUND_HALF_UP)


def rank_quotations(quotations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Scores each quotation against the best offer: price 60, delivery 30, warranty 10.

    Developed from the V3.1 scoring, without its fixed points. Equal scores are
    ordered by price and then by quotation number, so the result never varies.
    """
    if not quotations:
        return []
    best_total = min(q["total"] for q in quotations)
    best_lead = min(q["lead_days"] for q in quotations)
    best_warranty = max(q["warranty_months"] for q in quotations)
    scored = []
    for q in quotations:
        parts = {
            "price": best_total / q["total"],
            # One day is added so that immediate delivery does not divide by zero.
            "delivery": Decimal(best_lead + 1) / Decimal(q["lead_days"] + 1),
            "warranty": Decimal(q["warranty_months"]) / best_warranty if best_warranty else 1,
        }
        score = sum(WEIGHTS[k] * v for k, v in parts.items()).quantize(CENT, ROUND_HALF_UP)
        scored.append(q | {"score": score})
    scored.sort(key=lambda q: (-q["score"], q["total"], q["quotation_id"]))
    return [q | {"rank": i} for i, q in enumerate(scored, 1)]


async def require_eligible(
    db: Databases, tenant: TenantContext, supplier_ids: Iterable[str]
) -> None:
    """Checks the shared record as it is now, not the client's copy."""
    ids = set(supplier_ids)
    query = {"_id": {"$in": sorted(ids)}}
    own = {s["_id"] async for s in db.registry(tenant).suppliers.find(query, {"_id": 1})}
    if ids - own:
        raise AppError(404, "supplier_not_found", "Supplier not found.")
    verified = await finance_verified(db, tenant)
    async for supplier in db.jcds.suppliers.find(query):
        result = assess(supplier, supplier["_id"] in verified, today())
        if not result.eligible:
            reasons = ", ".join(r.lower().replace("_", " ") for r in result.reasons)
            raise AppError(
                409, "supplier_not_eligible", f"{supplier['_id']} is not eligible: {reasons}."
            )


def _require_vessel(sql: Sql, supplier_id: str, vessel_id: str) -> int:
    row = sql.one(
        "SELECT m.supplier_key FROM procurement.supplier_master m "
        "JOIN procurement.supplier_vessel v ON v.supplier_key = m.supplier_key "
        "WHERE m.jcds_supplier_id = ? AND v.vessel_id = ? AND v.active = 1",
        supplier_id,
        vessel_id,
    )
    if not row:
        raise AppError(409, "vessel_not_assigned", f"{supplier_id} is not assigned to this vessel.")
    return row["supplier_key"]


_RFQS = """
SELECT r.rfq_id, r.title, r.vessel_id, r.currency, r.quote_due, r.required_by,
       r.delivery_terms, r.budget, r.status,
       (SELECT COUNT(*) FROM procurement.rfq_invitation i WHERE i.rfq_id = r.rfq_id) AS invited,
       (SELECT COUNT(*) FROM procurement.quotation q WHERE q.rfq_id = r.rfq_id) AS quoted
FROM procurement.rfq r
"""
_ORDERS = """
SELECT p.po_id, p.rfq_id, m.jcds_supplier_id AS supplier_id, m.legal_name, p.vessel_id, p.currency,
       p.total, p.status, p.created_by, p.created_at, p.decided_by, p.acknowledged_by,
       p.acknowledged_at
FROM procurement.purchase_order p
JOIN procurement.supplier_master m ON m.supplier_key = p.supplier_key
"""


def _rfq_detail(sql: Sql, rfq_id: str) -> RfqDetail:
    rfq = sql.one(_RFQS + " WHERE r.rfq_id = ?", rfq_id)
    if not rfq:
        raise AppError(404, "rfq_not_found", "RFQ not found.")
    lines = sql.rows(
        "SELECT line_no, item, quantity, unit FROM procurement.rfq_line WHERE rfq_id = ? "
        "ORDER BY line_no",
        rfq_id,
    )
    requirements = sql.rows(
        "SELECT kind, name, operator, value, unit, mandatory FROM procurement.rfq_requirement "
        "WHERE rfq_id = ? ORDER BY requirement_no",
        rfq_id,
    )
    invited = sql.rows(
        "SELECT m.jcds_supplier_id FROM procurement.rfq_invitation i "
        "JOIN procurement.supplier_master m ON m.supplier_key = i.supplier_key "
        "WHERE i.rfq_id = ? ORDER BY m.jcds_supplier_id",
        rfq_id,
    )
    quotations = sql.rows(
        "SELECT q.quotation_id, m.jcds_supplier_id AS supplier_id, m.legal_name, q.revision, "
        "q.currency, q.total, q.lead_days, q.warranty_months, q.valid_until "
        "FROM procurement.quotation q "
        "JOIN procurement.supplier_master m ON m.supplier_key = q.supplier_key WHERE q.rfq_id = ?",
        rfq_id,
    )
    return RfqDetail(
        **rfq,
        lines=lines,
        requirements=requirements,
        invited_suppliers=[i["jcds_supplier_id"] for i in invited],
        quotations=rank_quotations(quotations),
    )


@router.get("/rfqs")
async def list_rfqs(_: ClientUser, tenant: Tenant, db: Db) -> list[RfqSummary]:
    return [RfqSummary(**r) for r in await db.sql(tenant, _RFQS + " ORDER BY r.created_at DESC")]


@router.get("/rfqs/{rfq_id}")
async def get_rfq(rfq_id: str, _: ClientUser, tenant: Tenant, db: Db) -> RfqDetail:
    return await db.sql_transaction(tenant, lambda sql: _rfq_detail(sql, rfq_id))


@router.post("/rfqs", status_code=201)
async def create_rfq(body: RfqIn, user: Buyer, tenant: Tenant, db: Db) -> RfqDetail:
    if body.quote_due < today() or body.required_by < body.quote_due:
        raise AppError(422, "invalid_dates", "Quotes are due today or later, and before delivery.")
    supplier_ids = sorted(set(body.supplier_ids))
    await require_eligible(db, tenant, supplier_ids)

    def work(sql: Sql) -> RfqDetail:
        if not sql.one(
            "SELECT 1 AS ok FROM procurement.vessel WHERE vessel_id = ?", body.vessel_id
        ):
            raise AppError(422, "unknown_vessel", "That vessel is not yours.")
        number = sql.one("SELECT NEXT VALUE FOR procurement.rfq_number AS n")["n"]
        rfq_id = f"RFQ-{number:05d}"
        sql.run(
            "INSERT INTO procurement.rfq (rfq_id, title, vessel_id, currency, quote_due, "
            "required_by, budget, delivery_terms, status, version, created_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', 1, ?)",
            rfq_id,
            body.title,
            body.vessel_id,
            body.currency,
            body.quote_due,
            body.required_by,
            body.budget,
            body.delivery_terms,
            user.user_id,
        )
        for number, line in enumerate(body.lines, 1):
            sql.run(
                "INSERT INTO procurement.rfq_line (rfq_id, line_no, item, quantity, unit) "
                "VALUES (?, ?, ?, ?, ?)",
                rfq_id,
                number,
                line.item,
                line.quantity,
                line.unit,
            )
        for number, requirement in enumerate(body.requirements, 1):
            sql.run(
                "INSERT INTO procurement.rfq_requirement (rfq_id, requirement_no, kind, name, "
                "operator, value, unit, mandatory) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                rfq_id,
                number,
                *requirement.model_dump().values(),
            )
        for supplier_id in supplier_ids:
            sql.run(
                "INSERT INTO procurement.rfq_invitation (rfq_id, supplier_key, vessel_id) "
                "VALUES (?, ?, ?)",
                rfq_id,
                _require_vessel(sql, supplier_id, body.vessel_id),
                body.vessel_id,
            )
            add_sql_event(sql, "rfq.published", f"{rfq_id}:{supplier_id}", 1)
        add_sql_audit(sql, "procurement", user.user_id, "RFQ_CREATED", rfq_id)
        return _rfq_detail(sql, rfq_id)

    return await db.sql_transaction(tenant, work)


def _set_rfq_status(sql: Sql, rfq_id: str, status: str) -> None:
    sql.run(
        "UPDATE procurement.rfq SET status = ?, version = version + 1 WHERE rfq_id = ?",
        status,
        rfq_id,
    )
    rows = sql.rows(
        "SELECT r.version, m.jcds_supplier_id FROM procurement.rfq r "
        "JOIN procurement.rfq_invitation i ON i.rfq_id = r.rfq_id "
        "JOIN procurement.supplier_master m ON m.supplier_key = i.supplier_key "
        "WHERE r.rfq_id = ?",
        rfq_id,
    )
    for row in rows:
        add_sql_event(sql, "rfq.published", f"{rfq_id}:{row['jcds_supplier_id']}", row["version"])


def _order(sql: Sql, po_id: str) -> Order:
    order = sql.one(_ORDERS + " WHERE p.po_id = ?", po_id)
    if not order:
        raise AppError(404, "order_not_found", "Purchase order not found.")
    lines = sql.rows(
        "SELECT line_no, item, quantity, unit, unit_price, line_total "
        "FROM procurement.purchase_order_line WHERE po_id = ? ORDER BY line_no",
        po_id,
    )
    return Order(**order, lines=lines)


@router.get("/purchase-orders")
async def list_orders(_: ClientUser, tenant: Tenant, db: Db) -> list[Order]:
    return [Order(**r) for r in await db.sql(tenant, _ORDERS + " ORDER BY p.created_at DESC")]


@router.get("/purchase-orders/{po_id}")
async def get_order(po_id: str, _: ClientUser, tenant: Tenant, db: Db) -> Order:
    return await db.sql_transaction(tenant, lambda sql: _order(sql, po_id))


async def _quotation_owner(
    db: Databases, tenant: TenantContext, quotation_id: str
) -> tuple[str, str]:
    rows = await db.sql(
        tenant,
        "SELECT m.jcds_supplier_id, q.rfq_id FROM procurement.quotation q "
        "JOIN procurement.supplier_master m ON m.supplier_key = q.supplier_key "
        "WHERE q.quotation_id = ?",
        (quotation_id,),
    )
    if not rows:
        raise AppError(404, "quotation_not_found", "Quotation not found.")
    return rows[0]["jcds_supplier_id"], rows[0]["rfq_id"]


@router.post("/purchase-orders", status_code=201)
async def create_order(body: OrderIn, user: Buyer, tenant: Tenant, db: Db) -> Order:
    supplier_id, rfq_id = await _quotation_owner(db, tenant, body.quotation_id)
    await require_eligible(db, tenant, [supplier_id])
    # The lowest price cannot buy its way past a mandatory requirement.
    await require_mandatory(db, tenant, rfq_id, supplier_id)

    def work(sql: Sql) -> Order:
        # The RFQ is locked, so its quotation cannot be revised meanwhile.
        rfq = sql.one(
            "SELECT r.rfq_id, r.vessel_id, r.status FROM procurement.rfq r WITH (UPDLOCK) "
            "JOIN procurement.quotation q ON q.rfq_id = r.rfq_id WHERE q.quotation_id = ?",
            body.quotation_id,
        )
        if rfq["status"] != "OPEN":
            raise AppError(409, "rfq_not_open", "This RFQ already has an order.")
        quotation = sql.one(
            "SELECT supplier_key, currency, total, valid_until FROM procurement.quotation "
            "WHERE quotation_id = ?",
            body.quotation_id,
        )
        if quotation["valid_until"] < today():
            raise AppError(409, "quotation_expired", "This quotation is no longer valid.")
        _require_vessel(sql, supplier_id, rfq["vessel_id"])
        number = sql.one("SELECT NEXT VALUE FOR procurement.po_number AS n")["n"]
        po_id = f"PO-{number:05d}"
        sql.run(
            "INSERT INTO procurement.purchase_order (po_id, rfq_id, quotation_id, supplier_key, "
            "vessel_id, currency, total, status, version, created_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING_APPROVAL', 1, ?)",
            po_id,
            rfq["rfq_id"],
            body.quotation_id,
            quotation["supplier_key"],
            rfq["vessel_id"],
            quotation["currency"],
            quotation["total"],
            user.user_id,
        )
        for line in sql.rows(
            "SELECT l.line_no, l.item, l.quantity, l.unit, q.unit_price "
            "FROM procurement.rfq_line l JOIN procurement.quotation_line q "
            "ON q.line_no = l.line_no AND q.quotation_id = ? WHERE l.rfq_id = ?",
            body.quotation_id,
            rfq["rfq_id"],
        ):
            sql.run(
                "INSERT INTO procurement.purchase_order_line (po_id, line_no, item, quantity, "
                "unit, unit_price, line_total) VALUES (?, ?, ?, ?, ?, ?, ?)",
                po_id,
                *line.values(),
                line_total(line["quantity"], line["unit_price"]),
            )
        _set_rfq_status(sql, rfq["rfq_id"], "AWARDED")
        add_sql_audit(sql, "procurement", user.user_id, "ORDER_CREATED", po_id)
        return _order(sql, po_id)

    return await db.sql_transaction(tenant, work)


@router.post("/purchase-orders/{po_id}/decision")
async def decide_order(
    po_id: str, body: OrderDecision, user: PoApprover, tenant: Tenant, db: Db
) -> Order:
    current = await db.sql_transaction(tenant, lambda sql: _order(sql, po_id))
    if body.decision == "APPROVE":
        # Things may have changed since the order was written.
        await require_eligible(db, tenant, [current.supplier_id])
        await require_mandatory(db, tenant, current.rfq_id, current.supplier_id)

    def work(sql: Sql) -> Order:
        row = sql.one(
            "SELECT p.status, p.created_by, q.valid_until "
            "FROM procurement.purchase_order p WITH (UPDLOCK) "
            "JOIN procurement.quotation q ON q.quotation_id = p.quotation_id WHERE p.po_id = ?",
            po_id,
        )
        if row["status"] != "PENDING_APPROVAL":
            raise AppError(409, "already_decided", "This order has already been decided.")
        if row["created_by"] == user.user_id:
            raise AppError(403, "second_person_required", "A different person must approve this.")
        status = "ISSUED" if body.decision == "APPROVE" else "REJECTED"
        if status == "ISSUED":
            if row["valid_until"] < today():
                raise AppError(409, "quotation_expired", "This quotation is no longer valid.")
            _require_vessel(sql, current.supplier_id, current.vessel_id)
        sql.run(
            "UPDATE procurement.purchase_order SET status = ?, version = version + 1, "
            "decided_by = ?, decided_at = SYSUTCDATETIME() WHERE po_id = ?",
            status,
            user.user_id,
            po_id,
        )
        if status == "ISSUED":
            add_sql_event(sql, "order.issued", po_id, 2)
        else:
            _set_rfq_status(sql, current.rfq_id, "OPEN")
        add_sql_audit(sql, "procurement", user.user_id, f"ORDER_{status}", po_id)
        return _order(sql, po_id)

    return await db.sql_transaction(tenant, work)
