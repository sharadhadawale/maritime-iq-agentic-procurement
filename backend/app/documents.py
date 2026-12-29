"""Supplier documents: upload, background processing, evidence and human review.

A document belongs to one client and to a supplier or registration request of that
client. The file, its text and its drafts all stay in that client's own database.

    RECEIVED -> PROCESSING -> NEEDS_REVIEW -> ACCEPTED or REJECTED
                         |-> FAILED -> RECEIVED, when someone asks to try again
    ACCEPTED -> WITHDRAWN, when it must no longer be used as evidence

Accepting a draft confirms what the document says. It never changes the registry.
"""

import asyncio
import hashlib
import re
import threading
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from pymongo.errors import DuplicateKeyError

from app.config import Settings
from app.databases import Databases, mongo_transaction
from app.demo_data import CLIENT_ROLES, JCDS_ROLES
from app.dependencies import Db, Staff, Tenant
from app.eligibility import today
from app.errors import AppError
from app.extraction import (
    KINDS,
    SCHEMA_VERSION,
    ExtractedField,
    Extraction,
    Issue,
    Kind,
    Unreadable,
    correct,
    extract,
    find_issues,
)
from app.messaging import Event
from app.model_gateway import FieldFinder
from app.names import reference_key
from app.observability import step
from app.outbox import add_audit, add_event, now
from app.parsing import PARSER_VERSION, Page, Parsed, ParseError, file_type, parse
from app.security import Principal, require_role
from app.tenancy import TenantContext

router = APIRouter(prefix="/api/v1", tags=["documents"])
Reader = Annotated[Principal, Depends(require_role(*CLIENT_ROLES, *JCDS_ROLES))]
OwnerId = Annotated[str, Query(pattern=r"^(SUP-\d{3,6}|REG-[A-Z0-9]{3,20})$")]
DocumentId = Annotated[str, Query(pattern=r"^DOC-[A-F0-9]{10}$")]

FILE_TYPES = {
    "pdf": ("application/pdf", (".pdf",)),
    "png": ("image/png", (".png",)),
    "jpg": ("image/jpeg", (".jpg", ".jpeg")),
}
LINKED_TO_RFQ = ("QUOTATION", "TECHNICAL_SPECIFICATION")
FAILURES = {
    "CORRUPT": "The file is damaged and cannot be opened.",
    "PASSWORD_PROTECTED": "The file is password protected. Upload one without a password.",
    "TOO_MANY_PAGES": "The file has too many pages.",
    "NO_TEXT": "The file contains nothing to read.",
    "UNREADABLE_SCAN": "Text recognition found nothing readable. Upload a clearer scan.",
    "OCR_UNAVAILABLE": "This is a scan, and text recognition is not installed.",
    "TOOK_TOO_LONG": "Reading the file took too long.",
    "OWNER_NOT_AVAILABLE": "The supplier or request is no longer available to this client.",
}
# A person must correct these before accepting. The other issues need a reason.
MUST_CORRECT = {"INCOMPLETE", "INVALID", "AMBIGUOUS", "CONFLICT"}
_parsers = threading.Semaphore(2)  # Reading a scan uses much memory.


class Review(BaseModel):
    decision: Literal["ACCEPT", "REJECT"]
    by: str
    at: datetime
    reason: str
    corrected: list[str]


class EvidenceField(ExtractedField):
    document_id: str


class DocumentSummary(BaseModel):
    document_id: str
    owner_id: str
    kind: Kind
    kind_label: str
    filename: str
    version: int
    status: str
    uploaded_by: str
    uploaded_at: datetime
    rfq_id: str | None
    superseded_by: str | None
    issue_count: int


class DocumentView(DocumentSummary):
    record_version: int
    sha256: str
    size: int
    failure: str | None
    read_by: str | None = Field(description="TEXT, OCR or MIXED")
    page_count: int | None
    bank_lines_removed: int
    from_cache: bool
    model: str | None = Field(description="The model asked about gaps, if any")
    fields: list[EvidenceField]
    issues: list[Issue]
    review: Review | None
    can_review: bool
    can_withdraw: bool
    can_download: bool


