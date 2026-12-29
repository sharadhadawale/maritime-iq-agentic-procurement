"""Runs against the real Docker Compose services with the seeded data.

Skipped, visibly, when the services are not running.
"""

import asyncio
import socket
import uuid
from datetime import UTC, datetime

import aio_pika
import pytest
from fastapi.testclient import TestClient
from pymongo.errors import OperationFailure

from app.config import Settings
from app.databases import Databases, sql_connect
from app.demo_data import USERS
from app.main import create_app
from app.messaging import Event, Topology, connect, declare, publish
from app.security import issue_token
from app.seed import build_dataset
from app.tenancy import TenantContext
from app.worker import PROBE_EVENT, SyncWorker, foundation_handler

NORTH, BLUE = TenantContext("northstar"), TenantContext("bluewake")
DATA = build_dataset()


def _reachable(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return True
    except OSError:
        return False


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not all(map(_reachable, (27017, 1433, 5672))),
        reason="Docker Compose services are not running",
    ),
]


@pytest.fixture(scope="module")
def live() -> Settings:
    return Settings(worker_retry_delay_ms=100, worker_max_attempts=3, health_timeout_seconds=5)


@pytest.fixture(scope="module")
def api(live):
    with TestClient(create_app(live)) as client:
        yield client


@pytest.fixture
def get(api, live):
    def _get(user: str, path: str, client_id: str | None = None):
        headers = {"Authorization": f"Bearer {issue_token(live, user, USERS[user])}"}
        if client_id:
            headers["X-Client-ID"] = client_id
        return api.get(path, headers=headers)

    return _get


def expected_suppliers(client_id: str) -> list[str]:
    return sorted(
        link["supplier_id"] for link in DATA["supplier_links"] if link["client_id"] == client_id
    )


# --- API over real databases


def test_every_dependency_accepts_the_application_credentials(api):
    body = api.get("/health/ready").json()
    assert {d["name"]: d["status"] for d in body["dependencies"]} == {
        "jcds": "up",
        "rabbitmq": "up",
        "registry:northstar": "up",
        "registry:bluewake": "up",
        "sqlserver:northstar": "up",
        "sqlserver:bluewake": "up",
    }


@pytest.mark.parametrize(
    ("user", "client_id"), [("nina.northstar", "northstar"), ("ben.bluewake", "bluewake")]
)
def test_client_sees_exactly_its_own_suppliers(get, user, client_id):
    body = get(user, "/api/v1/suppliers", client_id).json()
    assert [s["supplier_id"] for s in body] == expected_suppliers(client_id)
    own = {v["vessel_id"] for v in DATA["vessels"] if v["client_id"] == client_id}
    assert {v for s in body for v in s["vessel_ids"]} <= own


def test_finance_status_differs_per_client(get):
    path = "/api/v1/suppliers/SUP-008"
    north = get("nina.northstar", path, "northstar").json()
    blue = get("ben.bluewake", path, "bluewake").json()
    assert north["eligibility"] == {"eligible": False, "reasons": ["FINANCE_UNVERIFIED"]}
    assert blue["eligibility"] == {"eligible": True, "reasons": []}


def test_another_clients_supplier_looks_like_a_missing_one(get):
    other = get("nina.northstar", "/api/v1/suppliers/SUP-003", "northstar")
    missing = get("nina.northstar", "/api/v1/suppliers/SUP-999", "northstar")
    assert other.status_code == missing.status_code == 404
    assert other.json()["error"]["message"] == missing.json()["error"]["message"]


def test_registration_requests_are_client_specific(get):
    body = get("ben.bluewake", "/api/v1/registration-requests", "bluewake").json()
    expected = [r for r in DATA["registration_requests"] if r["client_id"] == "bluewake"]
    assert sorted(r["request_id"] for r in body) == sorted(r["request_id"] for r in expected)


