"""Dependency checks. Each result states how much it actually proves."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Literal

from pydantic import BaseModel

from app.config import Settings
from app.databases import Databases
from app.demo_data import CLIENTS
from app.messaging import connect
from app.tenancy import TenantContext

logger = logging.getLogger(__name__)
Check = Callable[[], Awaitable[object]]
Kind = Literal["login"]


class DependencyStatus(BaseModel):
    name: str
    status: Literal["up", "down"]
    check: Kind


class Readiness(BaseModel):
    status: Literal["ready", "not_ready"]
    dependencies: list[DependencyStatus]


def default_checks(settings: Settings, databases: Databases) -> dict[str, tuple[Kind, Check]]:
    """Signs in to every data store with the credential the application uses."""

    async def rabbitmq() -> None:
        await (await connect(settings)).close()

    def registry(tenant: TenantContext) -> Check:
        return lambda: databases.registry(tenant).suppliers.find_one({}, {"_id": 1})

    def sql(tenant: TenantContext) -> Check:
        return lambda: databases.sql(tenant, "SELECT 1 AS ok")

    def knowledge(tenant: TenantContext) -> Check:
        query = "SELECT count(*) FROM indexed_document"
        return lambda: databases.knowledge(tenant, lambda pg: pg.execute(query).fetchone())

    checks: dict[str, tuple[Kind, Check]] = {
        "jcds": ("login", lambda: databases.jcds.suppliers.find_one({}, {"_id": 1})),
        "rabbitmq": ("login", rabbitmq),
    }
    for tenant in map(TenantContext, CLIENTS):
        checks[f"registry:{tenant.client_id}"] = ("login", registry(tenant))
        checks[f"sqlserver:{tenant.client_id}"] = ("login", sql(tenant))
        checks[f"knowledge:{tenant.client_id}"] = ("login", knowledge(tenant))
    return checks


async def check_readiness(checks: dict, timeout: float) -> Readiness:
    async def run(name: str, kind: Kind, check: Check) -> DependencyStatus:
        try:
            async with asyncio.timeout(timeout + 0.5):
                await check()
        except Exception as exc:
            # Type only: driver messages can contain hosts and credentials.
            logger.warning("%s is unavailable (%s)", name, type(exc).__name__)
            return DependencyStatus(name=name, status="down", check=kind)
        return DependencyStatus(name=name, status="up", check=kind)

    results = await asyncio.gather(*(run(n, kind, c) for n, (kind, c) in checks.items()))
    ready = all(r.status == "up" for r in results)
    return Readiness(status="ready" if ready else "not_ready", dependencies=results)