class KindInfo(BaseModel):
    kind: str
    label: str
    commercial: bool
    linked_to_rfq: bool


class DocumentRules(BaseModel):
    kinds: list[KindInfo]
    file_types: list[str]
    max_upload_mb: int
    max_pages: int


class WithdrawIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int
    decision: Literal["ACCEPT", "REJECT"]
    corrections: dict[str, Annotated[str, Field(max_length=5000)]] = {}
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""


# --- Who may do what


def _may_read(user: Principal, kind: str) -> bool:
    """JCDS serves both clients, so it never sees a client's prices."""
    return bool(user.roles & set(CLIENT_ROLES)) or not KINDS[kind].commercial


def _may_review(user: Principal, record: dict[str, Any]) -> bool:
    role = "po_approver" if KINDS[record["kind"]].commercial else "jcds_verifier"
    return role in user.roles and user.user_id != record["uploaded_by"]


def _may_download(user: Principal, record: dict[str, Any]) -> bool:
    """The original still holds any bank details that were removed from the text.

    Until a file has been read, nobody knows whether it holds any.
    """
    if record["read_by"] and not record["bank_lines_removed"]:
        return True
    return "finance" in user.roles or user.user_id == record["uploaded_by"]


async def _owner(db: Databases, tenant: TenantContext, owner_id: str) -> dict[str, Any] | None:
    """The approved record, or the request's own details, if this client has the owner."""
    registry = db.registry(tenant)
    if owner_id.startswith("SUP-"):
        if not await registry.suppliers.find_one({"_id": owner_id}, {"_id": 1}):
            return None
        return await db.jcds.suppliers.find_one({"_id": owner_id})
    request = await registry.registration_requests.find_one({"_id": owner_id})
    if not request or request["status"] in ("WITHDRAWN", "REJECTED"):
        return None
    return {"_id": request["supplier_id"]} | request["details"]


async def owner_ids(db: Databases, tenant: TenantContext, supplier_id: str) -> list[str]:
    """Documents sent with a registration count for the supplier it became."""
    query = {"supplier_id": supplier_id, "status": "APPROVED"}
    requests = db.registry(tenant).registration_requests.find(query, {"_id": 1})
    return [supplier_id, *[r["_id"] async for r in requests]]


async def _load(db: Databases, tenant: TenantContext, user: Principal, document_id: str):
    record = await db.registry(tenant).documents.find_one({"_id": document_id})
    if not record or not _may_read(user, record["kind"]):
        raise AppError(404, "document_not_found", "Document not found.")
    if not await _owner(db, tenant, record["owner_id"]):
        raise AppError(404, "document_not_found", "Document not found.")
    return record


def _summary(r: dict[str, Any]) -> dict[str, Any]:
    same = ("owner_id", "kind", "filename", "version", "status", "uploaded_by", "uploaded_at")
    return {k: r[k] for k in same} | {
        "document_id": r["_id"],
        "kind_label": KINDS[r["kind"]].label,
        "rfq_id": r["rfq_id"],
        "superseded_by": r["superseded_by"],
        "issue_count": len(r["issues"]),
    }


def _view(r: dict[str, Any], user: Principal) -> DocumentView:
    same = ("record_version", "sha256", "size", "read_by", "page_count", "bank_lines_removed")
    return DocumentView(
        **_summary(r),
        **{k: r[k] for k in (*same, "from_cache", "model", "issues", "review")},
        failure=FAILURES.get(r["failure"], r["failure"]),
        fields=[EvidenceField(document_id=r["_id"], **f) for f in r["fields"]],
        can_review=r["status"] == "NEEDS_REVIEW" and _may_review(user, r),
        can_withdraw=r["status"] == "ACCEPTED" and _may_review(user, r),
        can_download=_may_download(user, r),
    )


# --- Upload


async def _read_body(request: Request, limit: int) -> bytes:
    """Stops at the limit instead of loading an oversized file first."""
    too_large = AppError(413, "file_too_large", f"The file is larger than {limit >> 20} MB.")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_large
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise too_large
    return bytes(body)


