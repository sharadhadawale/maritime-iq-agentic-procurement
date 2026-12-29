"""Vessel synchronisation with a SIMULATED vessel adapter.

There is no real vessel link. `vessel_store` stands in for the database on board,
and an online switch stands in for the satellite connection.
"""

from datetime import date, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel
from pymongo import ReturnDocument

from app.databases import Databases
from app.dependencies import ClientUser, Db, Staff, Tenant
from app.eligibility import supplier_state, today
from app.errors import AppError
from app.messaging import Event
from app.outbox import now
from app.projections import ACCOUNTING, PROCUREMENT, VESSELS, StaleRead
from app.tenancy import TenantContext

router = APIRouter(prefix="/api/v1", tags=["vessels (simulated)"])


class VesselView(BaseModel):
    vessel_id: str
    name: str
    online: bool
    next_departure: date | None = None


class ConnectivityIn(BaseModel):
    online: bool


class DepartureIn(BaseModel):
    next_departure: date | None


class VesselSupplier(BaseModel):
    supplier_id: str
    status: Literal["ACTIVE", "SUSPENDED", "WITHDRAWN"]
    legal_name: str
    category: str
    contact: dict[str, str]
    received_at: datetime


class Delivery(BaseModel):
    vessel_id: str
    supplier_id: str
    status: str
    attempts: int
    next_attempt_at: datetime | None
    delivered_at: datetime | None


class VesselOffline(Exception):
    pass


async def plan_deliveries(db: Databases, event: Event) -> None:
    """Worker: works out what each vessel should hold, and queues only what changed."""
    tenant, supplier_id = TenantContext(event.client_id), event.aggregate_id
    registry = db.registry(tenant)
    card = await registry.contact_cards.find_one({"_id": supplier_id})
    supplier = await db.jcds.suppliers.find_one({"_id": supplier_id})
    if not card or not supplier:
        return
    done = {
        r["target"]
        async for r in registry.sync_receipts.find(
            {"supplier_id": supplier_id, "version": {"$gte": card["version"]}}
        )
    }
    if not {PROCUREMENT, ACCOUNTING} <= done:
        return  # Finishing the missing receipt sends a new request.
    approved = supplier_state(supplier, today()) == "APPROVED"
    # Only these fields travel. Bank details are never read here.
    content = {
        "legal_name": supplier["legal_name"],
        "category": supplier["category"],
        "contact": card["contact"],
    }
    async for vessel in registry.vessels.find():
        key = f"{vessel['_id']}:{supplier_id}"
        existing = await registry.vessel_deliveries.find_one({"_id": key})
        assigned = vessel["_id"] in card["vessel_ids"]
        if not existing and not (assigned and approved):
            continue
        status = "WITHDRAWN" if not assigned else "ACTIVE" if approved else "SUSPENDED"
        wanted = content | {"status": status}
        if existing and existing["wanted"] == wanted:
            continue
        await registry.vessel_deliveries.update_one(
            {"_id": key},
            {
                "$set": {
                    "vessel_id": vessel["_id"],
                    "supplier_id": supplier_id,
                    "wanted": wanted,
                    "status": "PENDING",
                    "attempts": 0,
                    "next_attempt_at": now(),
                },
                "$inc": {"revision": 1},
                "$setOnInsert": {"delivered_at": None},
            },
            upsert=True,
        )
    # Two plans may overlap. If the sources moved on, this plan may have replaced a newer one.
    versions = {"version": 1}, {"profile_version": 1}
    card_now = await registry.contact_cards.find_one({"_id": supplier_id}, versions[0])
    supplier_now = await db.jcds.suppliers.find_one({"_id": supplier_id}, versions[1])
    if (card_now["version"], supplier_now["profile_version"]) != (
        card["version"],
        supplier["profile_version"],
    ):
        raise StaleRead
    await registry.sync_receipts.update_one(
        {"_id": f"{supplier_id}:{VESSELS}"},
        {
            "$set": {
                "supplier_id": supplier_id,
                "target": VESSELS,
                "last_error": None,
                "event_id": str(event.event_id),
                "correlation_id": event.correlation_id,
                "completed_at": now(),
            },
            "$max": {"version": card["version"]},
        },
        upsert=True,
    )


