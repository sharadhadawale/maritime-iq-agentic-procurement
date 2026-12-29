"""The client's own contact card. MongoDB is always written first.

Saving a card and its synchronisation event is one transaction. Nothing in SQL
Server is created before that commit.
"""

from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from pymongo.errors import DuplicateKeyError

from app.databases import Databases, mongo_transaction
from app.demo_data import BANKS, CURRENCIES
from app.dependencies import ClientUser, Db, Finance, Staff, SupplierId, Tenant
from app.eligibility import supplier_state, today
from app.errors import AppError
from app.outbox import add_audit, add_event, now
from app.tenancy import TenantContext

router = APIRouter(prefix="/api/v1", tags=["contact card"])
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]


class Contact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    email: Annotated[str, StringConstraints(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)]
    phone: Annotated[str, StringConstraints(pattern=r"^[0-9+() -]{0,30}$")] = ""


class CardIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=0, description="0 for the first save")
    contact: Contact
    vessel_ids: list[str] = Field(max_length=50)


class FinanceIn(BaseModel):
    """Synthetic references only: anything not starting with FICT- is refused."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    bank_code: str
    account_reference: str = Field(pattern=r"^FICT-[A-Z0-9-]{4,40}$")
    currency: str


class FinanceView(BaseModel):
    bank_code: str
    account_reference: str
    currency: str
    entered_by: str


class CardView(BaseModel):
    supplier_id: str
    version: int
    contact: Contact | None
    vessel_ids: list[str]
    finance: FinanceView | None
    updated_by: str | None


def mask(reference: str) -> str:
    return f"••••{reference[-4:]}"


def _view(supplier_id: str, card: dict[str, Any] | None) -> CardView:
    if not card:
        return CardView(
            supplier_id=supplier_id,
            version=0,
            contact=None,
            vessel_ids=[],
            finance=None,
            updated_by=None,
        )
    finance = card.get("finance")
    if finance:
        finance = finance | {"account_reference": mask(finance["account_reference"])}
    return CardView(
        supplier_id=supplier_id,
        version=card["version"],
        contact=card["contact"],
        vessel_ids=card["vessel_ids"],
        finance=finance,
        updated_by=card["updated_by"],
    )


async def _save(
    db: Databases,
    tenant: TenantContext,
    supplier_id: str,
    expected_version: int,
    actor: str,
    action: str,
    changes: dict[str, Any],
) -> CardView:
    registry = db.registry(tenant)
    if not await registry.suppliers.find_one({"_id": supplier_id}):
        raise AppError(404, "supplier_not_found", "Supplier not found.")
    supplier = await db.jcds.suppliers.find_one({"_id": supplier_id})
    state = supplier_state(supplier, today())
    if state != "APPROVED" and not (state == "EXPIRED" and expected_version):
        raise AppError(409, "supplier_not_approved", f"The supplier is {state.lower()}.")

    async def work(session):
        card = await registry.contact_cards.find_one({"_id": supplier_id}, session=session)
        if (card or {}).get("version", 0) != expected_version:
            raise AppError(409, "version_conflict", "Someone else changed this. Reload it first.")
        if not card and "contact" not in changes:
            raise AppError(409, "contact_card_required", "Save the contact card first.")
        version = expected_version + 1
        card = (card or {"_id": supplier_id, "finance": None}) | changes
        card |= {"version": version, "updated_by": actor, "updated_at": now()}
        if expected_version:
            await registry.contact_cards.replace_one({"_id": supplier_id}, card, session=session)
        else:
            await registry.contact_cards.insert_one(card, session=session)
        await registry.contact_card_history.insert_one(
            card | {"_id": f"{supplier_id}:{version}", "supplier_id": supplier_id}, session=session
        )
        await add_audit(registry, session, actor, action, supplier_id, version=version)
        await add_event(
            registry, session, "contact_card.saved", tenant.client_id, supplier_id, version
        )
        return card

    try:
        return _view(supplier_id, await mongo_transaction(registry, work))
    except DuplicateKeyError as exc:
        raise AppError(
            409, "version_conflict", "Someone else changed this. Reload it first."
        ) from exc


@router.get("/suppliers/{supplier_id}/contact-card")
async def get_card(supplier_id: SupplierId, _: ClientUser, tenant: Tenant, db: Db) -> CardView:
    registry = db.registry(tenant)
    if not await registry.suppliers.find_one({"_id": supplier_id}):
        raise AppError(404, "supplier_not_found", "Supplier not found.")
    return _view(supplier_id, await registry.contact_cards.find_one({"_id": supplier_id}))


@router.put("/suppliers/{supplier_id}/contact-card")
async def save_card(
    supplier_id: SupplierId, body: CardIn, user: Staff, tenant: Tenant, db: Db
) -> CardView:
    wanted = sorted(set(body.vessel_ids))
    known = await db.registry(tenant).vessels.count_documents({"_id": {"$in": wanted}})
    if known != len(wanted):
        raise AppError(422, "unknown_vessel", "One of the vessels is not yours.")
    changes = {"contact": body.contact.model_dump(), "vessel_ids": wanted}
    return await _save(
        db, tenant, supplier_id, body.expected_version, user.user_id, "CARD_SAVED", changes
    )


@router.put("/suppliers/{supplier_id}/finance")
async def save_finance(
    supplier_id: SupplierId, body: FinanceIn, user: Finance, tenant: Tenant, db: Db
) -> CardView:
    """Enters bank details. A second finance user must verify them in Accounting."""
    if body.bank_code not in {b["bank_code"] for b in BANKS}:
        raise AppError(422, "unknown_bank", "Choose a bank from the bank master.")
    if body.currency not in CURRENCIES:
        raise AppError(422, "unknown_currency", "Choose a supported currency.")
    finance = body.model_dump(exclude={"expected_version"}) | {
        "entered_by": user.user_id,
        # Lets Accounting tell a new entry from a card saved for another reason.
        "entry": body.expected_version + 1,
    }
    return await _save(
        db,
        tenant,
        supplier_id,
        body.expected_version,
        user.user_id,
        "FINANCE_ENTERED",
        {"finance": finance},
    )


@router.get("/suppliers/{supplier_id}/contact-card/history")
async def card_history(
    supplier_id: SupplierId, _: ClientUser, tenant: Tenant, db: Db
) -> list[CardView]:
    found = db.registry(tenant).contact_card_history.find({"supplier_id": supplier_id})
    return [_view(supplier_id, c) async for c in found.sort("version", -1).limit(50)]
