"""Supplier registration.

The client's registry owns the request while it is being written. Submitting it
sends an event, and JCDS keeps its own index entry for verification and approval.
The decision travels back the same way.
"""

import re
import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from pymongo.errors import DuplicateKeyError
from rapidfuzz import fuzz

from app.databases import Databases, mongo_transaction
from app.dependencies import Approver, ClientUser, Db, JcdsUser, Staff, SupplierId, Tenant
from app.eligibility import check_transition, supplier_state, today
from app.errors import AppError
from app.messaging import Event
from app.outbox import add_audit, add_event, now
from app.tenancy import TenantContext

router = APIRouter(prefix="/api/v1")

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
Reference = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9 ./-]{2,39}$")
]
PROFILE_FIELDS = (
    "legal_name",
    "country",
    "category",
    "tax_reference",
    "registration_number",
    "certificate_expiry",
)
SIMILAR_NAME = 85  # percent; advice for the verifier only


class SupplierDetails(BaseModel):
    """What a complete new registration needs."""

    model_config = ConfigDict(extra="forbid")

    legal_name: Text
    country: Text
    category: Text
    tax_reference: Reference
    registration_number: Reference
    certificate_expiry: date


class DraftDetails(BaseModel):
    """The wizard may save an unfinished draft."""

    model_config = ConfigDict(extra="forbid")

    legal_name: Text | None = None
    country: Text | None = None
    category: Text | None = None
    tax_reference: Reference | None = None
    registration_number: Reference | None = None
    certificate_expiry: date | None = None


class DraftIn(BaseModel):
    type: Literal["NEW", "RENEWAL", "SUBSCRIPTION"]
    supplier_id: Annotated[str, Field(pattern=r"^SUP-\d{3,6}$")] | None = None
    details: DraftDetails = DraftDetails()


class DraftUpdate(BaseModel):
    expected_version: int
    details: DraftDetails


class HistoryEntry(BaseModel):
    status: str
    at: Any
    by: str
    note: str | None = None


class RegistrationRequest(BaseModel):
    request_id: str
    type: str
    status: str
    supplier_id: str | None
    legal_name: str | None
    details: dict[str, Any]
    version: int
    created_by: str
    history: list[HistoryEntry]


class JcdsRequest(RegistrationRequest):
    client_id: str
    matched_supplier_id: str | None
    similar_suppliers: list[dict[str, Any]]
    supplier_state: str | None


class DecisionIn(BaseModel):
    action: Literal["VERIFY", "APPROVE", "RETURN", "REJECT"]
    expected_version: int
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""


class ReasonIn(BaseModel):
    reason: Text


class DirectoryEntry(BaseModel):
    supplier_id: str
    legal_name: str
    country: str
    category: str
    subscribed: bool


def reference_key(value: str | None) -> str | None:
    """'SG-12 34' and 'sg1234' are the same reference."""
    return re.sub(r"[^a-z0-9]", "", value.lower()) or None if value else None


def _view(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "request_id": record["_id"],
        "legal_name": record["details"].get("legal_name"),
        **{
            k: record.get(k)
            for k in ("type", "status", "supplier_id", "details", "version", "created_by")
        },
        "history": record["history"],
    }


def _entry(status: str, by: str, note: str | None = None) -> dict[str, Any]:
    return {"status": status, "at": now(), "by": by, "note": note or None}


def _missing_message(exc: ValidationError) -> str:
    fields = sorted({str(e["loc"][0]).replace("_", " ") for e in exc.errors()})
    return f"Complete these fields first: {', '.join(fields)}."


# --- Client side