def _check_file(content: bytes, filename: str) -> str:
    if not content:
        raise AppError(422, "empty_file", "The file is empty.")
    kind = file_type(content)
    if not kind or not filename.lower().endswith(FILE_TYPES[kind][1]):
        raise AppError(
            415, "file_type_not_allowed", "Upload a PDF, PNG or JPEG whose name matches its type."
        )
    return kind


async def _check_rfq(db: Databases, tenant: TenantContext, rfq_id: str, owner_id: str) -> None:
    rows = await db.sql(
        tenant,
        "SELECT 1 AS ok FROM procurement.rfq_invitation i JOIN procurement.supplier_master m "
        "ON m.supplier_key = i.supplier_key WHERE i.rfq_id = ? AND m.jcds_supplier_id = ?",
        (rfq_id, owner_id),
    )
    if not rows:
        raise AppError(422, "supplier_not_invited", "The supplier was not invited to that RFQ.")


@router.get("/document-rules")
async def document_rules(_: Reader, request: Request) -> DocumentRules:
    settings: Settings = request.app.state.settings
    return DocumentRules(
        kinds=[
            KindInfo(
                kind=k, label=v.label, commercial=v.commercial, linked_to_rfq=k in LINKED_TO_RFQ
            )
            for k, v in KINDS.items()
        ],
        file_types=[e for _, extensions in FILE_TYPES.values() for e in extensions],
        max_upload_mb=settings.max_upload_mb,
        max_pages=settings.max_pages,
    )


@router.post(
    "/documents",
    status_code=202,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                media: {"schema": {"type": "string", "format": "binary"}}
                for media, _ in FILE_TYPES.values()
            },
        }
    },
)
async def upload_document(
    request: Request,
    user: Staff,
    tenant: Tenant,
    db: Db,
    owner_id: OwnerId,
    kind: Kind,
    filename: Annotated[str, Query(min_length=5, max_length=120)],
    replaces: DocumentId | None = None,
    rfq_id: Annotated[str | None, Query(pattern=r"^RFQ-\d{5,}$")] = None,
) -> DocumentView:
    """The request body is the file itself. Reading it happens in the background."""
    registry = db.registry(tenant)
    if not await _owner(db, tenant, owner_id):
        raise AppError(404, "owner_not_found", "Supplier or registration request not found.")
    if rfq_id:
        if kind not in LINKED_TO_RFQ:
            raise AppError(
                422, "rfq_not_allowed", "Only quotations and specifications belong to an RFQ."
            )
        await _check_rfq(db, tenant, rfq_id, owner_id)
    content = await _read_body(request, db.settings.max_upload_mb << 20)
    # Only letters, digits and simple punctuation: the name is shown to other people.
    filename = re.sub(r"[^\w .()-]", "_", filename)
    file_kind = _check_file(content, filename)

    document_id = f"DOC-{uuid.uuid4().hex[:10].upper()}"
    sha256 = hashlib.sha256(content).hexdigest()
    same = {"owner_id": owner_id, "kind": kind, "sha256": sha256, "rfq_id": rfq_id}
    if existing := await registry.documents.find_one(same, {"_id": 1}):
        raise AppError(
            409, "duplicate_document", f"This file was already uploaded as {existing['_id']}."
        )
    series_id, version = document_id, 1
    if replaces:
        previous = await registry.documents.find_one(
            {"_id": replaces, "owner_id": owner_id, "kind": kind}
        )
        if not previous:
            raise AppError(404, "document_not_found", "The document to replace was not found.")
        series_id, rfq_id = previous["series_id"], rfq_id or previous["rfq_id"]
        latest = await registry.documents.find_one({"series_id": series_id}, sort=[("version", -1)])
        version = latest["version"] + 1
    record = same | {
        "_id": document_id,
        "rfq_id": rfq_id,
        "file_type": file_kind,
        "filename": filename,
        "size": len(content),
        "series_id": series_id,
        "version": version,
        "superseded_by": None,
        "status": "RECEIVED",
        "run": 1,
        "record_version": 1,
        "uploaded_by": user.user_id,
        "uploaded_at": now(),
        **_unread(),
    }

    async def work(session):
        await registry.documents.insert_one(record, session=session)
        await add_audit(registry, session, user.user_id, "DOCUMENT_UPLOADED", document_id)
        await add_event(registry, session, "document.received", tenant.client_id, document_id, 1)

    # Stored by content, so the same file is kept once per client.
    await registry.document_files.update_one(
        {"_id": sha256}, {"$setOnInsert": {"content": content}}, upsert=True
    )
    try:
        await mongo_transaction(registry, work)
    except DuplicateKeyError as exc:
        raise AppError(
            409, "duplicate_document", "This file or version was uploaded a moment ago."
        ) from exc
    return _view(record, user)


