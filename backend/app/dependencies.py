"""Shared request dependencies."""

from typing import Annotated

from fastapi import Depends, Path, Query, Request

from app.databases import Databases
from app.demo_data import CLIENT_ROLES
from app.security import Principal, current_supplier, current_tenant, require_role
from app.tenancy import TenantContext


def databases(request: Request) -> Databases:
    return request.app.state.databases


Db = Annotated[Databases, Depends(databases)]
Tenant = Annotated[TenantContext, Depends(current_tenant)]
SupplierId = Annotated[str, Path(pattern=r"^SUP-\d{3,6}$")]
Limit = Annotated[int, Query(ge=1, le=100)]

ClientUser = Annotated[Principal, Depends(require_role(*CLIENT_ROLES))]
Staff = Annotated[Principal, Depends(require_role("client_staff"))]
Buyer = Annotated[Principal, Depends(require_role("buyer"))]
PoApprover = Annotated[Principal, Depends(require_role("po_approver"))]
Finance = Annotated[Principal, Depends(require_role("finance"))]
Verifier = Annotated[Principal, Depends(require_role("jcds_verifier"))]
Approver = Annotated[Principal, Depends(require_role("jcds_approver"))]
JcdsUser = Annotated[Principal, Depends(require_role("jcds_verifier", "jcds_approver"))]
SupplierUser = Annotated[Principal, Depends(require_role("supplier"))]
OwnSupplier = Annotated[str, Depends(current_supplier)]
