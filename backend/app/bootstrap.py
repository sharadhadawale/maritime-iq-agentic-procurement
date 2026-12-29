"""One-off setup: python -m app.bootstrap

Creates each database with its own restricted account, then loads the fictional
data. Safe to run again. Only this job holds administrator credentials.
"""

import re
import uuid
from datetime import UTC, datetime
from pathlib import Path

from psycopg import sql as pg
from pymongo import MongoClient, ReplaceOne, UpdateOne
from pymongo.errors import OperationFailure

from app.config import AdminSettings, DuplicateLimits
from app.databases import (
    JCDS_DATABASE,
    JCDS_USER,
    postgres_connect,
    sql_connect,
    tenant_sql_connect,
)
from app.demo_data import BANKS, CLIENTS
from app.duplicates import compare, new_pair
from app.names import reference_key
from app.registration import PROFILE_FIELDS
from app.seed import build_dataset
from app.tenancy import TenantContext

SCRIPTS = sorted((Path(__file__).parent / "sql").glob("*.sql"))
KNOWLEDGE_SCRIPTS = sorted((Path(__file__).parent / "sql" / "knowledge").glob("*.sql"))
POSTGRES_ADMIN = "erp"
SEED_VERSION = 2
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
    prefix = settings.database_prefix
    for database, user, password in accounts:
        database = prefix + database
        # The account lives in its own database and can reach no other.
        account = {"pwd": password, "roles": [{"role": "readWrite", "db": database}]}
        try:
            client[database].command("updateUser", user, **account)
        except OperationFailure as exc:
            if exc.code != USER_NOT_FOUND:
                raise
            client[database].command("createUser", user, **account)
    jcds = client[prefix + JCDS_DATABASE]
    owner = [("supplier_id", 1), ("client_id", 1)]
    for name in ("portal_transactions", "portal_rfqs", "portal_orders"):
        jcds[name].create_index(owner)
    jcds.registration_requests.create_index("client_id")
    jcds.supplier_subscriptions.create_index("supplier_id")
    jcds.duplicate_pairs.create_index("supplier_ids")
    # Two suppliers can never share a tax or registration number.
    for key in ("tax_key", "registration_key"):
        jcds.suppliers.create_index(
            key, unique=True, partialFilterExpression={key: {"$type": "string"}}
        )
    databases = [jcds, *(client[prefix + TenantContext(c).registry_database] for c in CLIENTS)]
    for database in databases:
        database.outbox.create_index([("status", 1), ("occurred_at", 1)])
    for registry in databases[1:]:
        registry.contact_card_history.create_index([("supplier_id", 1), ("version", -1)])
        registry.vessel_deliveries.create_index([("status", 1), ("next_attempt_at", 1)])
        same_file = [("owner_id", 1), ("kind", 1), ("sha256", 1), ("rfq_id", 1)]
        registry.documents.create_index(same_file, unique=True)
        registry.documents.create_index([("series_id", 1), ("version", 1)], unique=True)
        registry.documents.create_index("sha256")
        registry.assistant_runs.create_index([("at", -1)])
        registry.model_usage.create_index([("at", -1)])
        # Only used to count calls in the last minute, so old ones are removed.
        registry.tool_calls.create_index("at", expireAfterSeconds=7 * 86_400)
        registry.tool_calls.create_index([("user", 1), ("at", -1)])
    return client