def _unread() -> dict[str, Any]:
    return {
        "failure": None,
        "read_by": None,
        "page_count": None,
        "bank_lines_removed": 0,
        "parse_key": None,
        "from_cache": False,
        "model": None,
        "fields": [],
        "issues": [],
        "review": None,
    }


# --- Processing, in the worker


def _parse_key(
    tenant: TenantContext, record: dict[str, Any], settings: Settings, model: str
) -> str:
    """Everything that can change the result, plus the client."""
    configuration = f"parser{PARSER_VERSION};dpi{settings.ocr_dpi};{record['kind']};{model}"
    return tenant.cache_key(
        record["sha256"], str(record["version"]), f"schema{SCHEMA_VERSION}", configuration
    )


async def _all_issues(
    db: Databases,
    tenant: TenantContext,
    record: dict[str, Any],
    owner: dict[str, Any],
    fields: list[ExtractedField],
) -> list[Issue]:
    source = "registry" if record["owner_id"].startswith("SUP-") else "registration request"
    issues = find_issues(fields, owner, source, today())
    related = {record["owner_id"]}
    if owner["_id"]:
        related |= set(await owner_ids(db, tenant, owner["_id"]))
    other = {"sha256": record["sha256"], "owner_id": {"$nin": sorted(related)}}
    if await db.registry(tenant).documents.find_one(other, {"_id": 1}):
        message = "The same file was also uploaded for another supplier."
        issues.append(Issue(code="SAME_FILE_ELSEWHERE", message=message))
    number = next((f.value for f in fields if f.name == "registration_number"), None)
    if number:
        clash = {"registration_key": reference_key(number), "_id": {"$ne": owner["_id"]}}
        if await db.jcds.suppliers.find_one(clash, {"_id": 1}):
            # Which company it is stays private: this client may not know it.
            message = "Another registered company already uses this number."
            issues.append(
                Issue(code="NUMBER_USED_ELSEWHERE", field="registration_number", message=message)
            )
    return issues


