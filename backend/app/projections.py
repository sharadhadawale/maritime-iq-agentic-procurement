"""Worker: builds the SQL Server records from the contact card.

Procurement and Accounting are separate targets with separate transactions and
receipts. If one fails, the event is retried and the finished one is left alone.
Each row stores the card version it came from, so repeats and late events are safe.
"""

from typing import Any

from app.databases import Databases, Sql, mongo_transaction
from app.messaging import Event
from app.outbox import add_event, add_sql_audit, now
from app.tenancy import TenantContext

PROCUREMENT, ACCOUNTING, VESSELS = "PROCUREMENT", "ACCOUNTING", "VESSELS"


class StaleRead(Exception):
    """Something changed while it was being read. The retry reads it again."""


def project_procurement(sql: Sql, card: dict[str, Any], profile: dict[str, Any]) -> bool:
    """Returns False when SQL Server already has these versions or newer ones."""
    supplier_id, version, contact = card["_id"], card["version"], card["contact"]
    profile_version = profile["profile_version"]
    current = sql.one(
        "SELECT supplier_key, source_version, profile_version FROM procurement.supplier_master "
        "WITH (UPDLOCK, HOLDLOCK) WHERE jcds_supplier_id = ?",
        supplier_id,
    )
    if current:
        behind = (version < current["source_version"], profile_version < current["profile_version"])
        ahead = (version > current["source_version"], profile_version > current["profile_version"])
        if not any(ahead):
            return False
        if any(behind):
            raise StaleRead  # One is newer and one older, so read both again.
    values = (profile["legal_name"], profile["category"], contact["name"], contact["email"])
    if current:
        sql.run(
            "UPDATE procurement.supplier_master SET legal_name = ?, category = ?, "
            "contact_name = ?, contact_email = ?, source_version = ?, profile_version = ?, "
            "updated_at = SYSUTCDATETIME() WHERE jcds_supplier_id = ?",
            *values,
            version,
            profile_version,
            supplier_id,
        )
    else:
        sql.run(
            "INSERT INTO procurement.supplier_master (legal_name, category, contact_name, "
            "contact_email, source_version, profile_version, updated_at, jcds_supplier_id) "
            "VALUES (?, ?, ?, ?, ?, ?, SYSUTCDATETIME(), ?)",
            *values,
            version,
            profile_version,
            supplier_id,
        )
    key = supplier_key(sql, supplier_id)
    # Kept but switched off, because old orders still refer to the assignment.
    sql.run("UPDATE procurement.supplier_vessel SET active = 0 WHERE supplier_key = ?", key)
    for vessel_id in card["vessel_ids"]:
        if not sql.run(
            "UPDATE procurement.supplier_vessel SET active = 1 "
            "WHERE supplier_key = ? AND vessel_id = ?",
            key,
            vessel_id,
        ):
            sql.run(
                "INSERT INTO procurement.supplier_vessel (supplier_key, vessel_id) VALUES (?, ?)",
                key,
                vessel_id,
            )
    add_sql_audit(sql, "procurement", card["updated_by"], "SUPPLIER_PROJECTED", supplier_id)
    return True


def project_accounting(sql: Sql, card: dict[str, Any], _: dict[str, Any]) -> bool:
    supplier_id, version, finance = card["_id"], card["version"], card.get("finance")
    key = supplier_key(sql, supplier_id)
    current = sql.one(
        "SELECT source_version FROM accounting.supplier_finance WITH (UPDLOCK, HOLDLOCK) "
        "WHERE supplier_key = ?",
        key,
    )
    if current and current["source_version"] >= version:
        return False
    if finance:
        _enter_account(sql, key, supplier_id, finance, current["source_version"] if current else 0)
    if current:
        sql.run(
            "UPDATE accounting.supplier_finance SET source_version = ?, "
            "updated_at = SYSUTCDATETIME() WHERE supplier_key = ?",
            version,
            key,
        )
    else:
        sql.run(
            "INSERT INTO accounting.supplier_finance (supplier_key, source_version) VALUES (?, ?)",
            key,
            version,
        )
    return True


def _enter_account(
    sql: Sql, key: int, supplier_id: str, finance: dict[str, Any], last_version: int
) -> None:
    identity = (key, finance["bank_code"], finance["account_reference"], finance["currency"])
    account = sql.one(
        "SELECT account_id, status FROM accounting.bank_account WHERE supplier_key = ? "
        "AND bank_code = ? AND account_reference = ? AND currency = ?",
        *identity,
    )
    if not account:
        sql.run(
            "INSERT INTO accounting.bank_account (supplier_key, bank_code, account_reference, "
            "currency, status, entered_by) VALUES (?, ?, ?, ?, 'PENDING', ?)",
            *identity,
            finance["entered_by"],
        )
    elif account["status"] == "REJECTED" and finance["entry"] > last_version:
        # Entered again after a rejection, so it needs a fresh decision.
        sql.run(
            "UPDATE accounting.bank_account SET status = 'PENDING', entered_by = ?, "
            "decided_by = NULL, decided_at = NULL WHERE account_id = ?",
            finance["entered_by"],
            account["account_id"],
        )
    else:
        return
    add_sql_audit(sql, "accounting", finance["entered_by"], "ACCOUNT_ENTERED", supplier_id)


