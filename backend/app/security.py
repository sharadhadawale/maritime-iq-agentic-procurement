"""Who is calling (signed token) and which client they are acting for.

The client chosen in the UI is only a request. It is honoured only when the
signed token lists that client.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings
from app.demo_data import CLIENTS, DemoUser
from app.errors import AppError
from app.tenancy import TenantContext

ALGORITHM, ISSUER, AUDIENCE = "HS256", "maritime-erp", "maritime-erp-api"
# A token for the MCP server does not open the API, and the other way round.
MCP_AUDIENCE = "maritime-erp-mcp"
_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    user_id: str
    roles: frozenset[str]
    clients: frozenset[str]
    supplier_id: str | None = None


def request_settings(request: Request) -> Settings:
    return request.app.state.settings


def issue_mcp_token(settings: Settings, principal: Principal, tenant: TenantContext) -> str:
    """For one user, one client and read-only tools. The client can not be chosen later."""
    now = datetime.now(UTC)
    claims = {
        "sub": principal.user_id,
        "roles": sorted(principal.roles),
        "clients": [tenant.client_id],
        "iss": ISSUER,
        "aud": MCP_AUDIENCE,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_ttl_minutes),
    }
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), ALGORITHM)


def issue_token(settings: Settings, user_id: str, user: DemoUser) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": user_id,
        "roles": list(user.roles),
        "clients": list(user.clients),
        "supplier_id": user.supplier_id,
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_ttl_minutes),
    }
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), ALGORITHM)


def read_token(settings: Settings, token: str, audience: str) -> tuple[Principal, int]:
    """The caller and the expiry time. Raises jwt.PyJWTError for anything not valid."""
    claims = jwt.decode(
        token,
        settings.jwt_secret.get_secret_value(),
        algorithms=[ALGORITHM],
        issuer=ISSUER,
        audience=audience,
        options={"require": ["sub", "roles", "clients", "iss", "aud", "exp"]},
    )
    principal = Principal(
        claims["sub"],
        frozenset(claims["roles"]),
        frozenset(claims["clients"]),
        claims.get("supplier_id"),
    )
    return principal, claims["exp"]


def current_principal(
    settings: Annotated[Settings, Depends(request_settings)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if credentials is None:
        raise AppError(401, "not_authenticated", "Sign in to continue.")
    try:
        return read_token(settings, credentials.credentials, AUDIENCE)[0]
    except jwt.PyJWTError as exc:
        raise AppError(401, "invalid_token", "Your session is invalid or has expired.") from exc


def require_role(*allowed: str):
    def check(principal: Annotated[Principal, Depends(current_principal)]) -> Principal:
        if not principal.roles & set(allowed):
            raise AppError(403, "role_not_allowed", "Your role does not allow this.")
        return principal

    return check


def current_supplier(
    principal: Annotated[Principal, Depends(require_role("supplier"))],
) -> str:
    """The supplier comes only from the signed token, never from the request."""
    if not principal.supplier_id:
        raise AppError(403, "supplier_not_linked", "Your account is not linked to a supplier.")
    return principal.supplier_id


def current_tenant(
    request: Request,
    principal: Annotated[Principal, Depends(current_principal)],
    x_client_id: Annotated[str | None, Header()] = None,
) -> TenantContext:
    if not x_client_id:
        raise AppError(400, "client_required", "Choose a client first.")
    # Unknown and unauthorized clients look the same, so names cannot be probed.
    if x_client_id not in principal.clients & set(CLIENTS):
        raise AppError(403, "client_not_authorized", "You do not have access to this client.")
    request.state.client_id = x_client_id
    return TenantContext(x_client_id)