async def process_document(db: Databases, event: Event, model: FieldFinder) -> None:
    """Reads one document. Safe to repeat: a finished run is never done again."""
    tenant = TenantContext(event.client_id)
    registry = db.registry(tenant)
    current = {
        "_id": event.aggregate_id,
        "run": event.aggregate_version,
        "status": {"$in": ["RECEIVED", "PROCESSING"]},
    }
    record = await registry.documents.find_one_and_update(
        current, {"$set": {"status": "PROCESSING"}}
    )
    if not record:
        return

    async def finish(changes: dict[str, Any]) -> None:
        async def work(session):
            done = await registry.documents.update_one(
                current, {"$set": changes, "$inc": {"record_version": 1}}, session=session
            )
            if done.modified_count:
                action = f"DOCUMENT_{changes['status']}"
                await add_audit(registry, session, "sync-worker", action, record["_id"])

        await mongo_transaction(registry, work)

    # Checked before the cache is read: a result is only for those who may have it now.
    owner = await _owner(db, tenant, record["owner_id"])
    if not owner:
        await finish({"status": "FAILED", "failure": "OWNER_NOT_AVAILABLE"})
        return
    key = _parse_key(tenant, record, db.settings, model.name)
    stored = await registry.parsed_documents.find_one({"_id": key, "complete": True})
    if not stored:
        file = await registry.document_files.find_one({"_id": record["sha256"]})

        def read() -> Parsed:
            with _parsers:
                return parse(bytes(file["content"]), db.settings)

        try:
            with step("parse document") as traced:
                parsed = await asyncio.to_thread(read)
                traced.set_attribute("app.pages", len(parsed.pages))
                traced.set_attribute("app.method", parsed.method)
        except ParseError as exc:
            await finish({"status": "FAILED", "failure": exc.code})
            return
        with step("extract fields") as traced:
            extraction = await extract(tenant.client_id, record["kind"], parsed, model)
            traced.set_attribute("app.model_used", extraction.model_used)
        # The search index is built from these pages.
        stored = {
            "sha256": record["sha256"],
            "source_version": record["version"],
            "parser_version": PARSER_VERSION,
            "schema_version": SCHEMA_VERSION,
            "parsed_at": now(),
            "parsed": parsed.model_dump(),
            "extraction": extraction.model_dump(),
            "model": model.name if extraction.model_used else None,
            # A failed model call is not a result, so the next run asks again.
            "complete": not extraction.model_failed,
        }
        await registry.parsed_documents.replace_one({"_id": key}, stored, upsert=True)
        from_cache = False
    else:
        from_cache = True
    extraction = Extraction(**stored["extraction"])
    issues = await _all_issues(db, tenant, record, owner, extraction.fields)
    if extraction.model_failed:
        message = "The language model was not available. Only the rules were used."
        issues.append(Issue(code="MODEL_UNAVAILABLE", message=message))
    parsed = stored["parsed"]
    await finish(
        {
            "status": "NEEDS_REVIEW",
            "failure": None,
            "read_by": parsed["method"],
            "page_count": len(parsed["pages"]),
            "bank_lines_removed": parsed["bank_lines_removed"],
            "parse_key": key,
            "from_cache": from_cache,
            "model": stored["model"],
            "fields": [f.model_dump() for f in extraction.fields],
            "issues": [i.model_dump() for i in issues],
        }
    )


# --- Reading and review


@router.get("/documents")
async def list_documents(
    user: Reader,
    tenant: Tenant,
    db: Db,
    owner_id: OwnerId | None = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
) -> list[DocumentSummary]:
    registry = db.registry(tenant)
    query: dict[str, Any] = {"kind": {"$in": [k for k in KINDS if _may_read(user, k)]}}
    if owner_id:
        query["owner_id"] = owner_id
    if status:
        query["status"] = status
    found = registry.documents.find(query).sort("uploaded_at", -1).limit(200)
    return [DocumentSummary(**_summary(r)) async for r in found]


@router.get("/documents/{document_id}")
async def get_document(document_id: str, user: Reader, tenant: Tenant, db: Db) -> DocumentView:
    return _view(await _load(db, tenant, user, document_id), user)


@router.get("/documents/{document_id}/pages")
async def get_pages(document_id: str, user: Reader, tenant: Tenant, db: Db) -> list[Page]:
    """The stored text, without bank details."""
    record = await _load(db, tenant, user, document_id)
    if not record["parse_key"]:
        return []
    stored = await db.registry(tenant).parsed_documents.find_one({"_id": record["parse_key"]})
    return [Page(**p) for p in stored["parsed"]["pages"]]