def test_purchase_transactions_are_client_specific(get):
    seen = {}
    for user, client_id in (("nina.northstar", "northstar"), ("ben.bluewake", "bluewake")):
        path = "/api/v1/purchase-transactions?limit=100"
        seen[client_id] = {t["transaction_id"] for t in get(user, path, client_id).json()}
        assert seen[client_id] == {
            t["transaction_id"]
            for t in DATA["purchase_transactions"]
            if t["client_id"] == client_id
        }
    assert not seen["northstar"] & seen["bluewake"]


def test_supplier_sees_only_its_own_portal_transactions(get):
    body = get("sam.supplier", "/api/v1/portal/transactions?limit=100").json()
    expected = [t for t in DATA["purchase_transactions"] if t["supplier_id"] == "SUP-001"]
    assert {t["transaction_id"] for t in body} == {t["transaction_id"] for t in expected}
    assert {t["client_id"] for t in body} == {"northstar", "bluewake"}
    only = get("sam.supplier", "/api/v1/portal/transactions?limit=100&client_id=bluewake").json()
    assert {t["client_id"] for t in only} == {"bluewake"}


def test_supplier_cannot_open_a_client_it_does_not_serve(get):
    response = get("bea.supplier", "/api/v1/portal/transactions?client_id=bluewake")
    assert response.status_code == 403


# --- The databases refuse the wrong credential even if the application has a bug


def test_mongo_credentials_cannot_cross_databases(live):
    async def check():
        databases = Databases(live)
        try:
            north = databases.registry(NORTH).client
            jcds = databases.jcds.client
            await north[NORTH.registry_database].contact_cards.find_one()
            for client, name in (
                (north, BLUE.registry_database),
                (north, "jcds"),
                (jcds, NORTH.registry_database),
            ):
                with pytest.raises(OperationFailure, match="not authorized"):
                    await client[name].contact_cards.find_one()
        finally:
            await databases.close()

    asyncio.run(check())


def test_sql_credentials_cannot_cross_databases(live):
    password = live.sql_password("northstar")
    with pytest.raises(Exception, match="(?i)cannot open database|login failed"):
        sql_connect(live, BLUE.sql_database, NORTH.sql_user, password, timeout=5)
    connection = sql_connect(live, NORTH.sql_database, NORTH.sql_user, password, timeout=5)
    try:
        cursor = connection.cursor()
        with pytest.raises(Exception, match="(?i)not able to access|permission"):
            cursor.execute("SELECT * FROM erp_bluewake.procurement.supplier_master")
        with pytest.raises(Exception, match="(?i)permission"):
            cursor.execute("DROP TABLE procurement.purchase_transaction")
    finally:
        connection.close()


def test_sql_refuses_a_purchase_for_an_unassigned_vessel(live):
    connection = sql_connect(
        live, NORTH.sql_database, NORTH.sql_user, live.sql_password("northstar"), timeout=5
    )
    try:
        # SUP-008 is assigned to VSL-N1 only.
        with pytest.raises(Exception, match="fk_purchase_supplier_vessel"):
            connection.cursor().execute(
                "INSERT INTO procurement.purchase_transaction SELECT 'PT-BAD', supplier_key, "
                "'VSL-N2', '2026-01-01', 'x', 1, 1, 'USD' FROM procurement.supplier_master "
                "WHERE jcds_supplier_id = 'SUP-008'"
            )
    finally:
        connection.rollback()
        connection.close()


def test_mongo_transaction_rolls_back(live):
    async def check():
        databases = Databases(live)
        try:
            registry = databases.registry(NORTH)
            key = f"rollback-{uuid.uuid4()}"
            async with registry.client.start_session() as session:
                await session.start_transaction()
                await registry.processed_events.insert_one({"_id": key}, session=session)
                await session.abort_transaction()
            assert await registry.processed_events.find_one({"_id": key}) is None
        finally:
            await databases.close()

    asyncio.run(check())


# --- Messaging, on temporary queues so the running worker is not involved


