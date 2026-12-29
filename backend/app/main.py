"""API entry point: uvicorn --factory app.main:create_app"""

import logging
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Response
from pydantic import BaseModel
from pymongo.errors import PyMongoError

from app import (
    accounting,
    assistant,
    contact_cards,
    documents,
    duplicates,
    evaluation,
    portal,
    predictions,
    procurement,
    registration,
    suppliers,
    synchronisation,
    vessels,
)
from app.config import Settings, get_settings
from app.databases import Databases
from app.demo_data import CLIENTS, USERS, DemoUser
from app.errors import AppError, install_error_handlers
from app.health import Readiness, check_readiness, default_checks
from app.model_gateway import build_gateway
from app.observability import (
    build_tracer_provider,
    configure_logging,
    install_request_middleware,
)
from app.security import (
    Principal,
    current_principal,
    current_tenant,
    issue_token,
)
from app.tenancy import TenantContext

logger = logging.getLogger(__name__)


class Client(BaseModel):
    id: str
    name: str


class Me(BaseModel):
    user_id: str
    roles: list[str]
    clients: list[Client]


class DemoUserOut(BaseModel):
    user_id: str
    name: str


class DemoLogin(BaseModel):
    user_id: str


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - a scheme name, not a secret


def create_app(settings: Settings | None = None, checks: dict | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    databases = Databases(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await databases.close()
        app.state.tracer_provider.shutdown()

    app = FastAPI(title="Maritime Agentic ERP", version="3.3.5", lifespan=lifespan)
    app.state.databases = databases
    app.state.settings = settings
    app.state.model_gateway = build_gateway(settings, databases)
    app.state.tracer_provider = build_tracer_provider(settings, "api")
    install_error_handlers(app)
    install_request_middleware(app, app.state.tracer_provider)
    dependency_checks = default_checks(settings, databases) if checks is None else checks

    @app.get("/health/live", tags=["health"])
    async def live() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/health/ready", tags=["health"], responses={503: {"model": Readiness}})
    async def ready(response: Response) -> Readiness:
        result = await check_readiness(dependency_checks, settings.health_timeout_seconds)
        if result.status != "ready":
            response.status_code = 503
        return result

    @app.get("/api/v1/me", tags=["identity"])
    async def me(principal: Annotated[Principal, Depends(current_principal)]) -> Me:
        clients = [Client(id=c, name=CLIENTS[c]) for c in sorted(principal.clients & set(CLIENTS))]
        return Me(user_id=principal.user_id, roles=sorted(principal.roles), clients=clients)

    @app.get("/api/v1/client-context", tags=["identity"])
    async def client_context(tenant: Annotated[TenantContext, Depends(current_tenant)]) -> Client:
        return Client(id=tenant.client_id, name=CLIENTS[tenant.client_id])

    if settings.environment in ("local", "test"):

        @app.get("/api/v1/demo/users", tags=["demo"])
        async def demo_users() -> list[DemoUserOut]:
            users = [DemoUserOut(user_id=k, name=u.name) for k, u in USERS.items()]
            try:
                # Suppliers approved in this demo get a portal user each.
                async for u in databases.jcds.portal_users.find().sort("_id", 1):
                    users.append(DemoUserOut(user_id=u["_id"], name=u["name"]))
            except PyMongoError:
                logger.warning("portal users are not available")
            return users

        @app.post("/api/v1/demo/token", tags=["demo"])
        async def demo_token(login: DemoLogin) -> Token:
            """Passwordless sign-in for fictional users. Never exists in production."""
            user = USERS.get(login.user_id)
            if user is None and login.user_id.startswith("portal."):
                found = await databases.jcds.portal_users.find_one({"_id": login.user_id})
                if found:
                    user = DemoUser(found["name"], ("supplier",), (), found["supplier_id"])
            if user is None:
                raise AppError(404, "unknown_demo_user", "That demo user does not exist.")
            return Token(access_token=issue_token(settings, login.user_id, user))

    for module in (
        registration,
        suppliers,
        contact_cards,
        vessels,
        accounting,
        procurement,
        portal,
        documents,
        duplicates,
        evaluation,
        predictions,
        synchronisation,
        assistant,
    ):
        app.include_router(module.router)
    return app