@router.get("/documents/{document_id}/file")
async def download(document_id: str, user: Reader, tenant: Tenant, db: Db) -> Response:
    record = await _load(db, tenant, user, document_id)
    if not _may_download(user, record):
        raise AppError(
            403, "download_not_allowed", "The original may hold bank details. Ask Finance."
        )
    file = await db.registry(tenant).document_files.find_one({"_id": record["sha256"]})
    # Always a download with a name of ours, so a browser never opens it as a page.
    name = f"{document_id}.{record['file_type']}"
    return Response(
        bytes(file["content"]),
        media_type=FILE_TYPES[record["file_type"]][0],
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.post("/documents/{document_id}/process-again", status_code=202)
async def process_again(document_id: str, user: Reader, tenant: Tenant, db: Db) -> DocumentView:
    """For a failure that may have passed, such as a model that was not available."""
    registry = db.registry(tenant)
    await _load(db, tenant, user, document_id)

    async def work(session):
        record = await registry.documents.find_one({"_id": document_id}, session=session)
        if "client_staff" not in user.roles and not _may_review(user, record):
            raise AppError(403, "role_not_allowed", "Your role does not allow this.")
        if record["status"] not in ("FAILED", "NEEDS_REVIEW"):
            raise AppError(409, "invalid_document_state", "This document cannot be read again now.")
        record |= _unread() | {
            "status": "RECEIVED",
            "run": record["run"] + 1,
            "record_version": record["record_version"] + 1,
        }
        await registry.documents.replace_one({"_id": document_id}, record, session=session)
        await add_audit(registry, session, user.user_id, "DOCUMENT_READ_AGAIN", document_id)
        await add_event(
            registry, session, "document.received", tenant.client_id, document_id, record["run"]
        )
        return record

    return _view(await mongo_transaction(registry, work), user)


def _apply(fields: list[ExtractedField], corrections: dict[str, str]) -> list[ExtractedField]:
    unknown = set(corrections) - {f.name for f in fields}
    if unknown:
        raise AppError(422, "unknown_field", f"Unknown field: {', '.join(sorted(unknown))}.")
    changed = []
    for field in fields:
        if field.name in corrections:
            try:
                field = correct(field, corrections[field.name])
            except Unreadable as exc:
                label = field.name.replace("_", " ")
                raise AppError(422, "invalid_correction", f"{label}: {exc.note}") from exc
        changed.append(field)
    return changed


@router.post("/documents/{document_id}/review")
async def review_document(
    document_id: str, body: ReviewIn, user: Reader, tenant: Tenant, db: Db
) -> DocumentView:
    """Accepts or rejects a draft, with corrections. The registry is never changed."""
    registry = db.registry(tenant)
    await _load(db, tenant, user, document_id)

    async def work(session):
        record = await registry.documents.find_one({"_id": document_id}, session=session)
        if not _may_review(user, record):
            raise AppError(403, "review_not_allowed", "Another role must review this document.")
        if record["status"] != "NEEDS_REVIEW":
            raise AppError(409, "invalid_document_state", "This document is not awaiting review.")
        if record["record_version"] != body.expected_version:
            raise AppError(409, "version_conflict", "Someone else changed this. Reload it first.")
        if body.decision == "REJECT":
            if len(body.reason) < 3:
                raise AppError(422, "reason_required", "Give a reason.")
        else:
            fields = _apply([ExtractedField(**f) for f in record["fields"]], body.corrections)
            owner = await _owner(db, tenant, record["owner_id"])
            issues = await _all_issues(db, tenant, record, owner, fields)
            open_fields = sorted({i.field or "" for i in issues if i.code in MUST_CORRECT})
            if open_fields:
                names = ", ".join(open_fields).replace("_", " ")
                raise AppError(409, "correction_needed", f"Correct these fields first: {names}.")
            if issues and len(body.reason) < 3:
                raise AppError(422, "reason_required", "There are open warnings. Give a reason.")
            record |= {
                "fields": [f.model_dump() for f in fields],
                "issues": [i.model_dump() for i in issues],
            }
            # The older version stays in use until this moment.
            await registry.documents.update_many(
                {
                    "series_id": record["series_id"],
                    "version": {"$lt": record["version"]},
                    "superseded_by": None,
                },
                {"$set": {"superseded_by": document_id}},
                session=session,
            )
        record |= {
            "status": f"{body.decision}ED",
            "record_version": record["record_version"] + 1,
            "review": {
                "decision": body.decision,
                "by": user.user_id,
                "at": now(),
                "reason": body.reason,
                "corrected": sorted(body.corrections) if body.decision == "ACCEPT" else [],
            },
        }
        await registry.documents.replace_one({"_id": document_id}, record, session=session)
        await add_audit(
            registry,
            session,
            user.user_id,
            f"DOCUMENT_{record['status']}",
            document_id,
            reason=body.reason,
            corrected=record["review"]["corrected"],
        )
        if record["status"] == "ACCEPTED":
            await _tell_index(registry, session, tenant, record)
        return record

    return _view(await mongo_transaction(registry, work), user)


async def _tell_index(registry, session, tenant: TenantContext, record: dict[str, Any]) -> None:
    version = record["record_version"]
    client = tenant.client_id
    await add_event(registry, session, "document.evidence_changed", client, record["_id"], version)


@router.post("/documents/{document_id}/withdraw")
async def withdraw_document(
    document_id: str, body: WithdrawIn, user: Reader, tenant: Tenant, db: Db
) -> DocumentView:
    """Stops an accepted document from being evidence. The record stays for the audit."""
    registry = db.registry(tenant)
    await _load(db, tenant, user, document_id)

    async def work(session):
        record = await registry.documents.find_one({"_id": document_id}, session=session)
        if not _may_review(user, record):
            raise AppError(403, "review_not_allowed", "Another role must withdraw this document.")
        if record["status"] != "ACCEPTED":
            raise AppError(409, "invalid_document_state", "Only accepted documents are withdrawn.")
        if record["record_version"] != body.expected_version:
            raise AppError(409, "version_conflict", "Someone else changed this. Reload it first.")
        record |= {"status": "WITHDRAWN", "record_version": record["record_version"] + 1}
        await registry.documents.replace_one({"_id": document_id}, record, session=session)
        await add_audit(
            registry,
            session,
            user.user_id,
            "DOCUMENT_WITHDRAWN",
            document_id,
            reason=body.reason,
        )
        await _tell_index(registry, session, tenant, record)
        return record

    return _view(await mongo_transaction(registry, work), user)


async def readable_documents(
    db: Databases,
    tenant: TenantContext,
    supplier_ids: list[str] | None = None,
    kinds: list[str] | None = None,
    rfq_id: str | None = None,
) -> list[dict[str, Any]]:
    """What counts as evidence now: accepted, not replaced, and of a supplier this client has.

    With `rfq_id`, documents that belong to another RFQ are left out.
    """
    registry = db.registry(tenant)
    chosen = {"_id": {"$in": supplier_ids}} if supplier_ids is not None else {}
    names = {
        s["_id"]: s["legal_name"] async for s in registry.suppliers.find(chosen, {"legal_name": 1})
    }
    owners = {s: s for s in names}
    approved = {"supplier_id": {"$in": sorted(names)}, "status": "APPROVED"}
    async for r in registry.registration_requests.find(approved, {"supplier_id": 1}):
        owners[r["_id"]] = r["supplier_id"]
    query: dict[str, Any] = {
        "owner_id": {"$in": sorted(owners)},
        "status": "ACCEPTED",
        "superseded_by": None,
    }
    if kinds is not None:
        query["kind"] = {"$in": kinds}
    if rfq_id:
        query["rfq_id"] = {"$in": [None, rfq_id]}
    found = []
    async for d in registry.documents.find(query).sort("_id", 1):
        supplier_id = owners[d["owner_id"]]
        values = {f["name"]: f["value"] for f in d.get("fields") or []}
        found.append(
            d
            | {
                "supplier_id": supplier_id,
                "legal_name": names[supplier_id],
                "product": values.get("product"),
            }
        )
    return found


async def accepted_documents(
    db: Databases, tenant: TenantContext, supplier_id: str
) -> list[dict[str, Any]]:
    """The only documents that count as evidence: accepted, and the latest such version."""
    query = {
        "owner_id": {"$in": await owner_ids(db, tenant, supplier_id)},
        "status": "ACCEPTED",
        "superseded_by": None,
    }
    return [d async for d in db.registry(tenant).documents.find(query).sort("_id", 1)]
