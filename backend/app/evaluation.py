"""Eligibility reports, quotation comparison and scoring for one client.

The order is fixed: mandatory checks first, then scores for the suppliers that
passed. A failed check cannot be outweighed, because no score is worked out for it.
"""

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from app.accounting import finance_verified
from app.databases import Databases, Sql
from app.dependencies import Buyer, ClientUser, Db, SupplierId, Tenant
from app.documents import accepted_documents
from app.eligibility import REQUIRED_FIELDS, certificate_expired, today
from app.errors import AppError
from app.names import normalise_name
from app.outbox import add_sql_audit
from app.scoring import (
    ComponentScore,
    Offer,
    Policy,
    RequirementResult,
    Source,
    add_up,
    check_technical,
    load_policy,
    price_problems,
    score_compliance,
    score_price,
    score_records,
    score_technical,
)
from app.tenancy import TenantContext

router = APIRouter(prefix="/api/v1", tags=["supplier evaluation"])
RfqId = Annotated[str, Query(pattern=r"^RFQ-\d{5,}$")]


class Check(BaseModel):
    check: Literal[
        "APPROVED_SUPPLIER",
        "REGISTRATION_VALID",
        "NOT_BLACKLISTED",
        "NOT_A_DUPLICATE",
        "REQUIRED_CERTIFICATES",
        "TECHNICAL_REQUIREMENTS",
        "VESSEL_ASSIGNED",
        "PROCUREMENT_READY",
    ]
    passed: bool | None = None  # empty: there is not enough evidence to decide
    detail: str
    sources: list[Source] = []


class EligibilityReport(BaseModel):
    supplier_id: str
    legal_name: str
    rfq_id: str | None
    vessel_id: str | None
    status: Literal["ELIGIBLE", "INELIGIBLE", "NEEDS_REVIEW"]
    checks: list[Check]
    requirements: list[RequirementResult]
    checked_on: date


class Promise(BaseModel):
    """What the supplier says will happen. Shown for information and never scored."""

    delivery_days: int | None
    warranty_months: int | None
    valid_until: date | None


class ComparedOffer(BaseModel):
    supplier_id: str
    legal_name: str
    currency: str | None
    total: Decimal | None
    delivery_terms: str | None
    comparable: bool
    price_note: str
    promised: Promise
    requirements: list[RequirementResult]
    sources: list[Source]


class ComparisonTable(BaseModel):
    rfq_id: str
    currency: str
    delivery_terms: str | None
    offers: list[ComparedOffer]


class SupplierScore(BaseModel):
    supplier_id: str
    legal_name: str
    eligibility: EligibilityReport
    status: Literal["COMPLETE", "INCOMPLETE", "HUMAN_REVIEW", "EXCLUDED"]
    rank: int | None
    total: Decimal | None
    components: list[ComponentScore]
    missing: list[str]
    promised: Promise


class EvaluationResult(BaseModel):
    rfq_id: str
    policy_version: str
    suppliers: list[SupplierScore]


class Evaluation(EvaluationResult):
    evaluation_id: int
    created_by: str
    created_at: datetime


# --- Collecting the evidence


def _read_rfq(sql: Sql, rfq_id: str) -> dict[str, Any]:
    rfq = sql.one(
        "SELECT rfq_id, vessel_id, currency, delivery_terms FROM procurement.rfq WHERE rfq_id = ?",
        rfq_id,
    )
    if not rfq:
        raise AppError(404, "rfq_not_found", "RFQ not found.")
    rfq["lines"] = sql.rows(
        "SELECT item, quantity, unit FROM procurement.rfq_line WHERE rfq_id = ? ORDER BY line_no",
        rfq_id,
    )
    rfq["requirements"] = sql.rows(
        "SELECT kind, name, operator, value, unit, mandatory FROM procurement.rfq_requirement "
        "WHERE rfq_id = ? ORDER BY requirement_no",
        rfq_id,
    )
    rfq["quotations"] = {
        q["supplier_id"]: q
        for q in sql.rows(
            "SELECT m.jcds_supplier_id AS supplier_id, q.quotation_id, q.currency, q.total, "
            "q.lead_days, q.warranty_months, q.valid_until FROM procurement.quotation q "
            "JOIN procurement.supplier_master m ON m.supplier_key = q.supplier_key "
            "WHERE q.rfq_id = ?",
            rfq_id,
        )
    }
    invited = sql.rows(
        "SELECT m.jcds_supplier_id AS supplier_id FROM procurement.rfq_invitation i "
        "JOIN procurement.supplier_master m ON m.supplier_key = i.supplier_key "
        "WHERE i.rfq_id = ? ORDER BY m.jcds_supplier_id",
        rfq_id,
    )
    rfq["invited"] = [i["supplier_id"] for i in invited]
    return rfq