@router.get("/directory", tags=["registration"])
async def directory(_: ClientUser, tenant: Tenant, db: Db) -> list[DirectoryEntry]:
    """Approved suppliers a client may subscribe to. Other subscribers are not shown."""
    mine = {s["_id"] async for s in db.registry(tenant).suppliers.find({}, {"_id": 1})}
    found = db.jcds.suppliers.find({"status": "APPROVED"}).sort("_id", 1)
    return [
        DirectoryEntry(
            supplier_id=s["_id"],
            legal_name=s["legal_name"],
            country=s["country"],
            category=s["category"],
            subscribed=s["_id"] in mine,
        )
        async for s in found
        if supplier_state(s, today()) == "APPROVED"
    ]


@router.get("/registration-requests", tags=["registration"])
async def list_requests(_: ClientUser, tenant: Tenant, db: Db) -> list[RegistrationRequest]:
    found = db.registry(tenant).registration_requests.find().sort("updated_at", -1).limit(200)
    return [RegistrationRequest(**_view(r)) async for r in found]


@router.post("/registration-requests", status_code=201, tags=["registration"])
async def create_request(body: DraftIn, user: Staff, tenant: Tenant, db: Db) -> RegistrationRequest:
    registry = db.registry(tenant)
    if (body.type == "NEW") == (body.supplier_id is not None):
        raise AppError(
            422, "supplier_id_rule", "Give a supplier only for a renewal or subscription."
        )
    details = body.details.model_dump(mode="json", exclude_none=True)
    if body.supplier_id:
        subscribed = await registry.suppliers.find_one({"_id": body.supplier_id})
        if body.type == "RENEWAL":
            if not subscribed:
                raise AppError(404, "supplier_not_found", "Supplier not found.")
            known = {k: subscribed[k] for k in PROFILE_FIELDS if subscribed.get(k)}
            details = known | details
        else:
            supplier = await db.jcds.suppliers.find_one({"_id": body.supplier_id})
            if subscribed:
                raise AppError(409, "already_subscribed", "You already use this supplier.")
            if not supplier or supplier_state(supplier, today()) != "APPROVED":
                raise AppError(404, "supplier_not_found", "Supplier not found.")
            details = {"legal_name": supplier["legal_name"]}
    record = {
        "_id": f"REG-{uuid.uuid4().hex[:10].upper()}",
        "type": body.type,
        "supplier_id": body.supplier_id,
        "status": "DRAFT",
        "details": details,
        "version": 1,
        "jcds_version": 0,
        "created_by": user.user_id,
        "created_at": now(),
        "updated_at": now(),
        "history": [_entry("DRAFT", user.user_id)],
    }

    async def work(session):
        await registry.registration_requests.insert_one(record, session=session)
        await add_audit(registry, session, user.user_id, "REQUEST_CREATED", record["_id"])

    await mongo_transaction(registry, work)
    return RegistrationRequest(**_view(record))


async def _change_draft(
    db: Databases, tenant: TenantContext, request_id: str, actor: str, change
) -> RegistrationRequest:
    """`change` gets the record and returns the new fields. It may run more than once."""
    registry = db.registry(tenant)

    async def work(session):
        record = await registry.registration_requests.find_one({"_id": request_id}, session=session)
        if not record:
            raise AppError(404, "request_not_found", "Registration request not found.")
        if record["status"] not in ("DRAFT", "RETURNED"):
            raise AppError(409, "request_locked", "This request can no longer be changed.")
        fields = change(record)
        record |= fields | {"version": record["version"] + 1, "updated_at": now()}
        if "status" in fields:
            record["history"] = [*record["history"], _entry(fields["status"], actor)]
        await registry.registration_requests.replace_one(
            {"_id": request_id}, record, session=session
        )
        await add_audit(
            registry, session, actor, f"REQUEST_{fields.get('status', 'EDITED')}", request_id
        )
        if fields.get("status") == "SUBMITTED":
            await add_event(
                registry,
                session,
                "registration.submitted",
                tenant.client_id,
                request_id,
                record["version"],
            )
        return record

    return RegistrationRequest(**_view(await mongo_transaction(registry, work)))


