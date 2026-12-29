"""One-off setup: python -m app.bootstrap

Creates each database with its own restricted account, then loads the fictional
data. Safe to run again. Only this job holds administrator credentials.
"""

import re
from pathlib import Path

from pymongo import MongoClient, ReplaceOne
from pymongo.errors import OperationFailure

from app.config import AdminSettings
from app.databases import JCDS_DATABASE, JCDS_USER, sql_connect
from app.demo_data import CLIENTS
from app.seed import build_dataset
from app.tenancy import TenantContext

SCHEMA = Path(__file__).parent / "sql" / "001_foundation.sql"
_SAFE_PASSWORD = re.compile(r"[A-Za-z0-9]{16,128}")
USER_NOT_FOUND = 11


def set_up_mongo(settings: AdminSettings) -> MongoClient:
    client = MongoClient(
        settings.mongo_host,
        settings.mongo_port,
        username="root",
        password=settings.mongo_root_password.get_secret_value(),
        directConnection=True,
        serverSelectionTimeoutMS=10_000,
    )
    accounts = [(JCDS_DATABASE, JCDS_USER, settings.jcds_password.get_secret_value())]
    for tenant in map(TenantContext, CLIENTS):
        password = settings.registry_password(tenant.client_id)
        accounts.append((tenant.registry_database, tenant.registry_user, password))
    for database, user, password in accounts:
        # The account lives in its own database and can reach no other.
        account = {"pwd": password, "roles": [{"role": "readWrite", "db": database}]}
        try:
            client[database].command("updateUser", user, **account)
        except OperationFailure as exc:
            if exc.code != USER_NOT_FOUND:
                raise
            client[database].command("createUser", user, **account)
    client.jcds.portal_transactions.create_index([("supplier_id", 1), ("client_id", 1)])
    client.jcds.registration_requests.create_index("client_id")
    client.jcds.supplier_subscriptions.create_index("supplier_id")
    return client


def set_up_sql(settings: AdminSettings, tenant: TenantContext) -> None:
    """CREATE LOGIN takes no parameters, so names and passwords are checked instead.

    Names come from TenantContext, which allows lower-case letters and digits only.
    """
    database, user = tenant.sql_database, tenant.sql_user
    password = settings.sql_password(tenant.client_id)
    if not _SAFE_PASSWORD.fullmatch(password):
        raise ValueError("SQL passwords must be 16 to 128 letters and digits")
    admin = settings.sqlserver_password.get_secret_value()

    master = sql_connect(settings, "master", "sa", admin, autocommit=True, timeout=15)
    try:
        cursor = master.cursor()
        cursor.execute(f"IF DB_ID('{database}') IS NULL CREATE DATABASE [{database}]")
        cursor.execute(
            f"IF SUSER_ID('{user}') IS NULL CREATE LOGIN [{user}] WITH PASSWORD='{password}', "
            f"DEFAULT_DATABASE=[{database}] ELSE ALTER LOGIN [{user}] WITH PASSWORD='{password}'"
        )
    finally:
        master.close()

    connection = sql_connect(settings, database, "sa", admin, autocommit=True, timeout=15)
    try:
        cursor = connection.cursor()
        for batch in re.split(r"(?m)^GO\s*$", SCHEMA.read_text(encoding="utf-8")):
            if batch.strip():
                cursor.execute(batch)
        cursor.execute(
            f"IF USER_ID('{user}') IS NULL CREATE USER [{user}] FOR LOGIN [{user}]; "
            f"GRANT SELECT, INSERT, UPDATE ON SCHEMA::procurement TO [{user}]"
        )
    finally:
        connection.close()


def _replace(collection, records: list[dict], key: str) -> None:
    operations = []
    for record in records:
        body = {k: v for k, v in record.items() if k != key}
        operations.append(ReplaceOne({"_id": record[key]}, {"_id": record[key]} | body, True))
    collection.bulk_write(operations)