def _field(document: dict[str, Any], name: str) -> tuple[Any, Source]:
    """A field's value with the page it was read from."""
    found = next((f for f in document["fields"] if f["name"] == name), None) or {}
    value = found.get("value") if found.get("status") == "VALID" else None
    return value, Source(type="DOCUMENT", id=document["_id"], page=found.get("page"))


def _in_date(document: dict[str, Any], on: date) -> bool:
    expiry, _ = _field(document, "expiry_date")
    return expiry is None or date.fromisoformat(expiry) >= on


def _check_certificate(requirement: dict[str, Any], documents: list[dict]) -> RequirementResult:
    result = RequirementResult(
        name=requirement["name"],
        kind="CERTIFICATE",
        mandatory=requirement["mandatory"],
        wanted="accepted and in date",
        offered=None,
        met=False,
        note="No accepted certificate of this type.",
    )
    for d in documents:
        kind, _ = _field(d, "certificate_type")
        if not kind or normalise_name(kind) != normalise_name(requirement["name"]):
            continue
        expiry, source = _field(d, "expiry_date")
        result.offered, result.source = f"valid until {expiry}" if expiry else "no date", source
        # A certificate without a date cannot prove that it is current.
        result.met = expiry is not None and _in_date(d, today())
        result.note = "Met." if result.met else "The certificate is not in date."
        if result.met:
            break
    return result


def _check_requirements(rfq: dict[str, Any], documents: list[dict]) -> list[RequirementResult]:
    specs = []
    for d in documents:
        if d["rfq_id"] == rfq["rfq_id"]:  # Another product's data sheet proves nothing here.
            values, source = _field(d, "technical_specifications")
            specs += [s | {"source": source} for s in values or []]
    return [
        check_technical(r, specs) if r["kind"] == "TECHNICAL" else _check_certificate(r, documents)
        for r in rfq["requirements"]
    ]


def _quotation(documents: list[dict], rfq_id: str) -> dict[str, Any] | None:
    own = [d for d in documents if d["kind"] == "QUOTATION" and d["rfq_id"] == rfq_id]
    return max(own, key=lambda d: d["uploaded_at"]) if own else None


def _same_lines(rfq_lines: list[dict[str, Any]], quoted: list[dict[str, str]] | None) -> bool:
    def key(line):
        return normalise_name(line["item"]), Decimal(line["quantity"]).normalize(), line["unit"]

    return sorted(map(key, rfq_lines)) == sorted(map(key, quoted or []))


def _offer(rfq: dict[str, Any], supplier_id: str, documents: list[dict]) -> Offer | None:
    """The Portal quotation is the binding price. A document adds to it, or stands alone."""
    portal, document = rfq["quotations"].get(supplier_id), _quotation(documents, rfq["rfq_id"])
    if document:
        total, source = _field(document, "quoted_total")
        currency, _ = _field(document, "currency")
        terms, _ = _field(document, "delivery_terms")
        lines, _ = _field(document, "quoted_lines")
        offer = Offer(
            supplier_id=supplier_id,
            currency=currency,
            total=total,
            delivery_terms=terms,
            lines_match=_same_lines(rfq["lines"], lines),
            sources=[source],
        )
        if portal:
            offer.differs = (portal["total"], portal["currency"]) != (offer.total, offer.currency)
            offer.sources.append(Source(type="QUOTATION", id=portal["quotation_id"]))
        return offer
    if portal:
        return Offer(
            supplier_id=supplier_id,
            currency=portal["currency"],
            total=portal["total"],
            # A Portal quotation answers the RFQ as written, with its lines and terms.
            delivery_terms=rfq["delivery_terms"],
            lines_match=True,
            sources=[Source(type="QUOTATION", id=portal["quotation_id"])],
        )
    return None


def _promise(rfq: dict[str, Any], supplier_id: str, documents: list[dict]) -> Promise:
    portal, document = rfq["quotations"].get(supplier_id), _quotation(documents, rfq["rfq_id"])
    if portal:
        return Promise(
            delivery_days=portal["lead_days"],
            warranty_months=portal["warranty_months"],
            valid_until=portal["valid_until"],
        )

    def value(name):
        return _field(document, name)[0] if document else None

    return Promise(
        delivery_days=value("delivery_days"),
        warranty_months=value("warranty_months"),
        valid_until=value("expiry_date"),
    )


