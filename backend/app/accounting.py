"""Bank account library and two-person verification. No payments are made."""

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel

from app.contact_cards import mask
from app.databases import Databases, Sql
from app.dependencies import ClientUser, Db, Finance, Tenant
from app.errors import AppError
from app.outbox import add_sql_audit
from app.tenancy import TenantContext

router = APIRouter(prefix="/api/v1/accounting", tags=["accounting"])


class Bank(BaseModel):
    bank_code: str
    bank_name: str
    country: str


class Account(BaseModel):
    account_id: int
    supplier_id: str
    legal_name: str
    bank_code: str
    account_reference: str
    currency: str
    status: Literal["PENDING", "VERIFIED", "REJECTED"]
    entered_by: str
    decided_by: str | None
    approved_for_payment: bool


class AccountDecision(BaseModel):
    decision: Literal["VERIFY", "REJECT"]


class AuditEntry(BaseModel):
    at: datetime
    actor: str
    action: str
    entity: str


_ACCOUNTS = """
SELECT a.account_id, m.jcds_supplier_id AS supplier_id, m.legal_name, a.bank_code,
       a.account_reference, a.currency, a.status, a.entered_by, a.decided_by,
       CAST(CASE WHEN p.account_id IS NULL THEN 0 ELSE 1 END AS BIT) AS approved_for_payment
FROM accounting.bank_account a
JOIN procurement.supplier_master m ON m.supplier_key = a.supplier_key
LEFT JOIN accounting.supplier_payment_account p ON p.account_id = a.account_id
"""


def _view(row: dict[str, Any]) -> Account:
    return Account(**row | {"account_reference": mask(row["account_reference"])})


async def finance_verified(db: Databases, tenant: TenantContext) -> set[str]:
    """Suppliers with an approved payment account at this client."""
    rows = await db.sql(
        tenant,
        "SELECT m.jcds_supplier_id FROM accounting.supplier_payment_account p "
        "JOIN procurement.supplier_master m ON m.supplier_key = p.supplier_key",
    )
    return {r["jcds_supplier_id"] for r in rows}


@router.get("/banks")
async def list_banks(_: ClientUser, tenant: Tenant, db: Db) -> list[Bank]:
    query = "SELECT bank_code, bank_name, country FROM accounting.bank_master ORDER BY bank_name"
    return [Bank(**r) for r in await db.sql(tenant, query)]


@router.get("/accounts")
async def list_accounts(_: Finance, tenant: Tenant, db: Db) -> list[Account]:
    rows = await db.sql(tenant, _ACCOUNTS + " ORDER BY a.account_id DESC")
    return [_view(r) for r in rows]


@router.post("/accounts/{account_id}/decision")
async def decide_account(
    account_id: int, body: AccountDecision, user: Finance, tenant: Tenant, db: Db
) -> Account:
    def work(sql: Sql) -> dict[str, Any]:
        account = sql.one(
            "SELECT supplier_key, status, entered_by FROM accounting.bank_account "
            "WITH (UPDLOCK) WHERE account_id = ?",
            account_id,
        )
        if not account:
            raise AppError(404, "account_not_found", "Bank account not found.")
        if account["status"] != "PENDING":
            raise AppError(409, "already_decided", "This account has already been decided.")
        if account["entered_by"] == user.user_id:
            raise AppError(403, "second_person_required", "A different person must verify this.")
        status = "VERIFIED" if body.decision == "VERIFY" else "REJECTED"
        sql.run(
            "UPDATE accounting.bank_account SET status = ?, decided_by = ?, "
            "decided_at = SYSUTCDATETIME() WHERE account_id = ?",
            status,
            user.user_id,
            account_id,
        )
        if status == "VERIFIED":
            key = account["supplier_key"]
            # Until this moment, any earlier verified account stays the approved one.
            if not sql.run(
                "UPDATE accounting.supplier_payment_account SET account_id = ?, approved_by = ?, "
                "approved_at = SYSUTCDATETIME() WHERE supplier_key = ?",
                account_id,
                user.user_id,
                key,
            ):
                sql.run(
                    "INSERT INTO accounting.supplier_payment_account "
                    "(supplier_key, account_id, approved_by) VALUES (?, ?, ?)",
                    key,
                    account_id,
                    user.user_id,
                )
        add_sql_audit(sql, "accounting", user.user_id, f"ACCOUNT_{status}", f"account {account_id}")
        return sql.one(_ACCOUNTS + " WHERE a.account_id = ?", account_id)

    return _view(await db.sql_transaction(tenant, work))


@router.get("/audit")
async def audit(_: Finance, tenant: Tenant, db: Db) -> list[AuditEntry]:
    query = (
        "SELECT TOP 100 at, actor, action, entity FROM accounting.audit_log ORDER BY audit_id DESC"
    )
    return [AuditEntry(**r) for r in await db.sql(tenant, query)]
