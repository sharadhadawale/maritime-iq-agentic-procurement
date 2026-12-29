"""Turns tool results into short statements, and weighs the options of an RFQ. No model.

A model may only repeat these statements in other words. The recommendation, the scores
and the checks below are final before any model is asked.
"""

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from app.retrieval import Evidence
from app.tools import (
    EligibleSuppliers,
    PurchaseHistory,
    QuoteSheet,
    ScoreSheet,
    SupplierFacts,
    VesselAssignments,
)


class Fact(BaseModel):
    fact_id: str = ""
    text: str
    source: str
    supplier_id: str | None = None


class OptionCheck(BaseModel):
    check: str
    passed: bool | None  # empty: not known, so a person must look
    detail: str


class Option(BaseModel):
    supplier_id: str
    legal_name: str
    status: Literal["SUITABLE", "UNSUITABLE", "NEEDS_REVIEW"]
    rank: int | None
    score: Decimal | None
    total: Decimal | None
    currency: str | None
    delivery_days: int | None
    arrives_by: date | None
    delivery_record: str | None
    checks: list[OptionCheck]


class Recommendation(BaseModel):
    rfq_id: str
    rfq_assumed: bool
    vessel_id: str
    vessel_name: str | None
    needed_by: date
    needed_by_reason: str
    recommended_supplier_id: str | None
    options: list[Option]


def _words(value: str) -> str:
    return value.lower().replace("_", " ")


def supplier_facts(suppliers: list[SupplierFacts]) -> list[Fact]:
    facts = []
    for s in suppliers:
        text = f"{s.legal_name} ({s.supplier_id}) has the status {_words(s.state)}"
        if s.eligible:
            text += " and may receive orders."
        else:
            text += f" and may not receive orders: {', '.join(map(_words, s.reasons))}."
        if s.registration_valid_until:
            text += f" Its registration certificate is valid until {s.registration_valid_until}."
        facts.append(Fact(text=text, source="Company Registry", supplier_id=s.supplier_id))
    return facts


def assignment_facts(found: VesselAssignments) -> list[Fact]:
    names = ", ".join(f"{s.legal_name} ({s.supplier_id})" for s in found.suppliers)
    text = f"{found.vessel.name} has {len(found.suppliers)} assigned suppliers: {names or 'none'}."
    return [Fact(text=text, source="Vessel assignments")]


def eligible_facts(found: EligibleSuppliers) -> list[Fact]:
    where = f" for {found.vessel.name}" if found.vessel else ""
    names = ", ".join(f"{s.legal_name} ({s.supplier_id})" for s in found.eligible) or "none"
    text = f"Suppliers that may receive orders{where}: {names}."
    facts = [Fact(text=text, source="Company Registry")]
    if found.vessel and found.vessel.next_departure:
        text = f"The next departure of {found.vessel.name} is {found.vessel.next_departure}."
        facts.append(Fact(text=text, source="Vessel plan"))
    return facts + supplier_facts(found.not_eligible)


def score_facts(sheet: ScoreSheet, only: list[str]) -> list[Fact]:
    facts, source = [], f"Scores for {sheet.rfq_id}, policy {sheet.policy_version}"
    for s in sheet.suppliers:
        if only and s.supplier_id not in only:
            continue
        name = f"{s.legal_name} ({s.supplier_id})"
        if s.total is not None:
            parts = "; ".join(
                f"{c.component} {c.score} ({c.explanation.rstrip('.')})" for c in s.components
            )
            text = f"{name} has rank {s.rank} with {s.total} of 100 points: {parts}"
        elif s.status == "EXCLUDED":
            failed = "; ".join(c.detail for c in s.open_checks if c.passed is False)
            text = (
                f"{name} is excluded and gets no score, because a mandatory check failed: {failed}"
            )
        else:
            reasons = [c.detail for c in s.open_checks]
            reasons += [f"no {m} data" for m in s.missing]
            text = f"{name} has no total score. A person must look at: {'; '.join(reasons)}"
        facts.append(Fact(text=text.rstrip(".") + ".", source=source, supplier_id=s.supplier_id))
    return facts


def quote_facts(sheet: QuoteSheet, only: list[str]) -> list[Fact]:
    facts, source = [], f"Quotations for {sheet.rfq_id}"
    for o in sheet.comparison.offers:
        if only and o.supplier_id not in only:
            continue
        name = f"{o.legal_name} ({o.supplier_id})"
        if o.total is None:
            text = f"{name} has not quoted."
        else:
            text = f"{name} quoted {o.total:,.2f} {o.currency}"
            text += f" {o.delivery_terms}" if o.delivery_terms else " without delivery terms"
            if o.promised.delivery_days is not None:
                text += f", promises delivery in {o.promised.delivery_days} days"
            if o.promised.warranty_months is not None:
                text += f", gives {o.promised.warranty_months} months warranty"
            text += "." if o.comparable else f". The price cannot be compared: {o.price_note}"
        facts.append(Fact(text=text, source=source, supplier_id=o.supplier_id))
        for r in o.requirements:
            result = {True: "met", False: "not met", None: "not proven"}[r.met]
            strength = "mandatory" if r.mandatory else "desirable"
            text = f"{name}, {r.name} ({strength}): {r.wanted} is needed, "
            text += f"{r.offered or 'nothing'} is stated, so it is {result}."
            facts.append(Fact(text=text, source=source, supplier_id=o.supplier_id))
    return facts