async def send_to_vessel(registry, delivery: dict[str, Any]) -> None:
    """The simulated adapter."""
    vessel = await registry.vessels.find_one({"_id": delivery["vessel_id"]})
    if not vessel["online"]:
        raise VesselOffline
    await registry.vessel_store.replace_one(
        {"_id": delivery["_id"]},
        delivery["wanted"]
        | {
            "vessel_id": delivery["vessel_id"],
            "supplier_id": delivery["supplier_id"],
            "revision": delivery["revision"],
            "received_at": now(),
        },
        upsert=True,
    )


async def deliver_due(db: Databases, tenant: TenantContext) -> int:
    """Worker: tries every delivery that is due. An offline vessel is tried again later."""
    registry, delivered = db.registry(tenant), 0
    due = {"status": {"$in": ["PENDING", "OFFLINE"]}, "next_attempt_at": {"$lte": now()}}
    async for delivery in registry.vessel_deliveries.find(due).limit(200):
        same = {"_id": delivery["_id"], "revision": delivery["revision"]}
        attempts = delivery["attempts"] + 1
        try:
            await send_to_vessel(registry, delivery)
        except VesselOffline:
            wait = min(2**attempts, db.settings.vessel_retry_max_seconds)
            result = {"status": "OFFLINE", "next_attempt_at": now() + timedelta(seconds=wait)}
        else:
            result = {"status": "DELIVERED", "next_attempt_at": None, "delivered_at": now()}
            delivered += 1
        # A newer revision may have arrived meanwhile; then this update matches nothing.
        await registry.vessel_deliveries.update_one(same, {"$set": result | {"attempts": attempts}})
    return delivered


@router.get("/vessels")
async def list_vessels(_: ClientUser, tenant: Tenant, db: Db) -> list[VesselView]:
    found = db.registry(tenant).vessels.find().sort("_id", 1)
    return [vessel_view(v) async for v in found]


def vessel_view(v: dict[str, Any]) -> VesselView:
    return VesselView(
        vessel_id=v["_id"],
        name=v["name"],
        online=v["online"],
        next_departure=v.get("next_departure"),
    )


@router.put("/vessels/{vessel_id}/departure")
async def set_departure(
    vessel_id: str, body: DepartureIn, _: Staff, tenant: Tenant, db: Db
) -> VesselView:
    """The next planned departure. Deliveries for the vessel must arrive before it."""
    if body.next_departure and body.next_departure < today():
        raise AppError(422, "invalid_dates", "The departure is in the past.")
    departure = str(body.next_departure) if body.next_departure else None
    vessel = await db.registry(tenant).vessels.find_one_and_update(
        {"_id": vessel_id},
        {"$set": {"next_departure": departure}},
        return_document=ReturnDocument.AFTER,
    )
    if not vessel:
        raise AppError(404, "vessel_not_found", "Vessel not found.")
    return vessel_view(vessel)


@router.post("/vessels/{vessel_id}/connectivity")
async def set_connectivity(
    vessel_id: str, body: ConnectivityIn, _: Staff, tenant: Tenant, db: Db
) -> VesselView:
    """Simulation only: switches a vessel's connection on or off."""
    registry = db.registry(tenant)
    vessel = await registry.vessels.find_one_and_update(
        {"_id": vessel_id}, {"$set": {"online": body.online}}
    )
    if not vessel:
        raise AppError(404, "vessel_not_found", "Vessel not found.")
    if body.online:
        await registry.vessel_deliveries.update_many(
            {"vessel_id": vessel_id, "status": "OFFLINE"}, {"$set": {"next_attempt_at": now()}}
        )
    return vessel_view(vessel | {"online": body.online})


@router.get("/vessels/{vessel_id}/suppliers")
async def vessel_suppliers(
    vessel_id: str, _: ClientUser, tenant: Tenant, db: Db
) -> list[VesselSupplier]:
    """What the vessel itself holds."""
    registry = db.registry(tenant)
    if not await registry.vessels.find_one({"_id": vessel_id}):
        raise AppError(404, "vessel_not_found", "Vessel not found.")
    found = registry.vessel_store.find({"vessel_id": vessel_id}).sort("supplier_id", 1)
    return [VesselSupplier(**s) async for s in found]


@router.get("/vessel-deliveries")
async def list_deliveries(_: ClientUser, tenant: Tenant, db: Db) -> list[Delivery]:
    found = db.registry(tenant).vessel_deliveries.find().sort("_id", 1)
    return [Delivery(**d) async for d in found]