def set_up_sql(settings: AdminSettings, tenant: TenantContext) -> None:
    """CREATE LOGIN takes no parameters, so names and passwords are checked instead.

    Names come from TenantContext, which allows lower-case letters and digits only.
    """
    prefix = settings.database_prefix
    database, user = prefix + tenant.sql_database, prefix + tenant.sql_user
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
        for script in SCRIPTS:
            for batch in re.split(r"(?m)^GO\s*$", script.read_text(encoding="utf-8")):
                if batch.strip():
                    cursor.execute(batch)
        for bank in BANKS:
            cursor.execute(
                "IF NOT EXISTS (SELECT 1 FROM accounting.bank_master WHERE bank_code = ?) "
                "INSERT INTO accounting.bank_master VALUES (?, ?, ?)",
                (bank["bank_code"], *bank.values()),
            )
        cursor.execute(
            f"IF USER_ID('{user}') IS NULL CREATE USER [{user}] FOR LOGIN [{user}]; "
            f"GRANT SELECT, INSERT, UPDATE ON SCHEMA::procurement TO [{user}]; "
            f"GRANT SELECT, INSERT, UPDATE ON SCHEMA::accounting TO [{user}]; "
            f"DENY UPDATE ON procurement.audit_log TO [{user}]; "
            f"DENY UPDATE ON accounting.audit_log TO [{user}]; "
            f"DENY INSERT, UPDATE ON accounting.bank_master TO [{user}]; "
            f"DENY UPDATE ON procurement.supplier_evaluation TO [{user}]; "
            f"DENY INSERT, UPDATE ON procurement.prediction_model TO [{user}]"
        )
    finally:
        connection.close()


def set_up_knowledge(settings: AdminSettings, tenant: TenantContext) -> None:
    """The search index: a database per client that no other client's account can open."""
    prefix = settings.database_prefix
    database_name, user_name = prefix + tenant.knowledge_database, prefix + tenant.knowledge_user
    database, user = pg.Identifier(database_name), pg.Identifier(user_name)
    password = pg.Literal(settings.knowledge_password(tenant.client_id))
    admin = settings.postgres_password.get_secret_value()

    def connect(name: str):
        return postgres_connect(
            settings, name, POSTGRES_ADMIN, admin, autocommit=True, connect_timeout=15
        )

    with connect("knowledge") as server:
        found = server.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user_name,)).fetchone()
        verb = pg.SQL("ALTER" if found else "CREATE")
        server.execute(pg.SQL("{} ROLE {} LOGIN PASSWORD {}").format(verb, user, password))
        known = "SELECT 1 FROM pg_database WHERE datname = %s"
        if not server.execute(known, (database_name,)).fetchone():
            server.execute(pg.SQL("CREATE DATABASE {}").format(database))
        server.execute(pg.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(database))
        server.execute(pg.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, user))
    with connect(database_name) as connection:
        for script in KNOWLEDGE_SCRIPTS:
            connection.execute(script.read_text(encoding="utf-8"))
        rights = "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}"
        connection.execute(pg.SQL(rights).format(user))


def _replace(collection, records: list[dict], key: str) -> None:
    operations = []
    for record in records:
        body = {k: v for k, v in record.items() if k != key}
        operations.append(ReplaceOne({"_id": record[key]}, {"_id": record[key]} | body, True))
    collection.bulk_write(operations)


def load_duplicates(client: MongoClient, prefix: str, suppliers: list[dict]) -> None:
    """Asks about the seeded possible duplicate. A later answer is never overwritten."""
    known = {s["supplier_id"]: s | {"_id": s["supplier_id"]} for s in suppliers}
    settings = DuplicateLimits()
    for supplier in known.values():
        if twin := known.get(supplier["possible_duplicate_of"]):
            record = new_pair(supplier, twin, compare(supplier, twin, settings))
            client[prefix + JCDS_DATABASE].duplicate_pairs.update_one(
                {"_id": record.pop("_id")}, {"$setOnInsert": record}, upsert=True
            )


def add_vessels(client: MongoClient, prefix: str, vessels: list[dict]) -> None:
    """Vessels that a later phase added. Existing ones keep what users have changed."""
    for tenant in map(TenantContext, CLIENTS):
        missing = [
            UpdateOne(
                {"_id": v["vessel_id"]},
                {"$setOnInsert": {"name": v["name"], "online": True}},
                upsert=True,
            )
            for v in vessels
            if v["client_id"] == tenant.client_id
        ]
        client[prefix + tenant.registry_database].vessels.bulk_write(missing)


