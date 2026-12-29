"""Database access. Every tenant connection uses that tenant's own credential."""

import asyncio
from typing import Any

import mssql_python
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from app.config import Settings, _Base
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


class Databases:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._mongo: dict[str, AsyncMongoClient] = {}

    def _database(self, name: str, user: str, password: str) -> AsyncDatabase:
        if name not in self._mongo:
            self._mongo[name] = AsyncMongoClient(
                self._settings.mongo_host,
                self._settings.mongo_port,
                username=user,
                password=password,
                authSource=name,
                directConnection=True,
                serverSelectionTimeoutMS=int(self._settings.health_timeout_seconds * 1000),
            )
        return self._mongo[name][name]

    @property
    def jcds(self) -> AsyncDatabase:
        password = self._settings.jcds_password.get_secret_value()
        return self._database(JCDS_DATABASE, JCDS_USER, password)

    def registry(self, tenant: TenantContext) -> AsyncDatabase:
        return self._database(
            tenant.registry_database,
            tenant.registry_user,
            self._settings.registry_password(tenant.client_id),
        )

    async def sql(
        self, tenant: TenantContext, query: str, params: tuple = ()
    ) -> list[dict[str, Any]]:
        """Runs one parameterised read in the tenant's own SQL Server database."""

        def run() -> list[dict[str, Any]]:
            connection = sql_connect(
                self._settings,
                tenant.sql_database,
                tenant.sql_user,
                self._settings.sql_password(tenant.client_id),
                timeout=max(1, round(self._settings.health_timeout_seconds)),
            )
            try:
                cursor = connection.cursor()
                cursor.execute(query, params)
                columns = [c[0] for c in cursor.description]
                return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
            finally:
                connection.close()

        return await asyncio.to_thread(run)

    async def close(self) -> None:
        for client in self._mongo.values():
            await client.close()
        self._mongo.clear()