def history_facts(found: PurchaseHistory, about: str) -> list[Fact]:
    if not found.orders:
        return [Fact(text=f"No earlier purchases are recorded{about}.", source="Purchase records")]
    spend = " and ".join(f"{s.total:,.2f} {s.currency}" for s in found.spend)
    first = f"{found.orders} earlier purchases are recorded{about}, worth {spend}."
    second = (
        f"{found.on_time} of {found.deliveries} deliveries{about} arrived on time, and "
        f"{found.quantity_accepted} of {found.quantity_delivered} delivered items were accepted."
    )
    return [Fact(text=t, source="Purchase records") for t in (first, second)]


# --- Which offers meet every condition


def weigh(
    vessel: EligibleSuppliers,
    scores: ScoreSheet,
    quotes: QuoteSheet,
    rfq_assumed: bool,
    today: date,
) -> Recommendation:
    """Mandatory conditions first, then the existing ranks. Nothing here changes a score."""
    departure = vessel.vessel.next_departure if vessel.vessel else None
    needed_by = min(departure, quotes.required_by) if departure else quotes.required_by
    reason = "the vessel departs" if needed_by == departure else "the RFQ asks for delivery"
    offers = {o.supplier_id: o for o in quotes.comparison.offers}
    options = []
    for s in scores.suppliers:
        offer = offers[s.supplier_id]
        days = offer.promised.delivery_days
        arrives = today + timedelta(days=days) if days is not None else None
        checks = [
            OptionCheck(check=c.check, passed=c.passed, detail=c.detail) for c in s.open_checks
        ]
        if not checks:
            text = "Every mandatory supplier, certificate and technical check passed."
            checks.append(OptionCheck(check="MANDATORY_CHECKS", passed=True, detail=text))
        if offer.total is not None:
            checks.append(
                OptionCheck(
                    check="PRICE_COMPARABLE",
                    # An unclear price is a question for a person, not a reason to exclude.
                    passed=True if offer.comparable else None,
                    detail=offer.price_note,
                )
            )
            if quotes.budget is not None and offer.currency == quotes.comparison.currency:
                fits = offer.total <= quotes.budget
                text = f"{offer.total:,.2f} against a budget of {quotes.budget:,.2f}."
                checks.append(OptionCheck(check="WITHIN_BUDGET", passed=fits, detail=text))
        text = (
            f"Ordered today, it is promised for {arrives}. {reason.capitalize()} on {needed_by}."
            if arrives
            else "The quotation does not state a delivery time."
        )
        in_time = arrives <= needed_by if arrives else None
        checks.append(OptionCheck(check="ARRIVES_IN_TIME", passed=in_time, detail=text))
        if s.missing:
            text = f"No data for: {', '.join(s.missing)}."
            checks.append(OptionCheck(check="SCORE_COMPLETE", passed=None, detail=text))
        results = {c.passed for c in checks}
        record = next((c.explanation for c in s.components if c.component == "delivery"), None)
        options.append(
            Option(
                supplier_id=s.supplier_id,
                legal_name=s.legal_name,
                status="UNSUITABLE"
                if False in results
                else "NEEDS_REVIEW"
                if None in results
                else "SUITABLE",
                rank=s.rank,
                score=s.total,
                total=offer.total,
                currency=offer.currency,
                delivery_days=days,
                arrives_by=arrives,
                delivery_record=record,
                checks=checks,
            )
        )
    best = [o for o in options if o.status == "SUITABLE" and o.rank is not None]
    return Recommendation(
        rfq_id=quotes.rfq_id,
        rfq_assumed=rfq_assumed,
        vessel_id=quotes.vessel_id,
        vessel_name=vessel.vessel.name if vessel.vessel else None,
        needed_by=needed_by,
        needed_by_reason=reason,
        recommended_supplier_id=min(best, key=lambda o: o.rank).supplier_id if best else None,
        options=options,
    )


def option_facts(found: Recommendation) -> list[Fact]:
    facts = []
    for o in found.options:
        name, result = f"{o.legal_name} ({o.supplier_id})", _words(o.status)
        passed = o.status == "SUITABLE"
        details = " ".join(c.detail for c in o.checks if passed or c.passed is not True)
        text = f"{name} is {result} for {found.rfq_id}. {details}"
        facts.append(
            Fact(text=text, source=f"Checks for {found.rfq_id}", supplier_id=o.supplier_id)
        )
    return facts


# --- Documents that disagree

_LABELLED = re.compile(r"^([A-Z][A-Za-z ]{2,40}): (\S.{0,80})$", re.MULTILINE)
_IDENTITY = ("certificate type", "product", "cover", "quotation number")
_COMPARED = {"expiry date", "valid until", "issue date", "warranty", "maximum pressure"}


def find_conflicts(evidence: list[Evidence]) -> list[str]:
    """Two documents about the same thing with different values. A person must decide."""
    seen: dict[tuple, tuple[str, str]] = {}
    conflicts = []
    for e in evidence:
        values = {k.casefold(): v.strip() for k, v in _LABELLED.findall(e.text)}
        about = next((values[k] for k in _IDENTITY if k in values), None)
        if not about:
            continue
        for label in sorted(_COMPARED & set(values)):
            key = (e.supplier_id, e.kind, about.casefold(), label)
            document, value = seen.setdefault(key, (e.document_id, values[label]))
            if document != e.document_id and value != values[label]:
                conflicts.append(
                    f"{e.legal_name}: two documents give a different {label} for {about} "
                    f"({value} and {values[label]})."
                )
    return conflicts