def load_mongo(client: MongoClient, prefix: str, data: dict[str, list[dict]]) -> bool:
    """Loads the starting records once. Later runs keep whatever users have changed."""
    jcds = client[prefix + JCDS_DATABASE]
    marker = jcds.meta.find_one({"_id": "seed"})
    if marker and marker["version"] >= SEED_VERSION:
        return False
    at = datetime.now(UTC)
    suppliers = [
        s
        | {
            "tax_key": reference_key(s["tax_reference"]),
            "registration_key": reference_key(s["registration_number"]),
            "profile_version": 1,
        }
        for s in data["suppliers"]
    ]
    _replace(jcds.suppliers, suppliers, "supplier_id")
    jcds.counters.replace_one({"_id": "supplier"}, {"value": len(suppliers)}, upsert=True)
    details = {s["supplier_id"]: {k: s[k] for k in PROFILE_FIELDS} for s in suppliers}
    requests = [
        r
        | {
            "type": "NEW",
            "details": details[r["supplier_id"]],
            "matched_supplier_id": None,
            "similar_suppliers": [],
            "version": 1,
            "client_version": 1,
            "jcds_version": 1,
            "created_by": "seed",
            "created_at": at,
            "updated_at": at,
            "history": [{"status": r["status"], "at": at, "by": "seed", "note": None}],
        }
        for r in data["registration_requests"]
    ]
    _replace(jcds.registration_requests, requests, "request_id")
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
    history = [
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
    _replace(jcds.portal_transactions, history, "transaction_id")

    private = {"tax_key", "registration_key"}
    profiles = {
        s["supplier_id"]: {k: v for k, v in s.items() if k not in private} for s in suppliers
    }
    for tenant in map(TenantContext, CLIENTS):
        registry = client[prefix + tenant.registry_database]

        def own(records: list[dict], client_id: str = tenant.client_id) -> list[dict]:
            return [
                {k: v for k, v in r.items() if k != "client_id"}
                for r in records
                if r["client_id"] == client_id
            ]

        links = own(data["supplier_links"])
        assigned = {link["supplier_id"]: link["vessel_ids"] for link in links}
        _replace(registry.suppliers, [profiles[s] for s in assigned], "supplier_id")
        _replace(
            registry.vessels, [v | {"online": True} for v in own(data["vessels"])], "vessel_id"
        )
        _replace(registry.registration_requests, own(requests), "request_id")
        cards = [
            {
                "supplier_id": c["supplier_id"],
                "contact": {"name": c["contact_name"], "email": c["email"], "phone": ""},
                "vessel_ids": assigned[c["supplier_id"]],
                "finance": {
                    "bank_code": BANKS[0]["bank_code"],
                    "account_reference": c["finance"]["bank_reference"],
                    "currency": "USD",
                    "entered_by": "seed.maker",
                    "entry": 1,
                },
                "version": 1,
                "updated_by": "seed",
                "updated_at": at,
            }
            for c in own(data["contact_cards"])
        ]
        _replace(registry.contact_cards, cards, "supplier_id")
        snapshots = [c | {"id": f"{c['supplier_id']}:1"} for c in cards]
        _replace(registry.contact_card_history, snapshots, "id")
        registry.supplier_links.drop()  # P0 only; its contents moved to the two above.
        # The worker builds the SQL Server and vessel records through the normal route.
        events = [
            {
                "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{tenant.client_id}:{c['supplier_id']}")),
                "event_type": "contact_card.saved",
                "client_id": tenant.client_id,
                "aggregate_id": c["supplier_id"],
                "aggregate_version": 1,
                "correlation_id": "seed",
                "occurred_at": at,
                "status": "PENDING",
                "status_at": at,
                "attempts": 0,
                "replays": 0,
                "error": None,
            }
            for c in cards
        ]
        _replace(registry.outbox, events, "id")
    jcds.meta.replace_one({"_id": "seed"}, {"version": SEED_VERSION}, upsert=True)
    return True


