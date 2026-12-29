"""Dependency checks. Each result states how much it actually proves."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Literal

from pydantic import BaseModel
from pymongo import AsyncMongoClient

from app.config import Settings

logger = logging.getLogger(__name__)
Check = Callable[[], Awaitable[None]]


class DependencyStatus(BaseModel):
    name: str
    status: Literal["up", "down"]
    check: Literal["ping", "tcp"]


class Readiness(BaseModel):
    status: Literal["ready", "not_ready"]
    dependencies: list[DependencyStatus]


async def ping_mongo(uri: str, timeout: float) -> None:
    async with AsyncMongoClient(uri, serverSelectionTimeoutMS=int(timeout * 1000)) as client:
        await client.admin.command("ping")


async def open_tcp(host: str, port: int) -> None:
    _, writer = await asyncio.open_connection(host, port)
    writer.close()
    await writer.wait_closed()


def default_checks(s: Settings) -> dict[str, tuple[Literal["ping", "tcp"], Check]]:
    return {
        "mongodb": (
            "ping",
            lambda: ping_mongo(s.mongo_uri.get_secret_value(), s.health_timeout_seconds),
        ),
        "sqlserver": ("tcp", lambda: open_tcp(s.sqlserver_host, s.sqlserver_port)),
        "rabbitmq": ("tcp", lambda: open_tcp(s.rabbitmq_host, s.rabbitmq_port)),
        "postgres": ("tcp", lambda: open_tcp(s.postgres_host, s.postgres_port)),
    }


async def check_readiness(checks: dict, timeout: float) -> Readiness:
    async def run(name: str, kind: Literal["ping", "tcp"], check: Check) -> DependencyStatus:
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