@router.put("/registration-requests/{request_id}", tags=["registration"])
async def edit_request(
    request_id: str, body: DraftUpdate, user: Staff, tenant: Tenant, db: Db
) -> RegistrationRequest:
    def change(record):
        if record["version"] != body.expected_version:
            raise AppError(409, "version_conflict", "Someone else changed this. Reload it first.")
        if record["type"] == "SUBSCRIPTION":
            raise AppError(409, "request_locked", "A subscription has no details to edit.")
        return {"details": body.details.model_dump(mode="json", exclude_none=True)}

    return await _change_draft(db, tenant, request_id, user.user_id, change)


@router.post("/registration-requests/{request_id}/submit", tags=["registration"])
async def submit_request(
    request_id: str, user: Staff, tenant: Tenant, db: Db
) -> RegistrationRequest:
    def change(record):
        if record["type"] != "SUBSCRIPTION":
            try:
                details = SupplierDetails(**record["details"])
            except ValidationError as exc:
                raise AppError(422, "incomplete_request", _missing_message(exc)) from exc
            if details.certificate_expiry <= today():
                raise AppError(
                    422, "certificate_expired", "The certificate must expire in the future."
                )
        return {"status": "SUBMITTED"}

    return await _change_draft(db, tenant, request_id, user.user_id, change)


@router.post("/registration-requests/{request_id}/withdraw", tags=["registration"])
async def withdraw_request(
    request_id: str, user: Staff, tenant: Tenant, db: Db
) -> RegistrationRequest:
    return await _change_draft(
        db, tenant, request_id, user.user_id, lambda _: {"status": "WITHDRAWN"}
    )


# --- JCDS side


async def _exact_match(db: Databases, details: dict[str, Any], session) -> dict[str, Any] | None:
    keys = [
        {field: reference_key(details.get(name))}
        for field, name in (
            ("tax_key", "tax_reference"),
            ("registration_key", "registration_number"),
        )
        if details.get(name)
    ]
    return await db.jcds.suppliers.find_one({"$or": keys}, session=session)


async def _similar(db: Databases, name: str, exclude: set[str | None]) -> list[dict[str, Any]]:
    scored = [
        {
            "supplier_id": s["_id"],
            "legal_name": s["legal_name"],
            "similarity": round(fuzz.token_sort_ratio(name.lower(), s["legal_name"].lower())),
        }
        async for s in db.jcds.suppliers.find({}, {"legal_name": 1})
        if s["_id"] not in exclude
    ]
    close = [s for s in scored if s["similarity"] >= SIMILAR_NAME]
    return sorted(close, key=lambda s: -s["similarity"])[:5]


async def _is_free(jcds, supplier: dict[str, Any] | None, request_id: str, session) -> bool:
    """True when nobody else's open request or approval depends on this supplier."""
    if not supplier or supplier["status"] not in ("PENDING_VERIFICATION", "REJECTED"):
        return False
    other = {
        "_id": {"$ne": request_id},
        "supplier_id": supplier["_id"],
        "status": {"$in": ["SUBMITTED", "VERIFIED"]},
    }
    return not await jcds.registration_requests.find_one(other, session=session)