def make_event(**overrides) -> Event:
    values = {
        "event_id": uuid.uuid4(),
        "event_type": PROBE_EVENT,
        "client_id": "northstar",
        "occurred_at": datetime.now(UTC),
        "correlation_id": "test",
    }
    return Event(**(values | overrides))


async def run_worker(settings, handler, bodies: list, until) -> tuple[list, int]:
    """Runs a worker until `until()` is true. Returns dead messages and those left over."""
    topology = Topology(prefix=f"test-{uuid.uuid4().hex[:8]}.")
    connection = await connect(settings)
    async with connection:
        channel = await connection.channel(publisher_confirms=True)
        exchange, queue = await declare(channel, topology, settings.worker_retry_delay_ms)
        dead = await channel.get_queue(topology.dead)
        for body in bodies:
            if isinstance(body, Event):
                await publish(exchange, body)
            else:
                await exchange.publish(aio_pika.Message(body), routing_key="raw")
        stop = asyncio.Event()
        task = asyncio.create_task(SyncWorker(settings, handler, topology).run(stop))
        found = []
        try:
            async with asyncio.timeout(10):
                while not until(found):
                    if message := await dead.get(no_ack=True, fail=False):
                        found.append(message)
                    await asyncio.sleep(0.05)
        finally:
            stop.set()
            await task
            left = (await channel.declare_queue(topology.queue, passive=True)).declaration_result
            for name in (topology.queue, topology.retry, topology.dead):
                await channel.queue_delete(name)
            await channel.exchange_delete(topology.exchange)
        return found, left.message_count


def test_temporary_failure_is_retried_then_succeeds(live):
    attempts, done = [], []

    async def flaky(event):
        attempts.append(event.event_id)
        if len(attempts) < 3:
            raise ConnectionError
        done.append(event.event_id)

    dead, left = asyncio.run(run_worker(live, flaky, [make_event()], lambda _: done))
    assert (len(attempts), len(done), dead, left) == (3, 1, [], 0)


def test_lasting_failure_goes_to_the_dead_queue_after_three_attempts(live):
    attempts = []

    async def broken(event):
        attempts.append(1)
        raise ConnectionError

    dead, _ = asyncio.run(run_worker(live, broken, [make_event()], lambda found: found))
    assert len(attempts) == 3
    assert dead[0].headers["x-reason"] == "ConnectionError"


def test_bad_messages_are_not_retried(live):
    databases = Databases(live)
    calls = []
    inner = foundation_handler(databases)

    async def counting(event):
        calls.append(event.client_id)
        await inner(event)

    bodies = [
        b"not json",
        make_event(client_id="intruder"),
        make_event(event_type="bank.change"),
    ]
    dead, _ = asyncio.run(run_worker(live, counting, bodies, lambda found: len(found) == 3))
    assert sorted(m.headers["x-reason"] for m in dead) == [
        "invalid message",
        "unknown client",
        "unsupported event type",
    ]
    assert len(calls) == 2


def test_duplicate_event_has_one_effect_in_the_right_registry(live):
    event = make_event()

    async def check():
        databases = Databases(live)
        handled = []
        inner = foundation_handler(databases)

        async def counting(e):
            await inner(e)
            handled.append(e.event_id)

        try:
            await run_worker(live, counting, [event, event], lambda _: len(handled) == 2)
            key = {"_id": str(event.event_id)}
            north = await databases.registry(NORTH).processed_events.count_documents(key)
            blue = await databases.registry(BLUE).processed_events.count_documents(key)
            await databases.registry(NORTH).processed_events.delete_one(key)
            return north, blue
        finally:
            await databases.close()

    assert asyncio.run(check()) == (1, 0)


def test_publishing_fails_loudly_when_the_broker_is_unreachable(live):
    offline = live.model_copy(update={"rabbitmq_port": 1})
    with pytest.raises(OSError):
        asyncio.run(connect(offline))
