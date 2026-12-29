"""Read-only, tenant-scoped views of suppliers and purchase history."""

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.accounting import finance_verified
from app.databases import Databases
from app.demo_data import CLIENT_ROLES, JCDS_ROLES
from app.dependencies import Db, Limit, SupplierId, Tenant
from app.eligibility import Eligibility, State, assess, supplier_state, today
from app.errors import AppError
from app.security import require_role
from app.tenancy import TenantContext

router = APIRouter(prefix="/api/v1")
readers = [Depends(require_role(*CLIENT_ROLES, *JCDS_ROLES))]


class SupplierView(BaseModel):
    supplier_id: str
    legal_name: str
    country: str | None
    category: str
    certificate_expiry: date | None
    state: State
    has_contact_card: bool
    vessel_ids: list[str]
    eligibility: Eligibility


class PurchaseTransaction(BaseModel):
    transaction_id: str
    supplier_id: str
    vessel_id: str
    order_date: date
    item: str
    quantity: int
    unit_price: Decimal
    currency: str


async def _supplier_views(db: Databases, tenant: TenantContext, only: str | None = None):
    registry = db.registry(tenant)
    own = [s["_id"] async for s in registry.suppliers.find({"_id": only} if only else {})]
    ids = {"_id": {"$in": own}}
    cards = {d["_id"]: d async for d in registry.contact_cards.find(ids)}
    verified = await finance_verified(db, tenant)
    return [
        SupplierView(
            supplier_id=s["_id"],
            legal_name=s["legal_name"],
            country=s["country"],
            category=s["category"],
            certificate_expiry=s["certificate_expiry"],
            state=supplier_state(s, today()),
            has_contact_card=s["_id"] in cards,
            vessel_ids=cards.get(s["_id"], {}).get("vessel_ids", []),
            eligibility=assess(s, s["_id"] in verified, today()),
        )
        async for s in db.jcds.suppliers.find(ids).sort("_id", 1)
    ]


@router.get("/suppliers", tags=["registry"], dependencies=readers)
async def list_suppliers(tenant: Tenant, db: Db) -> list[SupplierView]:
    return await _supplier_views(db, tenant)


@router.get("/suppliers/{supplier_id}", tags=["registry"], dependencies=readers)
async def get_supplier(supplier_id: SupplierId, tenant: Tenant, db: Db) -> SupplierView:
    found = await _supplier_views(db, tenant, supplier_id)
    if not found:
        # The same answer whether it does not exist or belongs to another client.
        raise AppError(404, "supplier_not_found", "Supplier not found.")
    return found[0]


@router.get(
    "/purchase-transactions",
    tags=["procurement"],
    dependencies=[Depends(require_role(*CLIENT_ROLES))],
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
