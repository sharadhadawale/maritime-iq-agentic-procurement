"""Who is calling (signed token) and which client they are acting for.

The client chosen in the UI is only a request. It is honoured only when the
signed token lists that client.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings
from app.errors import AppError

ALGORITHM, ISSUER, AUDIENCE = "HS256", "maritime-erp", "maritime-erp-api"
_CLIENT_ID = re.compile(r"[a-z][a-z0-9]{2,30}")
_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    user_id: str
    roles: frozenset[str]
    clients: frozenset[str]


@dataclass(frozen=True)
class TenantContext:
    """The only source of tenant-specific database names and cache keys."""

    client_id: str

    def __post_init__(self):
        if not _CLIENT_ID.fullmatch(self.client_id):
            raise ValueError("invalid client id")

    @property
    def registry_database(self) -> str:
        return f"registry_{self.client_id}"

    def cache_key(self, *parts: str) -> str:
        # Length prefixes stop ("a:b", "c") and ("a", "b:c") sharing a key.
        return f"tenant:{self.client_id}:" + "|".join(f"{len(p)}:{p}" for p in parts)


def request_settings(request: Request) -> Settings:
    return request.app.state.settings


def issue_token(
    settings: Settings, user_id: str, roles: tuple[str, ...], clients: tuple[str, ...]
) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": user_id,
        "roles": list(roles),
        "clients": list(clients),
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_ttl_minutes),
    }
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), ALGORITHM)


def current_principal(
    settings: Annotated[Settings, Depends(request_settings)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if credentials is None:
        raise AppError(401, "not_authenticated", "Sign in to continue.")
    try:
        claims = jwt.decode(
            credentials.credentials,
            settings.jwt_secret.get_secret_value(),
            algorithms=[ALGORITHM],
            issuer=ISSUER,
            audience=AUDIENCE,
            options={"require": ["sub", "roles", "clients", "iss", "aud", "exp"]},
        )
    except jwt.PyJWTError as exc:
        raise AppError(401, "invalid_token", "Your session is invalid or has expired.") from exc
    return Principal(claims["sub"], frozenset(claims["roles"]), frozenset(claims["clients"]))


def current_tenant(
    request: Request,
    principal: Annotated[Principal, Depends(current_principal)],
    x_client_id: Annotated[str | None, Header()] = None,
) -> TenantContext:
    if not x_client_id:
        raise AppError(400, "client_required", "Choose a client first.")
    # Unknown and unauthorized clients look the same, so names cannot be probed.
    if x_client_id not in principal.clients:
        raise AppError(403, "client_not_authorized", "You do not have access to this client.")
    request.state.client_id = x_client_id
    return TenantContext(x_client_id)