def load_mongo(client: MongoClient, data: dict[str, list[dict]]) -> None:
    jcds = client[JCDS_DATABASE]
    _replace(jcds.suppliers, data["suppliers"], "supplier_id")
    _replace(jcds.registration_requests, data["registration_requests"], "request_id")
    subscriptions = [
        {
            "id": f"{link['client_id']}:{link['supplier_id']}",
            "client_id": link["client_id"],
            "supplier_id": link["supplier_id"],
        }
        for link in data["supplier_links"]
    ]
    _replace(jcds.supplier_subscriptions, subscriptions, "id")
    # The portal copy leaves out the price and the vessel: suppliers see what they need.
    portal = [
        {
            "transaction_id": t["transaction_id"],
            "client_id": t["client_id"],
            "supplier_id": t["supplier_id"],
            "kind": "PO",
            "issued_on": t["order_date"],
            "item": t["item"],
            "quantity": t["quantity"],
        }
        for t in data["purchase_transactions"]
    ]
    _replace(jcds.portal_transactions, portal, "transaction_id")
    for tenant in map(TenantContext, CLIENTS):
        registry = client[tenant.registry_database]
        for name, key in (
            ("supplier_links", "supplier_id"),
            ("contact_cards", "supplier_id"),
            ("vessels", "vessel_id"),
        ):
            own = [
                {k: v for k, v in r.items() if k != "client_id"}
                for r in data[name]
                if r["client_id"] == tenant.client_id
            ]
            _replace(registry[name], own, key)


def load_sql(settings: AdminSettings, tenant: TenantContext, data: dict[str, list[dict]]) -> None:
    """Uses the client's own restricted account, which also proves its permissions."""

    def own(name: str) -> list[dict]:
        return [r for r in data[name] if r["client_id"] == tenant.client_id]

    names = {s["supplier_id"]: s["legal_name"] for s in data["suppliers"]}
    connection = sql_connect(
        settings,
        tenant.sql_database,
        tenant.sql_user,
        settings.sql_password(tenant.client_id),
        timeout=15,
    )
    try:
        cursor = connection.cursor()
        for v in own("vessels"):
            cursor.execute(
                "IF NOT EXISTS (SELECT 1 FROM procurement.vessel WHERE vessel_id = ?) "
                "INSERT INTO procurement.vessel (vessel_id, vessel_name) VALUES (?, ?)",
                (v["vessel_id"], v["vessel_id"], v["name"]),
            )
        for link in own("supplier_links"):
            supplier = link["supplier_id"]
            cursor.execute(
                "IF NOT EXISTS (SELECT 1 FROM procurement.supplier_master "
                "WHERE jcds_supplier_id = ?) INSERT INTO procurement.supplier_master "
                "(jcds_supplier_id, legal_name) VALUES (?, ?)",
                (supplier, supplier, names[supplier]),
            )
            for vessel in link["vessel_ids"]:
                cursor.execute(
                    "INSERT INTO procurement.supplier_vessel (supplier_key, vessel_id) "
                    "SELECT m.supplier_key, ? FROM procurement.supplier_master m "
                    "WHERE m.jcds_supplier_id = ? AND NOT EXISTS (SELECT 1 FROM "
                    "procurement.supplier_vessel x WHERE x.supplier_key = m.supplier_key "
                    "AND x.vessel_id = ?)",
                    (vessel, supplier, vessel),
                )
        for t in own("purchase_transactions"):
            cursor.execute(
                "INSERT INTO procurement.purchase_transaction (transaction_id, supplier_key, "
                "vessel_id, order_date, item, quantity, unit_price, currency) "
                "SELECT ?, m.supplier_key, ?, ?, ?, ?, CAST(? AS DECIMAL(18,2)), ? "
                "FROM procurement.supplier_master m WHERE m.jcds_supplier_id = ? AND NOT EXISTS "
                "(SELECT 1 FROM procurement.purchase_transaction x WHERE x.transaction_id = ?)",
                (
                    t["transaction_id"],
                    t["vessel_id"],
                    t["order_date"],
                    t["item"],
                    t["quantity"],
                    t["unit_price"],
                    t["currency"],
                    t["supplier_id"],
                    t["transaction_id"],
                ),
            )
        connection.commit()
    finally:
        connection.close()


def main() -> None:
    settings = AdminSettings()
    mongo = set_up_mongo(settings)
    tenants = [TenantContext(c) for c in CLIENTS]
    for tenant in tenants:
        set_up_sql(settings, tenant)
    print(f"Created JCDS and {len(tenants)} isolated clients.")
    if settings.environment in ("local", "test"):
        data = build_dataset()
        load_mongo(mongo, data)
        for tenant in tenants:
            load_sql(settings, tenant, data)
        print("Loaded fictional data:", {k: len(v) for k, v in data.items()})
    mongo.close()


if __name__ == "__main__":
    main()