async def receive_submission(db: Databases, event: Event) -> None:
    """Worker: copies a submitted request into the JCDS index."""
    tenant = TenantContext(event.client_id)
    record = await db.registry(tenant).registration_requests.find_one({"_id": event.aggregate_id})
    if not record or record["version"] != event.aggregate_version:
        return  # Superseded by a newer version, which has its own event.
    jcds, details = db.jcds, record["details"]

    async def work(session):
        existing = await jcds.registration_requests.find_one(
            {"_id": record["_id"]}, session=session
        )
        if existing and existing["client_version"] >= record["version"]:
            return
        supplier_id = record["supplier_id"] or (existing or {}).get("supplier_id")
        matched = None
        if record["type"] == "NEW":
            keys = {
                "tax_key": reference_key(details["tax_reference"]),
                "registration_key": reference_key(details["registration_number"]),
            }
            match = await _exact_match(db, details, session)
            if match and not await _is_free(jcds, match, record["_id"], session):
                matched, supplier_id = match["_id"], None
            else:
                own = match or await jcds.suppliers.find_one({"_id": supplier_id}, session=session)
                free = await _is_free(jcds, own, record["_id"], session)
                supplier_id = own["_id"] if free else None
                if not supplier_id:
                    counter = await jcds.counters.find_one_and_update(
                        {"_id": "supplier"}, {"$inc": {"value": 1}}, session=session, upsert=True
                    )
                    supplier_id = f"SUP-{counter['value'] + 1:03d}"
                await jcds.suppliers.update_one(
                    {"_id": supplier_id},
                    {
                        "$set": {k: details[k] for k in PROFILE_FIELDS}
                        | keys
                        | {"status": "PENDING_VERIFICATION", "possible_duplicate_of": None},
                        "$setOnInsert": {"profile_version": 0},
                    },
                    upsert=True,
                    session=session,
                )
        similar = []
        if record["type"] == "NEW":
            similar = await _similar(db, details["legal_name"], {supplier_id, matched})
        history = (existing or {}).get("history", [])
        await jcds.registration_requests.replace_one(
            {"_id": record["_id"]},
            {
                "client_id": tenant.client_id,
                "client_version": record["version"],
                "type": record["type"],
                "supplier_id": supplier_id,
                "matched_supplier_id": matched,
                "similar_suppliers": similar,
                "status": "SUBMITTED",
                "details": details,
                "version": (existing or {}).get("version", 0) + 1,
                "created_by": record["created_by"],
                "updated_at": now(),
                "history": [*history, _entry("SUBMITTED", record["created_by"])],
            },
            upsert=True,
            session=session,
        )
        await add_audit(jcds, session, "sync-worker", "REQUEST_RECEIVED", record["_id"])

    # Two clients may register the same company at once. The unique index lets one
    # win; the retry then finds the winner as an exact match.
    try:
        await mongo_transaction(jcds, work)
    except DuplicateKeyError:
        await mongo_transaction(jcds, work)


async def _jcds_view(db: Databases, record: dict[str, Any]) -> JcdsRequest:
    supplier_id = record["matched_supplier_id"] or record["supplier_id"]
    supplier = await db.jcds.suppliers.find_one({"_id": supplier_id})
    return JcdsRequest(
        **_view(record),
        client_id=record["client_id"],
        matched_supplier_id=record["matched_supplier_id"],
        similar_suppliers=record["similar_suppliers"],
        supplier_state=supplier_state(supplier, today()) if supplier else None,
    )


@router.get("/jcds/registration-requests", tags=["jcds"])
async def list_jcds_requests(
    user: JcdsUser, db: Db, status: str | None = None
) -> list[JcdsRequest]:
    query: dict[str, Any] = {"client_id": {"$in": sorted(user.clients)}}
    if status:
        query["status"] = status
    found = db.jcds.registration_requests.find(query).sort("updated_at", -1).limit(200)
    return [await _jcds_view(db, r) async for r in found]


async def _notify_subscribers(
    db: Databases, session, supplier_id: str, version: int, skip: str | None = None
) -> None:
    async for s in db.jcds.supplier_subscriptions.find(
        {"supplier_id": supplier_id}, session=session
    ):
        if s["client_id"] != skip:
            await add_event(
                db.jcds, session, "supplier.profile_changed", s["client_id"], supplier_id, version
            )


