"""Supplier scoring: plain arithmetic over evidence. No model and no database.

Every component is 0 to 100, or empty when it cannot be measured. An empty
component is never replaced by a guess, and then there is no total.
docs/SCORING-POLICY.md explains each formula.
"""

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.names import normalise_name

HUNDRED, CENT = Decimal(100), Decimal("0.01")
Component = Literal["technical", "price", "delivery", "history", "compliance"]
Basis = Literal["DOCUMENTED", "QUOTED", "OBSERVED"]


class EvidenceRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    certificate_type: str | None = None
    kind: str | None = None


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    weights: dict[Component, Decimal]
    # HUMAN_REVIEW asks a person to look; INCOMPLETE only reports. Neither gives a total.
    on_missing_data: Literal["HUMAN_REVIEW", "INCOMPLETE"]
    latest_records: int = Field(ge=1, le=1000)
    minimum_records: int = Field(ge=1)
    compliance_evidence: list[EvidenceRule] = Field(min_length=1)

    @model_validator(mode="after")
    def _complete(self):
        if len(self.weights) != 5 or sum(self.weights.values()) != 100:
            raise ValueError("the five weights must add up to 100")
        if min(self.weights.values()) < 0:
            raise ValueError("a weight cannot be negative")
        return self


class Source(BaseModel):
    type: Literal["DOCUMENT", "QUOTATION", "DELIVERY_RECORDS", "REGISTRY", "ERP"]
    id: str
    page: int | None = None


class ComponentScore(BaseModel):
    component: Component
    weight: Decimal
    score: Decimal | None = Field(description="0 to 100, or empty when it cannot be measured")
    points: Decimal | None = Field(description="score x weight / 100")
    basis: Basis
    explanation: str
    sources: list[Source] = []


class Total(BaseModel):
    status: Literal["COMPLETE", "INCOMPLETE", "HUMAN_REVIEW"]
    total: Decimal | None
    missing: list[Component]


@lru_cache
def load_policy(path: Path) -> Policy:
    return Policy.model_validate_json(path.read_text(encoding="utf-8"))


