"""Transactional outbox: events are saved with the change, then published.

Each source database keeps its own outbox. The record also tracks what happened
to the event, which is what the synchronisation screen shows.

    PENDING -> PUBLISHED -> PROCESSED
                   |-> RETRYING -> PROCESSED or FAILED
    FAILED (or stuck) -> PENDING, by an authorised replay
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase

from app.databases import Databases, Sql
from app.demo_data import CLIENTS
from app.errors import AppError
from app.messaging import Event
from app.observability import correlation_id
from app.tenancy import TenantContext

STUCK_AFTER = timedelta(minutes=5)
_FIELDS = "event_id, event_type, aggregate_id, aggregate_version, correlation_id, occurred_at"


def now() -> datetime:
    return datetime.now(UTC)


def current_correlation_id() -> str:
    value = correlation_id.get()
    return value if value != "-" else uuid.uuid4().hex


async def add_event(
    database: AsyncDatabase,
    session: AsyncClientSession,
    event_type: str,
    client_id: str,
    aggregate_id: str,
    version: int,
) -> None:
    """Call inside the transaction that makes the change."""
    await database.outbox.insert_one(
        {
            "_id": str(uuid.uuid4()),
            "event_type": event_type,
            "client_id": client_id,
            "aggregate_id": aggregate_id,
            "aggregate_version": version,
            "correlation_id": current_correlation_id(),
            "occurred_at": now(),
            "status": "PENDING",
            "status_at": now(),
            "attempts": 0,
            "replays": 0,
            "error": None,
        },
        session=session,
    )


async def notify_subscribers(
    db: Databases, session, supplier_id: str, version: int, skip: str | None = None
) -> None:
    """Tells every client that uses the supplier that its shared record changed."""
    async for s in db.jcds.supplier_subscriptions.find(
        {"supplier_id": supplier_id}, session=session
    ):
        if s["client_id"] != skip:
            await add_event(
                db.jcds, session, "supplier.profile_changed", s["client_id"], supplier_id, version
            )


def add_sql_event(sql: Sql, event_type: str, aggregate_id: str, version: int) -> None:
    sql.run(
        "INSERT INTO procurement.outbox (event_id, event_type, aggregate_id, "
        "aggregate_version, correlation_id) VALUES (?, ?, ?, ?, ?)",
        str(uuid.uuid4()),
        event_type,
        aggregate_id,
        version,
        current_correlation_id(),
    )


async def add_audit(
    database: AsyncDatabase,
    session: AsyncClientSession,
    actor: str,
    action: str,
    entity: str,
    **detail: Any,
) -> None:
    await database.audit.insert_one(
        {
            "at": now(),
            "actor": actor,
            "action": action,
            "entity": entity,
            "detail": detail,
            "correlation_id": correlation_id.get(),
        },
        session=session,
    )


def add_sql_audit(sql: Sql, schema: str, actor: str, action: str, entity: str) -> None:
    table = {"procurement": "procurement.audit_log", "accounting": "accounting.audit_log"}[schema]
    sql.run(
        f"INSERT INTO {table} (actor, action, entity, correlation_id) VALUES (?, ?, ?, ?)",  # noqa: S608
        actor,
        action,
        entity,
        correlation_id.get(),
    )


def _mongo_event(record: dict, source: str) -> Event:
    return Event(
        event_id=record["_id"],
        source=source,
        **{
            k: record[k]
            for k in (
                "event_type",
                "client_id",
                "aggregate_id",
                "aggregate_version",
                "correlation_id",
                "occurred_at",
            )
        },
    )


def _outbox(db: Databases, tenant: TenantContext, source: str):
    if source not in ("registry", "jcds"):
        raise AppError(404, "event_not_found", "Event not found.")
    return (db.jcds if source == "jcds" else db.registry(tenant)).outbox


async def pending_events(db: Databases, limit: int = 100) -> list[Event]:
    events: list[Event] = []
    query = {"status": "PENDING"}
    async for record in db.jcds.outbox.find(query).sort("occurred_at", 1).limit(limit):
        events.append(_mongo_event(record, "jcds"))
    for tenant in map(TenantContext, CLIENTS):
        outbox = db.registry(tenant).outbox
        async for record in outbox.find(query).sort("occurred_at", 1).limit(limit):
            events.append(_mongo_event(record, "registry"))
        rows = await db.sql(
            tenant,
            f"SELECT TOP (?) {_FIELDS} FROM procurement.outbox WHERE status = 'PENDING' "  # noqa: S608
            "ORDER BY occurred_at",
            (limit,),
        )
        for row in rows:
            events.append(Event(client_id=tenant.client_id, source="erp", **row))
    return events


async def mark(
    db: Databases,
    event: Event,
    status: str,
    only_from: tuple[str, ...],
    attempts: int | None = None,
    error: str | None = None,
) -> bool:
    """Changes the tracked status. `only_from` stops late updates undoing newer ones."""
    tenant = TenantContext(event.client_id)
    if event.source == "erp":
        marks = ", ".join("?" * len(only_from))
        changed = await db.sql_transaction(
            tenant,
            lambda sql: sql.run(
                "UPDATE procurement.outbox SET status = ?, status_at = SYSUTCDATETIME(), "  # noqa: S608
                "error = ?, attempts = COALESCE(?, attempts) "
                f"WHERE event_id = ? AND status IN ({marks})",
                status,
                error,
                attempts,
                str(event.event_id),
                *only_from,
            ),
        )
        return changed == 1
    values: dict[str, Any] = {"status": status, "status_at": now(), "error": error}
    if attempts is not None:
        values["attempts"] = attempts
    result = await _outbox(db, tenant, event.source).update_one(
        {
            "_id": str(event.event_id),
            "client_id": event.client_id,
            "status": {"$in": list(only_from)},
        },
        {"$set": values},
    )
    return result.modified_count == 1


async def list_events(
    db: Databases, tenant: TenantContext, status: str | None, limit: int
) -> list[dict[str, Any]]:
    query: dict[str, Any] = {"client_id": tenant.client_id}
    if status:
        query["status"] = status
    found: list[dict[str, Any]] = []
    for source, database in (("registry", db.registry(tenant)), ("jcds", db.jcds)):
        async for r in database.outbox.find(query).sort("occurred_at", -1).limit(limit):
            found.append({"event_id": r.pop("_id"), "source": source} | r)
    rows = await db.sql(
        tenant,
        f"SELECT TOP (?) {_FIELDS}, status, status_at, attempts, replays, error "  # noqa: S608
        "FROM procurement.outbox WHERE ? IS NULL OR status = ? ORDER BY occurred_at DESC",
        (limit, status, status),
    )
    for row in rows:
        found.append(row | {"source": "erp"})
    return sorted(found, key=lambda e: e["occurred_at"], reverse=True)[:limit]


async def replay(
    db: Databases, tenant: TenantContext, source: str, event_id: str, actor: str
) -> None:
    """Allows a failed event, or one that has not moved for five minutes, to run again."""
    if source == "erp":

        def work(sql: Sql) -> int:
            changed = sql.run(
                "UPDATE procurement.outbox SET status = 'PENDING', replays = replays + 1, "
                "error = NULL, attempts = 0, status_at = SYSUTCDATETIME() WHERE event_id = ? "
                "AND (status = 'FAILED' OR (status IN ('PUBLISHED', 'RETRYING') "
                "AND status_at < DATEADD(MINUTE, -5, SYSUTCDATETIME())))",
                event_id,
            )
            if changed:
                add_sql_audit(sql, "procurement", actor, "EVENT_REPLAYED", event_id)
            return changed

        changed = await db.sql_transaction(tenant, work)
    else:
        result = await _outbox(db, tenant, source).update_one(
            {
                "_id": event_id,
                "client_id": tenant.client_id,
                "$or": [
                    {"status": "FAILED"},
                    {
                        "status": {"$in": ["PUBLISHED", "RETRYING"]},
                        "status_at": {"$lt": now() - STUCK_AFTER},
                    },
                ],
            },
            {
                "$set": {"status": "PENDING", "status_at": now(), "error": None, "attempts": 0},
                "$inc": {"replays": 1},
                "$push": {"replayed_by": {"actor": actor, "at": now()}},
            },
        )
        changed = result.modified_count
    if not changed:
        raise AppError(409, "replay_not_allowed", "Only failed or stuck events can be replayed.")