async def _approve(db: Databases, session, record: dict[str, Any]) -> str:
    """Applies an approved request to the shared supplier. Returns the supplier id."""
    jcds, client_id = db.jcds, record["client_id"]
    supplier_id = record["matched_supplier_id"] or record["supplier_id"]
    supplier = await jcds.suppliers.find_one({"_id": supplier_id}, session=session)
    version = supplier["profile_version"] + 1
    if record["type"] == "RENEWAL":
        if supplier["status"] != "APPROVED":
            raise AppError(
                409, "supplier_not_approved", f"The supplier is {supplier['status'].lower()}."
            )
        changes = {k: record["details"][k] for k in PROFILE_FIELDS}
        changes |= {
            "tax_key": reference_key(changes["tax_reference"]),
            "registration_key": reference_key(changes["registration_number"]),
        }
    elif record["type"] == "SUBSCRIPTION" or record["matched_supplier_id"]:
        # The shared profile stays as it is; the client is only added to it.
        if supplier_state(supplier, today()) != "APPROVED":
            raise AppError(
                409, "supplier_not_approved", "The existing supplier is not currently approved."
            )
        changes = None
    else:
        check_transition(supplier["status"], "APPROVED")
        changes = {"status": "APPROVED"}
        await jcds.portal_users.update_one(
            {"_id": f"portal.{supplier_id.lower()}"},
            {"$set": {"name": f"{supplier['legal_name']} (portal)", "supplier_id": supplier_id}},
            upsert=True,
            session=session,
        )
    if changes:
        await jcds.suppliers.update_one(
            {"_id": supplier_id}, {"$set": changes | {"profile_version": version}}, session=session
        )
        await _notify_subscribers(db, session, supplier_id, version, skip=client_id)
    await jcds.supplier_subscriptions.update_one(
        {"_id": f"{client_id}:{supplier_id}"},
        {"$set": {"client_id": client_id, "supplier_id": supplier_id}},
        upsert=True,
        session=session,
    )
    return supplier_id


@router.post("/jcds/registration-requests/{request_id}/decision", tags=["jcds"])
async def decide(request_id: str, body: DecisionIn, user: JcdsUser, db: Db) -> JcdsRequest:
    jcds = db.jcds
    role_for = {"SUBMITTED": "jcds_verifier", "VERIFIED": "jcds_approver"}

    async def work(session):
        record = await jcds.registration_requests.find_one(
            {"_id": request_id, "client_id": {"$in": sorted(user.clients)}}, session=session
        )
        if not record:
            raise AppError(404, "request_not_found", "Registration request not found.")
        if record["version"] != body.expected_version:
            raise AppError(409, "version_conflict", "Someone else changed this. Reload it first.")
        status = record["status"]
        if status not in role_for or (body.action, status) in {
            ("VERIFY", "VERIFIED"),
            ("APPROVE", "SUBMITTED"),
        }:
            raise AppError(409, "invalid_request_state", f"The request is {status.lower()}.")
        if role_for[status] not in user.roles:
            raise AppError(403, "role_not_allowed", "Your role does not allow this.")
        if user.user_id in (record["created_by"], record.get("verified_by")):
            raise AppError(403, "second_person_required", "A different person must decide this.")
        if body.action in ("RETURN", "REJECT") and len(body.reason) < 3:
            raise AppError(422, "reason_required", "Give a reason.")

        target = {
            "VERIFY": "VERIFIED",
            "APPROVE": "APPROVED",
            "RETURN": "RETURNED",
            "REJECT": "REJECTED",
        }[body.action]
        record |= {"status": target, "version": record["version"] + 1, "updated_at": now()}
        record["history"] = [*record["history"], _entry(target, user.user_id, body.reason)]
        own_new_supplier = record["type"] == "NEW" and not record["matched_supplier_id"]
        if body.action == "VERIFY":
            record["verified_by"] = user.user_id
            if own_new_supplier:
                await _move_supplier(db, session, record["supplier_id"], "PENDING_APPROVAL")
        elif body.action == "APPROVE":
            record["supplier_id"] = await _approve(db, session, record)
        else:
            record.pop("verified_by", None)
            if own_new_supplier:
                # A rejected renewal never reaches here, so the approved profile is safe.
                back = "REJECTED" if body.action == "REJECT" else "PENDING_VERIFICATION"
                await _move_supplier(db, session, record["supplier_id"], back)
        await jcds.registration_requests.replace_one({"_id": request_id}, record, session=session)
        await add_audit(
            jcds, session, user.user_id, f"REQUEST_{target}", request_id, reason=body.reason
        )
        if body.action != "VERIFY":
            await add_event(
                jcds,
                session,
                "registration.decided",
                record["client_id"],
                request_id,
                record["version"],
            )
        return record

    try:
        return await _jcds_view(db, await mongo_transaction(jcds, work))
    except DuplicateKeyError as exc:
        raise AppError(
            409, "duplicate_reference", "Another supplier already uses these references."
        ) from exc