# --- Mandatory checks


async def _report(
    db: Databases,
    tenant: TenantContext,
    supplier_id: str,
    documents: list[dict],
    vessel_id: str | None,
    rfq: dict[str, Any] | None,
) -> EligibilityReport:
    registry, on = db.registry(tenant), today()
    supplier = None
    if await registry.suppliers.find_one({"_id": supplier_id}, {"_id": 1}):
        supplier = await db.jcds.suppliers.find_one({"_id": supplier_id})
    if not supplier:
        raise AppError(404, "supplier_not_found", "Supplier not found.")
    shared = [Source(type="REGISTRY", id=supplier_id)]
    status, checks = supplier["status"], []

    def add(check: str, passed: bool | None, good: str, bad: str, sources=shared) -> None:
        checks.append(
            Check(check=check, passed=passed, detail=good if passed else bad, sources=sources)
        )

    state = status.lower().replace("_", " ")
    add(
        "APPROVED_SUPPLIER",
        # A blacklisted supplier was approved once; its own check below fails it.
        status in ("APPROVED", "BLACKLISTED"),
        "JCDS approved this supplier.",
        f"The supplier is {state}.",
    )
    missing = [f.replace("_", " ") for f in REQUIRED_FIELDS if not supplier.get(f)]
    expiry = supplier.get("certificate_expiry")
    expired = certificate_expired(supplier, on)
    add(
        "REGISTRATION_VALID",
        bool(expiry) and not expired and not missing,
        f"Complete, and valid until {expiry}.",
        f"Missing: {', '.join(missing)}."
        if missing
        else f"Expired on {expiry}."
        if expired
        else "No certificate date is registered.",
    )
    add("NOT_BLACKLISTED", status != "BLACKLISTED", "Not blacklisted.", "Blacklisted by JCDS.")
    twin = supplier.get("possible_duplicate_of")
    add(
        "NOT_A_DUPLICATE",
        not twin,
        "No open duplicate question.",
        "JCDS must first decide whether this is a duplicate of another supplier.",
    )

    requirements = _check_requirements(rfq, documents) if rfq else []
    for check, kind, label in (
        ("REQUIRED_CERTIFICATES", "CERTIFICATE", "certificates"),
        ("TECHNICAL_REQUIREMENTS", "TECHNICAL", "technical requirements"),
    ):
        needed = [r for r in requirements if r.kind == kind and r.mandatory]
        failed = [r for r in needed if r.met is False]
        unknown = [r for r in needed if r.met is None]
        problems = "; ".join(f"{r.name}: {r.note}" for r in failed or unknown)
        good = f"All {len(needed)} mandatory {label} met."
        if not needed:
            good = f"The RFQ sets no mandatory {label}." if rfq else f"No RFQ, so no {label}."
        passed = False if failed else None if unknown else True
        add(check, passed, good, problems, [r.source for r in needed if r.source])

    erp = [Source(type="ERP", id=supplier_id)]
    if vessel_id:
        rows = await db.sql(
            tenant,
            "SELECT 1 AS ok FROM procurement.supplier_vessel v "
            "JOIN procurement.supplier_master m ON m.supplier_key = v.supplier_key "
            "WHERE m.jcds_supplier_id = ? AND v.vessel_id = ? AND v.active = 1",
            (supplier_id, vessel_id),
        )
        bad = f"Not assigned to {vessel_id}."
        add("VESSEL_ASSIGNED", bool(rows), f"Assigned to {vessel_id}.", bad, erp)
    problems = []
    if not await registry.contact_cards.find_one({"_id": supplier_id}, {"_id": 1}):
        problems.append("no Contact Card")
    if supplier_id not in await finance_verified(db, tenant):
        problems.append("bank details not verified by Finance")
    if rfq:
        valid_until = _promise(rfq, supplier_id, documents).valid_until
        if not _offer(rfq, supplier_id, documents):
            problems.append("no quotation for this RFQ")
        elif valid_until and valid_until < on:
            problems.append(f"the quotation expired on {valid_until}")
    ready = "Contact Card, bank check and quotation are in place."
    if not rfq:
        ready = "Contact Card and bank check are in place."
    text = f"Not ready: {', '.join(problems)}."
    add("PROCUREMENT_READY", not problems, ready, text, erp)

    results = {c.passed for c in checks}
    return EligibilityReport(
        supplier_id=supplier_id,
        legal_name=supplier["legal_name"],
        rfq_id=rfq["rfq_id"] if rfq else None,
        vessel_id=vessel_id,
        status="INELIGIBLE"
        if False in results
        else "NEEDS_REVIEW"
        if None in results
        else "ELIGIBLE",
        checks=checks,
        requirements=requirements,
        checked_on=on,
    )


