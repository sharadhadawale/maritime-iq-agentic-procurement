"""Duplicate suppliers: exact identifiers, similar names, and a person's decision.

A similar name is only a question. Nothing here merges or changes a supplier
profile, apart from clearing the "possible duplicate" mark when a person says that
the two companies are different.
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, StringConstraints
from rapidfuzz import fuzz

from app.config import DuplicateLimits
from app.databases import Databases, mongo_transaction
from app.dependencies import Db, JcdsUser, Verifier
from app.errors import AppError
from app.names import normalise_name, reference_key
from app.outbox import add_audit, notify_subscribers, now

router = APIRouter(prefix="/api/v1/jcds/duplicates", tags=["duplicates"])
Classification = Literal["EXACT_MATCH", "POTENTIAL_DUPLICATE", "NO_MATCH"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
SHOWN = ("legal_name", "country", "category", "registration_number", "status")


class Comparison(BaseModel):
    classification: Classification
    name_similarity: int
    reasons: list[str]


class Company(BaseModel):
    supplier_id: str
    legal_name: str
    country: str | None
    category: str | None
    registration_number: str | None
    status: str


class DuplicatePair(Comparison):
    pair_id: str
    suppliers: list[Company]
    status: Literal["PENDING", "SAME_COMPANY", "DIFFERENT_COMPANIES"]
    version: int
    detected_at: datetime
    decided_by: str | None
    reason: str | None


class CheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    legal_name: Text
    country: str | None = None
    registration_number: str | None = None
    tax_reference: str | None = None


class CheckResult(Comparison):
    supplier_id: str
    legal_name: str


class PairDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["SAME_COMPANY", "DIFFERENT_COMPANIES"]
    expected_version: int
    reason: Text


def compare(a: dict[str, Any], b: dict[str, Any], settings: DuplicateLimits) -> Comparison:
    """An identifier decides only when both sides have one. Names never prove a match."""
    similarity = fuzz.token_sort_ratio(
        normalise_name(a["legal_name"]), normalise_name(b["legal_name"])
    )
    shown = round(similarity)
    for name in ("registration_number", "tax_reference"):
        key = reference_key(a.get(name))
        if key and key == reference_key(b.get(name)):
            reason = f"Same {name.replace('_', ' ')}"
            return Comparison(classification="EXACT_MATCH", name_similarity=shown, reasons=[reason])
    known = a.get("country") and b.get("country")
    other_country = known and a["country"].casefold() != b["country"].casefold()
    limit = (
        settings.duplicate_other_country_threshold
        if other_country
        else settings.duplicate_name_threshold
    )
    reasons = [f"Names are {shown}% alike; the limit is {limit}%"]
    if known:
        reasons.append("Different countries" if other_country else "Same country")
    else:
        reasons.append("Country not known for both")
    potential = similarity >= limit
    return Comparison(
        classification="POTENTIAL_DUPLICATE" if potential else "NO_MATCH",
        name_similarity=shown,
        reasons=reasons,
    )


def pair_id(a: str, b: str) -> str:
    return ":".join(sorted((a, b), key=lambda s: (len(s), s)))  # SUP-999 before SUP-1000


def _fingerprint(*suppliers: dict[str, Any]) -> list[str]:
    """What was compared. If it changes, an earlier decision no longer covers it."""
    return sorted(
        f"{s['_id']}|{normalise_name(s['legal_name'])}|{(s.get('country') or '').casefold()}"
        for s in suppliers
    )


def new_pair(a: dict[str, Any], b: dict[str, Any], found: Comparison) -> dict[str, Any]:
    key = pair_id(a["_id"], b["_id"])
    return found.model_dump() | {
        "_id": key,
        "supplier_ids": key.split(":"),
        "fingerprint": _fingerprint(a, b),
        "status": "PENDING",
        "version": 1,
        "detected_at": now(),
        "decided_by": None,
        "reason": None,
    }


async def _record(db: Databases, session, a, b, found: Comparison) -> bool:
    """Adds a question for the verifier. Returns False if it was asked before."""
    pairs, pair = db.jcds.duplicate_pairs, new_pair(a, b, found)
    existing = await pairs.find_one({"_id": pair["_id"]}, session=session)
    if existing:
        if existing["fingerprint"] == pair["fingerprint"]:
            return False
        pair["version"] = existing["version"] + 1
    await pairs.replace_one({"_id": pair["_id"]}, pair, upsert=True, session=session)
    return True


async def look_for(db: Databases, session, supplier: dict[str, Any]) -> list[dict[str, Any]]:
    """Worker: compares a newly registered company with all the others."""
    similar = []
    async for other in db.jcds.suppliers.find({"_id": {"$ne": supplier["_id"]}}, session=session):
        found = compare(supplier, other, db.settings)
        if found.classification != "NO_MATCH":
            await _record(db, session, supplier, other, found)
            similar.append(
                {
                    "supplier_id": other["_id"],
                    "legal_name": other["legal_name"],
                    "similarity": found.name_similarity,
                }
            )
    # A corrected name may no longer be similar, so its unanswered questions go away.
    still = [pair_id(supplier["_id"], s["supplier_id"]) for s in similar]
    await db.jcds.duplicate_pairs.delete_many(
        {"supplier_ids": supplier["_id"], "status": "PENDING", "_id": {"$nin": still}},
        session=session,
    )
    return sorted(similar, key=lambda s: -s["similarity"])[:5]


async def require_no_open_question(db: Databases, session, supplier_id: str) -> None:
    """Approval waits until a person has compared the companies."""
    query = {"supplier_ids": supplier_id, "status": {"$ne": "DIFFERENT_COMPANIES"}}
    pair = await db.jcds.duplicate_pairs.find_one(query, session=session)
    if not pair:
        return
    other = next(s for s in pair["supplier_ids"] if s != supplier_id)
    if pair["status"] == "PENDING":
        raise AppError(
            409, "duplicate_review_needed", f"First decide whether this is the same as {other}."
        )
    raise AppError(409, "confirmed_duplicate", f"This is the same company as {other}. Reject it.")


async def _view(db: Databases, record: dict[str, Any]) -> DuplicatePair:
    found = db.jcds.suppliers.find({"_id": {"$in": record["supplier_ids"]}}).sort("_id", 1)
    companies = [Company(supplier_id=s["_id"], **{k: s.get(k) for k in SHOWN}) async for s in found]
    return DuplicatePair(pair_id=record["_id"], suppliers=companies, **record)


@router.get("")
async def list_pairs(_: JcdsUser, db: Db) -> list[DuplicatePair]:
    found = db.jcds.duplicate_pairs.find().sort("detected_at", -1).limit(200)
    return [await _view(db, r) async for r in found]


@router.post("/check")
async def check(body: CheckIn, _: JcdsUser, db: Db) -> list[CheckResult]:
    """Compares any company with the registry. Saves nothing."""
    results = [
        CheckResult(
            supplier_id=s["_id"],
            legal_name=s["legal_name"],
            **compare(body.model_dump(), s, db.settings).model_dump(),
        )
        async for s in db.jcds.suppliers.find()
    ]
    order = {"EXACT_MATCH": 0, "POTENTIAL_DUPLICATE": 1, "NO_MATCH": 2}
    results.sort(key=lambda r: (order[r.classification], -r.name_similarity))
    return results[:5]


@router.post("/scan")
async def scan(user: Verifier, db: Db) -> dict[str, int]:
    """Compares every supplier with every other. Earlier decisions are kept."""
    suppliers = [s async for s in db.jcds.suppliers.find().sort("_id", 1)]
    new = 0
    for i, a in enumerate(suppliers):
        for b in suppliers[i + 1 :]:
            found = compare(a, b, db.settings)
            if found.classification == "NO_MATCH":
                continue

            async def work(session, a=a, b=b, found=found):
                return await _record(db, session, a, b, found)

            new += await mongo_transaction(db.jcds, work)

    async def audit(session):
        await add_audit(db.jcds, session, user.user_id, "DUPLICATES_SCANNED", "suppliers", new=new)

    await mongo_transaction(db.jcds, audit)
    return {"compared": len(suppliers), "new_pairs": new}


@router.post("/{pair}/decision")
async def decide(pair: str, body: PairDecision, user: Verifier, db: Db) -> DuplicatePair:
    """Records a person's answer. The two profiles are never merged."""
    jcds = db.jcds

    async def work(session):
        record = await jcds.duplicate_pairs.find_one({"_id": pair}, session=session)
        if not record:
            raise AppError(404, "pair_not_found", "That pair was not found.")
        if record["version"] != body.expected_version:
            raise AppError(409, "version_conflict", "Someone else changed this. Reload it first.")
        record |= {
            "status": body.decision,
            "version": record["version"] + 1,
            "decided_by": user.user_id,
            "reason": body.reason,
        }
        await jcds.duplicate_pairs.replace_one({"_id": pair}, record, session=session)
        first, second = record["supplier_ids"]
        for one, other in ((first, second), (second, first)):
            supplier = await jcds.suppliers.find_one({"_id": one}, session=session)
            marked = supplier.get("possible_duplicate_of") == other
            # The later registration carries the mark, and the mark blocks new orders.
            wanted = body.decision == "SAME_COMPANY" and one == second
            if marked != wanted:
                version = supplier["profile_version"] + 1
                changes = {
                    "possible_duplicate_of": other if wanted else None,
                    "profile_version": version,
                }
                await jcds.suppliers.update_one({"_id": one}, {"$set": changes}, session=session)
                await notify_subscribers(db, session, one, version)
        await add_audit(jcds, session, user.user_id, body.decision, pair, reason=body.reason)
        return record

    return await _view(db, await mongo_transaction(jcds, work))