def _round(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


def _score(
    policy: Policy,
    component: Component,
    basis: Basis,
    share: Decimal | None,
    explanation: str,
    sources: list[Source],
) -> ComponentScore:
    score = None if share is None else _round(share * HUNDRED)
    weight = policy.weights[component]
    return ComponentScore(
        component=component,
        weight=weight,
        score=score,
        points=None if score is None else _round(score * weight / HUNDRED),
        basis=basis,
        explanation=explanation,
        sources=sources,
    )


# --- Technical requirements


class RequirementResult(BaseModel):
    name: str
    kind: Literal["TECHNICAL", "CERTIFICATE"]
    mandatory: bool
    wanted: str
    offered: str | None
    met: bool | None = Field(description="Empty when there is no evidence or units differ")
    note: str
    source: Source | None = None


def _amount(value: str) -> tuple[Decimal, str] | None:
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(.*?)\s*", value)
    try:
        return (Decimal(match[1]), match[2].casefold()) if match else None
    except InvalidOperation:
        return None


def check_technical(requirement: dict[str, Any], specs: list[dict[str, Any]]) -> RequirementResult:
    """`specs` are {name, value, source} from accepted documents for this RFQ."""
    unit = requirement["unit"] or ""
    sign = {"MIN": "at least", "MAX": "at most", "EQUALS": "exactly"}[requirement["operator"]]
    result = RequirementResult(
        name=requirement["name"],
        kind="TECHNICAL",
        mandatory=requirement["mandatory"],
        wanted=f"{sign} {requirement['value']} {unit}".strip(),
        offered=None,
        met=None,
        note="No accepted document for this RFQ states it.",
    )
    name = normalise_name(requirement["name"])
    stated = [s for s in specs if normalise_name(s["name"]) == name]
    if not stated:
        return result
    offered = {" ".join(s["value"].casefold().split()) for s in stated}
    result.offered, result.source = stated[0]["value"], stated[0]["source"]
    if len(offered) > 1:
        result.offered = "; ".join(sorted(s["value"] for s in stated))
        result.note = "Accepted documents state different values."
        return result
    if requirement["operator"] == "EQUALS":
        wanted = f"{requirement['value']} {unit}".strip().casefold()
        result.met = offered == {" ".join(wanted.split())}
    else:
        amount, limit = _amount(stated[0]["value"]), Decimal(requirement["value"])
        if not amount or amount[1] != unit.casefold():
            result.note = "The value or its unit cannot be compared."
            return result
        result.met = amount[0] >= limit if requirement["operator"] == "MIN" else amount[0] <= limit
    result.note = "Met." if result.met else "Not met."
    return result


def score_technical(policy: Policy, results: list[RequirementResult]) -> ComponentScore:
    technical = [r for r in results if r.kind == "TECHNICAL"]
    unknown = [r.name for r in technical if r.met is None]
    share, text = None, "This RFQ has no technical requirements to measure against."
    if unknown:
        text = f"No comparable evidence for: {', '.join(unknown)}."
    elif technical:
        met = sum(r.met for r in technical)
        share = Decimal(met) / len(technical)
        text = f"{met} of {len(technical)} technical requirements met."
    sources = [r.source for r in technical if r.source]
    return _score(policy, "technical", "DOCUMENTED", share, text, sources)


# --- Price


class Offer(BaseModel):
    supplier_id: str
    currency: str
    total: Decimal
    delivery_terms: str | None
    lines_match: bool = Field(description="Same items, quantities and units as the RFQ")
    differs: bool = Field(default=False, description="Document and portal prices differ")
    sources: list[Source]


def price_problems(offers: list[Offer], currency: str, terms: str | None) -> dict[str, str]:
    """Why an offer's price cannot be compared, for each offer that has a reason."""
    problems = {}
    stated = {o.delivery_terms for o in offers}
    wanted = terms or (stated.pop() if len(stated) == 1 else None)
    for o in offers:
        if o.currency != currency:
            text = f"Quoted in {o.currency}, but the RFQ is in {currency}."
        elif not o.lines_match:
            text = "Items, quantities or units differ from the RFQ."
        elif o.differs:
            text = "The document and the Supplier Portal give different prices."
        elif not wanted or o.delivery_terms != wanted:
            text = "Delivery terms are missing or differ between the offers."
        else:
            continue
        problems[o.supplier_id] = text
    return problems


def score_price(
    policy: Policy, offer: Offer | None, best: Decimal | None, problem: str | None
) -> ComponentScore:
    if not offer:
        return _score(policy, "price", "QUOTED", None, "There is no price to compare.", [])
    if problem or not best:
        return _score(policy, "price", "QUOTED", None, problem or "Not comparable.", offer.sources)
    text = f"Lowest comparable total {best} / this total {offer.total} {offer.currency}."
    return _score(policy, "price", "QUOTED", best / offer.total, text, offer.sources)


# --- What happened on earlier orders


def score_records(
    policy: Policy, supplier_id: str, records: list[dict[str, Any]]
) -> list[ComponentScore]:
    """`records` are finished deliveries, newest first. Promises are not used here."""
    latest = records[: policy.latest_records]
    sources = [Source(type="DELIVERY_RECORDS", id=supplier_id)] if latest else []
    if len(latest) < policy.minimum_records:
        text = f"{len(latest)} finished deliveries; at least {policy.minimum_records} are needed."
        return [_score(policy, c, "OBSERVED", None, text, sources) for c in ("delivery", "history")]
    on_time = sum(r["delivered_on"] <= r["promised_on"] for r in latest)
    ordered = sum(r["quantity"] for r in latest)
    accepted = sum(r["accepted_quantity"] for r in latest)
    period = f"{latest[-1]['delivered_on']} to {latest[0]['delivered_on']}"
    return [
        _score(
            policy,
            "delivery",
            "OBSERVED",
            Decimal(on_time) / len(latest),
            f"{on_time} of {len(latest)} deliveries on time, {period}.",
            sources,
        ),
        _score(
            policy,
            "history",
            "OBSERVED",
            Decimal(accepted) / Decimal(ordered),
            f"{accepted} of {ordered} delivered items accepted, {period}.",
            sources,
        ),
    ]


# --- Additional compliance evidence


def score_compliance(policy: Policy, valid_documents: list[dict[str, Any]]) -> ComponentScore:
    """`valid_documents` are accepted and in date: {kind, certificate_type, source}."""
    held, sources = [], []
    for rule in policy.compliance_evidence:
        for d in valid_documents:
            wanted_type = normalise_name(rule.certificate_type or "")
            if (rule.kind and d["kind"] == rule.kind) or (
                wanted_type and normalise_name(d["certificate_type"] or "") == wanted_type
            ):
                held.append(rule.name)
                sources.append(d["source"])
                break
    count = len(policy.compliance_evidence)
    text = f"{len(held)} of {count} kinds of evidence held: {', '.join(held) or 'none'}."
    share = Decimal(len(held)) / count
    return _score(policy, "compliance", "DOCUMENTED", share, text, sources)


def add_up(policy: Policy, components: list[ComponentScore]) -> Total:
    missing = [c.component for c in components if c.points is None and c.weight > 0]
    if missing:
        return Total(status=policy.on_missing_data, total=None, missing=missing)
    # From the exact scores, so that rounding each part does not change the total.
    total = sum((c.score or 0) * c.weight for c in components) / HUNDRED
    return Total(status="COMPLETE", total=_round(total), missing=[])
