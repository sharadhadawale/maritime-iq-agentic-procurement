"""Monitoring, controlled replay and reconciliation."""

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel

from app.databases import Databases, mongo_transaction
from app.dependencies import ClientUser, Db, Limit, Staff, Tenant
from app.outbox import add_audit, add_event, list_events, replay
from app.projections import VESSELS
from app.tenancy import TenantContext

router = APIRouter(prefix="/api/v1/sync", tags=["synchronisation"])


class EventView(BaseModel):
    event_id: str
    source: str
    event_type: str
    aggregate_id: str
    aggregate_version: int
    correlation_id: str
    occurred_at: datetime
    status: str
    attempts: int
    replays: int
    error: str | None


class Receipt(BaseModel):
    supplier_id: str
    target: str
    version: int
    completed_at: datetime | None = None
    last_error: str | None = None


class ReconciliationRow(BaseModel):
    supplier_id: str
    card_version: int | None
    procurement_version: int | None
    accounting_version: int | None
    vessel_plan_version: int | None
    vessels_waiting: int
    result: Literal["IN_SYNC", "BEHIND", "NO_CARD"]


@router.get("/events")
async def events(
    _: ClientUser,
    tenant: Tenant,
    db: Db,
    status: Literal["PENDING", "PUBLISHED", "RETRYING", "PROCESSED", "FAILED"] | None = None,
    limit: Limit = 50,
) -> list[EventView]:
    return [EventView(**e) for e in await list_events(db, tenant, status, limit)]


@router.post("/events/{source}/{event_id}/replay", status_code=202)
async def replay_event(
    source: str, event_id: str, user: Staff, tenant: Tenant, db: Db
) -> dict[str, str]:
    await replay(db, tenant, source, event_id, user.user_id)
    return {"event_id": event_id, "status": "PENDING"}


@router.get("/receipts")
async def receipts(_: ClientUser, tenant: Tenant, db: Db) -> list[Receipt]:
    found = db.registry(tenant).sync_receipts.find().sort("_id", 1)
    return [Receipt(**r) async for r in found]


async def compare(db: Databases, tenant: TenantContext) -> list[ReconciliationRow]:
    """Compares versions in MongoDB and SQL Server. It does not compare every field."""
    registry = db.registry(tenant)
    cards = {c["_id"]: c["version"] async for c in registry.contact_cards.find({}, {"version": 1})}
    waiting: dict[str, int] = {}
    async for d in registry.vessel_deliveries.find({"status": {"$ne": "DELIVERED"}}):
        waiting[d["supplier_id"]] = waiting.get(d["supplier_id"], 0) + 1
    planned = {
        r["supplier_id"]: r["version"]
        async for r in registry.sync_receipts.find({"target": VESSELS})
    }
    rows = await db.sql(
        tenant,
        "SELECT m.jcds_supplier_id, m.source_version, f.source_version AS accounting_version "
        "FROM procurement.supplier_master m "
        "LEFT JOIN accounting.supplier_finance f ON f.supplier_key = m.supplier_key",
    )
    sql: dict[str, dict[str, Any]] = {r["jcds_supplier_id"]: r for r in rows}
    result = []
    for supplier_id in sorted(cards.keys() | sql.keys()):
        card, row = cards.get(supplier_id), sql.get(supplier_id, {})
        versions = (
            row.get("source_version"),
            row.get("accounting_version"),
            planned.get(supplier_id),
        )
        same = versions == (card,) * 3 and not waiting.get(supplier_id)
        result.append(
            ReconciliationRow(
                supplier_id=supplier_id,
                card_version=card,
                procurement_version=versions[0],
                accounting_version=versions[1],
                vessel_plan_version=versions[2],
                vessels_waiting=waiting.get(supplier_id, 0),
                result="NO_CARD" if card is None else "IN_SYNC" if same else "BEHIND",
            )
        )
    return result


@router.get("/reconciliation")
async def reconciliation(_: ClientUser, tenant: Tenant, db: Db) -> list[ReconciliationRow]:
    return await compare(db, tenant)


@router.post("/reconciliation", status_code=202)
async def repair(user: Staff, tenant: Tenant, db: Db) -> dict[str, int]:
    """Sends a new event for every contact card that has not reached every target.

    A vessel that is only offline needs nothing: its delivery is already queued.
    """
    registry = db.registry(tenant)
    behind = [
        r
        for r in await compare(db, tenant)
        if r.card_version
        and (r.procurement_version, r.accounting_version, r.vessel_plan_version)
        != (r.card_version,) * 3
    ]
    for row in behind:

        async def work(session, row=row):
            await add_audit(registry, session, user.user_id, "SYNC_REQUESTED", row.supplier_id)
            await add_event(
                registry,
                session,
                "contact_card.saved",
                tenant.client_id,
                row.supplier_id,
                row.card_version,
            )

        await mongo_transaction(registry, work)
    return {"requested": len(behind)}