def load_sql(settings: AdminSettings, tenant: TenantContext, data: dict[str, list[dict]]) -> None:
    """Uses the client's own restricted account, which also proves its permissions."""

    def own(name: str) -> list[dict]:
        return [r for r in data[name] if r["client_id"] == tenant.client_id]

    names = {s["supplier_id"]: s["legal_name"] for s in data["suppliers"]}
    connection = tenant_sql_connect(settings, tenant, 15)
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
        for d in own("delivery_records"):
            cursor.execute(
                "IF NOT EXISTS (SELECT 1 FROM procurement.delivery_record "
                "WHERE transaction_id = ?) INSERT INTO procurement.delivery_record "
                "(transaction_id, promised_on, delivered_on, accepted_quantity) "
                "VALUES (?, ?, ?, ?)",
                (
                    d["transaction_id"],
                    d["transaction_id"],
                    d["promised_on"],
                    d["delivered_on"],
                    d["accepted_quantity"],
                ),
            )
        for card in own("contact_cards"):
            _load_account(cursor, card)
        connection.commit()
    finally:
        connection.close()


def _load_account(cursor, card: dict) -> None:
    """Gives each supplier the bank account it already had when P1 began."""
    reference = card["finance"]["bank_reference"]
    verified = card["finance"]["status"] == "VERIFIED"
    cursor.execute(
        "INSERT INTO accounting.bank_account (supplier_key, bank_code, account_reference, "
        "currency, status, entered_by, decided_by, decided_at) "
        "SELECT m.supplier_key, ?, ?, 'USD', ?, 'seed.maker', ?, SYSUTCDATETIME() "
        "FROM procurement.supplier_master m WHERE m.jcds_supplier_id = ? AND NOT EXISTS "
        "(SELECT 1 FROM accounting.bank_account a WHERE a.supplier_key = m.supplier_key)",
        (
            BANKS[0]["bank_code"],
            reference,
            "VERIFIED" if verified else "PENDING",
            "seed.checker" if verified else None,
            card["supplier_id"],
        ),
    )
    cursor.execute(
        "INSERT INTO accounting.supplier_payment_account (supplier_key, account_id, approved_by) "
        "SELECT a.supplier_key, a.account_id, 'seed.checker' FROM accounting.bank_account a "
        "JOIN procurement.supplier_master m ON m.supplier_key = a.supplier_key "
        "WHERE m.jcds_supplier_id = ? AND a.account_reference = ? AND a.status = 'VERIFIED' "
        "AND NOT EXISTS (SELECT 1 FROM accounting.supplier_payment_account p "
        "WHERE p.supplier_key = a.supplier_key)",
        (card["supplier_id"], reference),
    )


def main(settings: AdminSettings | None = None) -> None:
    settings = settings or AdminSettings()
    mongo = set_up_mongo(settings)
    tenants = [TenantContext(c) for c in CLIENTS]
    for tenant in tenants:
        set_up_sql(settings, tenant)
        set_up_knowledge(settings, tenant)
    print(f"Created JCDS and {len(tenants)} isolated clients.")
    if settings.environment in ("local", "test"):
        data = build_dataset()
        for tenant in tenants:
            load_sql(settings, tenant, data)
        # Last, because it releases the events that the worker acts on.
        if load_mongo(mongo, settings.database_prefix, data):
            print("Loaded fictional data:", {k: len(v) for k, v in data.items()})
        else:
            print("Fictional data is already there; nothing was overwritten.")
        load_duplicates(mongo, settings.database_prefix, data["suppliers"])
        add_vessels(mongo, settings.database_prefix, data["vessels"])
    mongo.close()


if __name__ == "__main__":
    main()