def supplier_key(sql: Sql, supplier_id: str) -> int:
    row = sql.one(
        "SELECT supplier_key FROM procurement.supplier_master WHERE jcds_supplier_id = ?",
        supplier_id,
    )
    if not row:
        raise LookupError("supplier master is not ready")
    return row["supplier_key"]


async def sync_contact_card(db: Databases, event: Event) -> None:
    tenant = TenantContext(event.client_id)
    registry, supplier_id = db.registry(tenant), event.aggregate_id
    # The newest card is used, whichever version the event was sent for.
    card = await registry.contact_cards.find_one({"_id": supplier_id})
    profile = await registry.suppliers.find_one({"_id": supplier_id})
    if not card or not profile:
        raise LookupError("contact card not found")
    for target, project in ((PROCUREMENT, project_procurement), (ACCOUNTING, project_accounting)):
        receipt = {"_id": f"{supplier_id}:{target}"}
        try:
            await db.sql_transaction(tenant, lambda sql, p=project: p(sql, card, profile))
        except Exception as exc:
            await registry.sync_receipts.update_one(
                receipt,
                {
                    "$set": {
                        "supplier_id": supplier_id,
                        "target": target,
                        "last_error": type(exc).__name__,
                        "failed_at": now(),
                    },
                    "$setOnInsert": {"version": 0},
                },
                upsert=True,
            )
            raise
        await registry.sync_receipts.update_one(
            receipt,
            {
                "$set": {
                    "supplier_id": supplier_id,
                    "target": target,
                    "last_error": None,
                    "event_id": str(event.event_id),
                    "correlation_id": event.correlation_id,
                    "completed_at": now(),
                },
                "$max": {"version": card["version"]},
            },
            upsert=True,
        )
    await _add_registry_event(db, tenant, "vessel.sync_requested", supplier_id, card["version"])


async def _add_registry_event(
    db: Databases, tenant: TenantContext, event_type: str, supplier_id: str, version: int
) -> None:
    registry = db.registry(tenant)

    async def work(session):
        await add_event(registry, session, event_type, tenant.client_id, supplier_id, version)

    await mongo_transaction(registry, work)


async def receive_decision(db: Databases, event: Event) -> None:
    """Copies a JCDS decision, and the approved profile, back to the client."""
    tenant = TenantContext(event.client_id)
    decided = await db.jcds.registration_requests.find_one(
        {"_id": event.aggregate_id, "client_id": tenant.client_id}
    )
    if not decided or decided["version"] != event.aggregate_version:
        return  # A newer decision has its own event.
    last = decided["history"][-1]
    if decided["status"] == "APPROVED":
        await copy_profile(db, tenant, decided["supplier_id"])
    await db.registry(tenant).registration_requests.update_one(
        {"_id": event.aggregate_id, "jcds_version": {"$lt": decided["version"]}},
        {
            "$set": {
                "status": decided["status"],
                "supplier_id": decided["supplier_id"]
                if decided["status"] == "APPROVED"
                else None
                if decided["type"] == "NEW"
                else decided["supplier_id"],
                "jcds_version": decided["version"],
                "updated_at": now(),
            },
            "$inc": {"version": 1},
            "$push": {"history": last},
        },
    )


async def receive_profile(db: Databases, event: Event) -> None:
    await copy_profile(db, TenantContext(event.client_id), event.aggregate_id)


async def copy_profile(db: Databases, tenant: TenantContext, supplier_id: str) -> None:
    subscribed = await db.jcds.supplier_subscriptions.find_one(
        {"_id": f"{tenant.client_id}:{supplier_id}"}
    )
    supplier = await db.jcds.suppliers.find_one(
        {"_id": supplier_id}, {"tax_key": 0, "registration_key": 0, "expiry_notified": 0}
    )
    if not subscribed or not supplier:
        raise LookupError("subscription not found")
    registry = db.registry(tenant)
    current = await registry.suppliers.find_one({"_id": supplier_id})
    if not current:
        await registry.suppliers.update_one(
            {"_id": supplier_id}, {"$setOnInsert": supplier}, upsert=True
        )
    else:
        await registry.suppliers.replace_one(
            {"_id": supplier_id, "profile_version": {"$lt": supplier["profile_version"]}}, supplier
        )
    card = await registry.contact_cards.find_one({"_id": supplier_id}, {"version": 1})
    if card:
        # The card's normal route carries the new profile to SQL Server and the vessels.
        await _add_registry_event(db, tenant, "contact_card.saved", supplier_id, card["version"])
