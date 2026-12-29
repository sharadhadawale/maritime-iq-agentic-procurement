"""Database access. Every tenant connection uses that tenant's own credential."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import mssql_python
import psycopg
from opentelemetry.trace import SpanKind
from psycopg.rows import dict_row
from pymongo import AsyncMongoClient
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase

from app.config import Settings, _Base
from app.observability import MongoSpans, step
from app.tenancy import TenantContext

JCDS_DATABASE = "jcds"
JCDS_USER = "jcds_app"


def sql_connect(settings: _Base, database: str, user: str, password: str, **kwargs):
    # Braces quote the value; a closing brace is escaped by doubling it.
    quoted = "{" + password.replace("}", "}}") + "}"
    trust = "yes" if settings.sqlserver_trust_certificate else "no"
    return mssql_python.connect(
        f"Server={settings.sqlserver_host},{settings.sqlserver_port};Database={database};"
        f"UID={user};PWD={quoted};Encrypt=yes;TrustServerCertificate={trust};",
        **kwargs,
    )


def tenant_sql_connect(settings: _Base, tenant: TenantContext, timeout: int):
    prefix = settings.database_prefix
    return sql_connect(
        settings,
        prefix + tenant.sql_database,
        prefix + tenant.sql_user,
        settings.sql_password(tenant.client_id),
        timeout=timeout,
    )


def postgres_connect(settings: _Base, database: str, user: str, password: str, **kwargs):
    return psycopg.connect(
        host=settings.postgres_host,
        port=settings.postgres_port,
        dbname=database,
        user=user,
        password=password,
        row_factory=dict_row,
        **kwargs,
    )


def _utc(value: Any) -> Any:
    """Every DATETIME2 column holds UTC, but SQL Server does not say so."""
    return value.replace(tzinfo=UTC) if isinstance(value, datetime) else value


class Sql:
    """A small helper around one cursor inside one transaction."""

    def __init__(self, cursor):
        self._cursor = cursor

    def rows(self, query: str, *params: Any) -> list[dict[str, Any]]:
        self._cursor.execute(query, params)
        columns = [c[0] for c in self._cursor.description]
        return [dict(zip(columns, map(_utc, row), strict=True)) for row in self._cursor.fetchall()]

    def one(self, query: str, *params: Any) -> dict[str, Any] | None:
        found = self.rows(query, *params)
        return found[0] if found else None

    def run(self, query: str, *params: Any) -> int:
        self._cursor.execute(query, params)
        return self._cursor.rowcount


class Databases:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._mongo: dict[str, AsyncMongoClient] = {}

    def _database(self, name: str, user: str, password: str) -> AsyncDatabase:
        name = self.settings.database_prefix + name
        if name not in self._mongo:
            self._mongo[name] = AsyncMongoClient(
                self.settings.mongo_host,
                self.settings.mongo_port,
                username=user,
                password=password,
                authSource=name,
                directConnection=True,
                serverSelectionTimeoutMS=int(self.settings.health_timeout_seconds * 1000),
                tz_aware=True,
                event_listeners=[MongoSpans()],
            )
        return self._mongo[name][name]

    @property
    def jcds(self) -> AsyncDatabase:
        password = self.settings.jcds_password.get_secret_value()
        return self._database(JCDS_DATABASE, JCDS_USER, password)

    def registry(self, tenant: TenantContext) -> AsyncDatabase:
        return self._database(
            tenant.registry_database,
            tenant.registry_user,
            self.settings.registry_password(tenant.client_id),
        )

    async def sql_transaction[T](self, tenant: TenantContext, work: Callable[[Sql], T]) -> T:
        """Runs `work` in one transaction in the tenant's own SQL Server database."""

        def run() -> T:
            timeout = max(1, round(self.settings.health_timeout_seconds))
            connection = tenant_sql_connect(self.settings, tenant, timeout)
            try:
                result = work(Sql(connection.cursor()))
                connection.commit()
                return result
            except BaseException:
                connection.rollback()
                raise
            finally:
                connection.close()

        with step("sqlserver transaction", SpanKind.CLIENT, **{"db.system.name": "mssql"}):
            return await asyncio.to_thread(run)

    async def sql(
        self, tenant: TenantContext, query: str, params: tuple = ()
    ) -> list[dict[str, Any]]:
        return await self.sql_transaction(tenant, lambda sql: sql.rows(query, *params))

    async def knowledge[T](
        self, tenant: TenantContext, work: Callable[[psycopg.Connection], T]
    ) -> T:
        """Runs `work` in one transaction in the tenant's own PostgreSQL database.

        In a thread, because the driver's async mode does not run on Windows' default loop.
        """
        prefix = self.settings.database_prefix

        def run() -> T:
            with postgres_connect(
                self.settings,
                prefix + tenant.knowledge_database,
                prefix + tenant.knowledge_user,
                self.settings.knowledge_password(tenant.client_id),
                connect_timeout=max(2, round(self.settings.health_timeout_seconds)),
                options="-c statement_timeout=15000",
            ) as connection:
                return work(connection)

        with step("postgresql transaction", SpanKind.CLIENT, **{"db.system.name": "postgresql"}):
            return await asyncio.to_thread(run)

    async def close(self) -> None:
        for client in self._mongo.values():
            await client.close()
        self._mongo.clear()


async def mongo_transaction[T](
    database: AsyncDatabase, work: Callable[[AsyncClientSession], Awaitable[T]]
) -> T:
    """Runs `work` in one transaction. It may run again after a write conflict."""
    async with database.client.start_session() as session:
        return await session.with_transaction(work)