async def require_mandatory(
    db: Databases, tenant: TenantContext, rfq_id: str, supplier_id: str
) -> None:
    """Used before an order: the RFQ's own mandatory requirements must be proven."""
    rfq = await db.sql_transaction(tenant, lambda sql: _read_rfq(sql, rfq_id))
    if not any(r["mandatory"] for r in rfq["requirements"]):
        return
    documents = await accepted_documents(db, tenant, supplier_id)
    open_items = [
        r.name for r in _check_requirements(rfq, documents) if r.mandatory and r.met is not True
    ]
    if open_items:
        raise AppError(
            409,
            "mandatory_requirement_not_met",
            f"{supplier_id} has not proven: {', '.join(open_items)}.",
        )


@router.get("/suppliers/{supplier_id}/eligibility-report")
async def eligibility_report(
    supplier_id: SupplierId,
    _: ClientUser,
    tenant: Tenant,
    db: Db,
    vessel_id: Annotated[str | None, Query(max_length=20)] = None,
    rfq_id: RfqId | None = None,
) -> EligibilityReport:
    rfq = None
    if rfq_id:
        rfq = await db.sql_transaction(tenant, lambda sql: _read_rfq(sql, rfq_id))
        vessel_id = rfq["vessel_id"]
    documents = await accepted_documents(db, tenant, supplier_id)
    return await _report(db, tenant, supplier_id, documents, vessel_id, rfq)


# --- Comparison and scores


@router.get("/scoring-policy")
async def scoring_policy(_: ClientUser, request: Request) -> Policy:
    return load_policy(request.app.state.settings.scoring_policy_file)


@router.get("/rfqs/{rfq_id}/comparison")
async def compare_quotations(rfq_id: str, _: ClientUser, tenant: Tenant, db: Db) -> ComparisonTable:
    return await comparison(db, tenant, rfq_id)


async def comparison(db: Databases, tenant: TenantContext, rfq_id: str) -> ComparisonTable:
    """Quotations side by side, with the page each value came from. No scores."""
    rfq = await db.sql_transaction(tenant, lambda sql: _read_rfq(sql, rfq_id))
    documents = {s: await accepted_documents(db, tenant, s) for s in rfq["invited"]}
    offers = {s: _offer(rfq, s, documents[s]) for s in rfq["invited"]}
    problems = price_problems(
        [o for o in offers.values() if o], rfq["currency"], rfq["delivery_terms"]
    )
    found = db.jcds.suppliers.find({"_id": {"$in": rfq["invited"]}}, {"legal_name": 1})
    names = {s["_id"]: s["legal_name"] async for s in found}
    rows = []
    for supplier_id, offer in offers.items():
        note = problems.get(supplier_id, "Comparable.") if offer else "No quotation yet."
        rows.append(
            ComparedOffer(
                supplier_id=supplier_id,
                legal_name=names[supplier_id],
                currency=offer.currency if offer else None,
                total=offer.total if offer else None,
                delivery_terms=offer.delivery_terms if offer else None,
                comparable=bool(offer) and supplier_id not in problems,
                price_note=note,
                promised=_promise(rfq, supplier_id, documents[supplier_id]),
                requirements=_check_requirements(rfq, documents[supplier_id]),
                sources=offer.sources if offer else [],
            )
        )
    return ComparisonTable(
        rfq_id=rfq_id,
        currency=rfq["currency"],
        delivery_terms=rfq["delivery_terms"],
        offers=rows,
    )