async def _move_supplier(db: Databases, session, supplier_id: str, target: str) -> None:
    supplier = await db.jcds.suppliers.find_one({"_id": supplier_id}, session=session)
    if supplier["status"] != target:
        check_transition(supplier["status"], target)
        await db.jcds.suppliers.update_one(
            {"_id": supplier_id}, {"$set": {"status": target}}, session=session
        )


async def _set_blacklist(
    db: Databases, supplier_id: str, actor: str, reason: str, target: str
) -> dict[str, str]:
    jcds = db.jcds

    async def work(session):
        supplier = await jcds.suppliers.find_one({"_id": supplier_id}, session=session)
        if not supplier:
            raise AppError(404, "supplier_not_found", "Supplier not found.")
        check_transition(supplier["status"], target)
        version = supplier["profile_version"] + 1
        await jcds.suppliers.update_one(
            {"_id": supplier_id},
            {
                "$set": {
                    "status": target,
                    "profile_version": version,
                    "blacklisted_on": str(today()) if target == "BLACKLISTED" else None,
                }
            },
            session=session,
        )
        await add_audit(jcds, session, actor, f"SUPPLIER_{target}", supplier_id, reason=reason)
        await _notify_subscribers(db, session, supplier_id, version)

    await mongo_transaction(jcds, work)
    return {"supplier_id": supplier_id, "status": target}


@router.get("/jcds/suppliers", tags=["jcds"])
async def list_jcds_suppliers(_: JcdsUser, db: Db) -> list[dict[str, Any]]:
    found = db.jcds.suppliers.find({}, {"tax_key": 0, "registration_key": 0}).sort("_id", 1)
    return [
        {"supplier_id": s.pop("_id"), "state": supplier_state(s, today())} | s async for s in found
    ]


@router.post("/jcds/suppliers/{supplier_id}/blacklist", tags=["jcds"])
async def blacklist(supplier_id: SupplierId, body: ReasonIn, user: Approver, db: Db):
    return await _set_blacklist(db, supplier_id, user.user_id, body.reason, "BLACKLISTED")


@router.post("/jcds/suppliers/{supplier_id}/reinstate", tags=["jcds"])
async def reinstate(supplier_id: SupplierId, body: ReasonIn, user: Approver, db: Db):
    return await _set_blacklist(db, supplier_id, user.user_id, body.reason, "APPROVED")


async def notify_expired(db: Databases) -> None:
    """Worker: a certificate expires without anyone acting, so tell the subscribers once."""
    query = {"status": "APPROVED", "certificate_expiry": {"$lt": str(today())}}
    async for supplier in db.jcds.suppliers.find(query):
        if supplier.get("expiry_notified") == supplier["certificate_expiry"]:
            continue

        async def work(session, supplier=supplier):
            version = supplier["profile_version"] + 1
            changed = await db.jcds.suppliers.update_one(
                {"_id": supplier["_id"], "profile_version": supplier["profile_version"]},
                {
                    "$set": {
                        "expiry_notified": supplier["certificate_expiry"],
                        "profile_version": version,
                    }
                },
                session=session,
            )
            if changed.modified_count:
                await _notify_subscribers(db, session, supplier["_id"], version)

        await mongo_transaction(db.jcds, work)
