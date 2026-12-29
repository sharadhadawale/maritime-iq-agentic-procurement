"""Read-only, tenant-scoped views of the seeded data."""

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel

from app.databases import Databases
from app.demo_data import CLIENTS
from app.eligibility import Eligibility, assess
from app.errors import AppError
from app.security import current_supplier, current_tenant, require_role
from app.tenancy import TenantContext

router = APIRouter(prefix="/api/v1")
SUPPLIER_ID = re.compile(r"SUP-\d{3}")


def databases(request: Request) -> Databases:
    return request.app.state.databases


Db = Annotated[Databases, Depends(databases)]
Tenant = Annotated[TenantContext, Depends(current_tenant)]
SupplierId = Annotated[str, Path(pattern=f"^{SUPPLIER_ID.pattern}$")]
Limit = Annotated[int, Query(ge=1, le=100)]


class SupplierView(BaseModel):
    supplier_id: str
    legal_name: str
    country: str | None
    vessel_ids: list[str]
    eligibility: Eligibility


class RegistrationRequest(BaseModel):
    request_id: str
    legal_name: str
    status: str


class PurchaseTransaction(BaseModel):
    transaction_id: str
    supplier_id: str
    vessel_id: str
    order_date: date
    item: str
    quantity: int
    unit_price: Decimal
    currency: str


class PortalTransaction(BaseModel):
    transaction_id: str
    client_id: str
    kind: str
    issued_on: date
    item: str
    quantity: int


async def _supplier_views(db: Databases, tenant: TenantContext, only: str | None = None):
    registry = db.registry(tenant)
    link_filter = {"_id": only} if only else {}
    links = {d["_id"]: d async for d in registry.supplier_links.find(link_filter)}
    ids = {"_id": {"$in": list(links)}}
    cards = {d["_id"]: d async for d in registry.contact_cards.find(ids)}
    today = datetime.now(UTC).date()
    return [
        SupplierView(
            supplier_id=s["_id"],
            legal_name=s["legal_name"],
            country=s["country"],
            vessel_ids=links[s["_id"]]["vessel_ids"],
            eligibility=assess(s, cards.get(s["_id"]), today),
        )
        async for s in db.jcds.suppliers.find(ids).sort("_id", 1)
    ]


@router.get(
    "/suppliers",
    tags=["registry"],
    dependencies=[Depends(require_role("client_staff", "jcds_verifier"))],
)
async def list_suppliers(tenant: Tenant, db: Db) -> list[SupplierView]:
    return await _supplier_views(db, tenant)


@router.get(
    "/suppliers/{supplier_id}",
    tags=["registry"],
    dependencies=[Depends(require_role("client_staff", "jcds_verifier"))],
)
async def get_supplier(supplier_id: SupplierId, tenant: Tenant, db: Db) -> SupplierView:
    found = await _supplier_views(db, tenant, supplier_id)
    if not found:
        # The same answer whether it does not exist or belongs to another client.
        raise AppError(404, "supplier_not_found", "Supplier not found.")
    return found[0]


@router.get(
    "/registration-requests",
    tags=["jcds"],
    dependencies=[Depends(require_role("client_staff", "jcds_verifier"))],
)
async def list_registration_requests(tenant: Tenant, db: Db) -> list[RegistrationRequest]:
    cursor = db.jcds.registration_requests.find({"client_id": tenant.client_id}).sort("_id", 1)
    return [
        RegistrationRequest(request_id=r["_id"], legal_name=r["legal_name"], status=r["status"])
        async for r in cursor
    ]


@router.get(
    "/purchase-transactions",
    tags=["procurement"],
    dependencies=[Depends(require_role("client_staff"))],
)
async def list_purchase_transactions(
    tenant: Tenant, db: Db, limit: Limit = 20
) -> list[PurchaseTransaction]:
    rows = await db.sql(
        tenant,
        """SELECT TOP (?) t.transaction_id, m.jcds_supplier_id AS supplier_id, t.vessel_id,
                  t.order_date, t.item, t.quantity, t.unit_price, t.currency
           FROM procurement.purchase_transaction t
           JOIN procurement.supplier_master m ON m.supplier_key = t.supplier_key
           ORDER BY t.order_date DESC, t.transaction_id""",
        (limit,),
    )
    return [PurchaseTransaction(**row) for row in rows]


@router.get("/portal/transactions", tags=["portal"])
async def list_portal_transactions(
    supplier_id: Annotated[str, Depends(current_supplier)],
    db: Db,
    client_id: Annotated[str | None, Query(max_length=31)] = None,
    limit: Limit = 20,
) -> list[PortalTransaction]:
    """A supplier sees its own transactions, only for clients it is subscribed to."""
    subscriptions = db.jcds.supplier_subscriptions.find({"supplier_id": supplier_id})
    allowed = {s["client_id"] async for s in subscriptions} & set(CLIENTS)
    if client_id is not None:
        if client_id not in allowed:
            raise AppError(403, "client_not_authorized", "You do not have access to this client.")
        allowed = {client_id}
    cursor = (
        db.jcds.portal_transactions.find(
            {"supplier_id": supplier_id, "client_id": {"$in": sorted(allowed)}}
        )
        .sort([("issued_on", -1), ("_id", 1)])
        .limit(limit)
    )
    return [PortalTransaction(transaction_id=d.pop("_id"), **d) async for d in cursor]
