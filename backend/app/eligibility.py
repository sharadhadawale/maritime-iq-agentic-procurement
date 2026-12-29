"""Supplier eligibility: one state machine and one set of rules. No model is involved."""

from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel

from app.errors import AppError

State = Literal[
    "PENDING_VERIFICATION", "PENDING_APPROVAL", "APPROVED", "REJECTED", "EXPIRED", "BLACKLISTED"
]
Reason = Literal[
    "BLACKLISTED",
    "NOT_APPROVED",
    "POSSIBLE_DUPLICATE",
    "MISSING_INFORMATION",
    "CERTIFICATE_MISSING",
    "CERTIFICATE_EXPIRED",
    "FINANCE_UNVERIFIED",
]
REQUIRED_FIELDS = ("legal_name", "country", "tax_reference", "registration_number")

# EXPIRED is not stored: it follows from the date, so it can never be out of date.
TRANSITIONS: dict[str, set[str]] = {
    "PENDING_VERIFICATION": {"PENDING_APPROVAL", "REJECTED"},
    "PENDING_APPROVAL": {"APPROVED", "REJECTED", "PENDING_VERIFICATION"},
    "APPROVED": {"BLACKLISTED"},
    "REJECTED": {"PENDING_VERIFICATION"},
    "BLACKLISTED": {"APPROVED"},
}


class Eligibility(BaseModel):
    eligible: bool
    reasons: list[Reason]


def today() -> date:
    return datetime.now(UTC).date()


def check_transition(current: str, target: str) -> None:
    if target not in TRANSITIONS[current]:
        raise AppError(
            409, "invalid_supplier_state", f"A supplier cannot go from {current} to {target}."
        )


def certificate_expired(supplier: dict[str, Any], on: date) -> bool:
    expiry = supplier.get("certificate_expiry")
    return expiry is not None and date.fromisoformat(expiry) < on


def supplier_state(supplier: dict[str, Any], on: date) -> State:
    if supplier["status"] == "APPROVED" and certificate_expired(supplier, on):
        return "EXPIRED"
    return supplier["status"]


def assess(supplier: dict[str, Any], finance_verified: bool, on: date) -> Eligibility:
    """Finance is verified by each client, so the answer can differ per client."""
    status = supplier["status"]
    rules: list[tuple[Reason, bool]] = [
        ("BLACKLISTED", status == "BLACKLISTED"),
        ("NOT_APPROVED", status not in ("APPROVED", "BLACKLISTED")),
        ("POSSIBLE_DUPLICATE", bool(supplier.get("possible_duplicate_of"))),
        ("MISSING_INFORMATION", any(not supplier.get(f) for f in REQUIRED_FIELDS)),
        ("CERTIFICATE_MISSING", supplier.get("certificate_expiry") is None),
        ("CERTIFICATE_EXPIRED", certificate_expired(supplier, on)),
        ("FINANCE_UNVERIFIED", not finance_verified),
    ]
    reasons = [reason for reason, applies in rules if applies]
    return Eligibility(eligible=not reasons, reasons=reasons)
