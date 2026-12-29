"""Deterministic supplier eligibility. No model is involved."""

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel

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


class Eligibility(BaseModel):
    eligible: bool
    reasons: list[Reason]


def assess(
    supplier: dict[str, Any], contact_card: dict[str, Any] | None, today: date
) -> Eligibility:
    """`contact_card` belongs to one client, so finance status differs per client."""
    certificate_expiry = supplier.get("certificate_expiry")
    finance = (contact_card or {}).get("finance", {}).get("status")
    rules: list[tuple[Reason, bool]] = [
        ("BLACKLISTED", bool(supplier.get("blacklisted"))),
        ("NOT_APPROVED", supplier.get("approval_status") != "APPROVED"),
        ("POSSIBLE_DUPLICATE", bool(supplier.get("possible_duplicate_of"))),
        ("MISSING_INFORMATION", any(not supplier.get(f) for f in REQUIRED_FIELDS)),
        ("CERTIFICATE_MISSING", certificate_expiry is None),
        (
            "CERTIFICATE_EXPIRED",
            certificate_expiry is not None and date.fromisoformat(certificate_expiry) < today,
        ),
        ("FINANCE_UNVERIFIED", finance != "VERIFIED"),
    ]
    reasons = [reason for reason, applies in rules if applies]
    return Eligibility(eligible=not reasons, reasons=reasons)