def _delivery_records(sql: Sql, supplier_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    return {
        s: sql.rows(
            "SELECT d.promised_on, d.delivered_on, d.accepted_quantity, t.quantity "
            "FROM procurement.delivery_record d "
            "JOIN procurement.purchase_transaction t ON t.transaction_id = d.transaction_id "
            "JOIN procurement.supplier_master m ON m.supplier_key = t.supplier_key "
            "WHERE m.jcds_supplier_id = ? ORDER BY d.delivered_on DESC, d.transaction_id DESC",
            s,
        )
        for s in supplier_ids
    }


async def evaluate(
    db: Databases, tenant: TenantContext, rfq: dict[str, Any], policy: Policy
) -> EvaluationResult:
    documents = {s: await accepted_documents(db, tenant, s) for s in rfq["invited"]}
    reports = {
        s: await _report(db, tenant, s, documents[s], rfq["vessel_id"], rfq) for s in rfq["invited"]
    }
    # From here on, only suppliers that passed every mandatory check take part. The
    # best price is also theirs, so an excluded cheap offer cannot lower the others.
    passed = [s for s, report in reports.items() if report.status == "ELIGIBLE"]
    offers = {s: o for s in passed if (o := _offer(rfq, s, documents[s]))}
    problems = price_problems(list(offers.values()), rfq["currency"], rfq["delivery_terms"])
    comparable = [o.total for s, o in offers.items() if s not in problems]
    best = min(comparable) if comparable else None
    records = await db.sql_transaction(tenant, lambda sql: _delivery_records(sql, passed))

    results = []
    for supplier_id, report in reports.items():
        result = SupplierScore(
            supplier_id=supplier_id,
            legal_name=report.legal_name,
            eligibility=report,
            status="HUMAN_REVIEW" if report.status == "NEEDS_REVIEW" else "EXCLUDED",
            rank=None,
            total=None,
            components=[],
            missing=[],
            promised=_promise(rfq, supplier_id, documents[supplier_id]),
        )
        if supplier_id in passed:
            valid = [
                {
                    "kind": d["kind"],
                    "certificate_type": _field(d, "certificate_type")[0],
                    "source": Source(type="DOCUMENT", id=d["_id"]),
                }
                for d in documents[supplier_id]
                if _in_date(d, today())
            ]
            result.components = [
                score_technical(policy, report.requirements),
                score_price(policy, offers.get(supplier_id), best, problems.get(supplier_id)),
                *score_records(policy, supplier_id, records[supplier_id]),
                score_compliance(policy, valid),
            ]
            total = add_up(policy, result.components)
            result.status, result.total, result.missing = total.status, total.total, total.missing
        results.append(result)
    # Only complete totals are ranked. Equal totals share an order that never varies.
    ranked = sorted(
        (r for r in results if r.total is not None),
        key=lambda r: (-r.total, offers[r.supplier_id].total, r.supplier_id),
    )
    for rank, result in enumerate(ranked, 1):
        result.rank = rank
    others = [r for r in results if r.total is None]
    others.sort(key=lambda r: (r.status == "EXCLUDED", r.supplier_id))
    return EvaluationResult(
        rfq_id=rfq["rfq_id"], policy_version=policy.version, suppliers=[*ranked, *others]
    )


@router.post("/rfqs/{rfq_id}/evaluations", status_code=201)
async def create_evaluation(rfq_id: str, user: Buyer, tenant: Tenant, db: Db) -> Evaluation:
    """Scores the invited suppliers as they are now, and saves the result unchanged."""
    policy = load_policy(db.settings.scoring_policy_file)
    rfq = await db.sql_transaction(tenant, lambda sql: _read_rfq(sql, rfq_id))
    result = await evaluate(db, tenant, rfq, policy)

    def save(sql: Sql) -> dict[str, Any]:
        row = sql.one(
            "INSERT INTO procurement.supplier_evaluation (rfq_id, policy_version, result, "
            "created_by) OUTPUT inserted.evaluation_id, inserted.created_by, inserted.created_at "
            "VALUES (?, ?, ?, ?)",
            rfq_id,
            policy.version,
            result.model_dump_json(),
            user.user_id,
        )
        add_sql_audit(sql, "procurement", user.user_id, "SUPPLIERS_SCORED", rfq_id)
        return row

    row = await db.sql_transaction(tenant, save)
    return Evaluation(**result.model_dump(), **row)


@router.get("/rfqs/{rfq_id}/evaluations")
async def list_evaluations(rfq_id: str, _: ClientUser, tenant: Tenant, db: Db) -> list[Evaluation]:
    """The latest ten results, newest first, exactly as they were saved."""
    rows = await db.sql(
        tenant,
        "SELECT TOP 10 evaluation_id, result, created_by, created_at "
        "FROM procurement.supplier_evaluation WHERE rfq_id = ? ORDER BY evaluation_id DESC",
        (rfq_id,),
    )
    return [Evaluation(**json.loads(r.pop("result")), **r) for r in rows]
