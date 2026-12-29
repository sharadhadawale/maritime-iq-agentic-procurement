import asyncio
import os
import socket
import threading
import time
import uuid

import pytest
import uvicorn
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from psycopg import sql as pg
from pymongo import MongoClient

from app import bootstrap
from app.config import REPO_ROOT, AdminSettings, Settings
from app.databases import JCDS_DATABASE, Databases, postgres_connect, sql_connect
from app.demo_data import CLIENTS
from app.main import create_app
from app.mcp_server import create_mcp_app
from app.messaging import Topology, connect
from app.model_gateway import MockProvider, ModelGateway
from app.observability import use_tracer
from app.tenancy import TenantContext
from app.worker import SyncWorker, business_handler

# scripts/test.ps1 copies this from the backend image.
TESSDATA = REPO_ROOT / ".tessdata"
SECRET = "test-only-secret-" + "x" * 32


def make_settings(**overrides) -> Settings:
    values = {
        "environment": "test",
        "jwt_secret": SECRET,
        "model_provider": "mock",
        "rabbitmq_password": "unit-test",
        "jcds_password": "unit-test",
        "registry_northstar_password": "unit-test",
        "registry_bluewake_password": "unit-test",
        "sql_northstar_password": "unit-test",
        "sql_bluewake_password": "unit-test",
        "knowledge_northstar_password": "unit-test",
        "knowledge_bluewake_password": "unit-test",
        "tessdata_dir": TESSDATA,
    }
    return Settings(_env_file=None, **(values | overrides))


@pytest.fixture
def settings():
    return make_settings()


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings, checks={}))


@pytest.fixture
def sign_in(client):
    def _sign_in(user_id: str) -> dict[str, str]:
        response = client.post("/api/v1/demo/token", json={"user_id": user_id})
        assert response.status_code == 200
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return _sign_in


# --- Real services. The tests get databases of their own, so demo data is never touched.

# A second run at the same time needs another prefix, such as testb_.
PREFIX = os.environ.get("ERP_TEST_PREFIX", "test_")


def _reachable(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return True
    except OSError:
        return False


def _drop_test_databases(admin: AdminSettings) -> None:
    tenants = [TenantContext(c) for c in CLIENTS]
    password = admin.mongo_root_password.get_secret_value()
    mongo = MongoClient("127.0.0.1", username="root", password=password, directConnection=True)
    for name in (JCDS_DATABASE, *(t.registry_database for t in tenants)):
        mongo[PREFIX + name].command("dropAllUsersFromDatabase")
        mongo.drop_database(PREFIX + name)
    mongo.close()
    password = admin.sqlserver_password.get_secret_value()
    master = sql_connect(admin, "master", "sa", password, autocommit=True, timeout=15)
    cursor = master.cursor()
    for tenant in tenants:
        database, user = PREFIX + tenant.sql_database, PREFIX + tenant.sql_user
        cursor.execute(
            f"IF DB_ID('{database}') IS NOT NULL BEGIN "
            f"ALTER DATABASE [{database}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
            f"DROP DATABASE [{database}] END; "
            f"IF SUSER_ID('{user}') IS NOT NULL DROP LOGIN [{user}]"
        )
    master.close()
    password = admin.postgres_password.get_secret_value()
    with postgres_connect(admin, "knowledge", "erp", password, autocommit=True) as server:
        for tenant in tenants:
            database = pg.Identifier(PREFIX + tenant.knowledge_database)
            server.execute(pg.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(database))
            user = pg.Identifier(PREFIX + tenant.knowledge_user)
            server.execute(pg.SQL("DROP ROLE IF EXISTS {}").format(user))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def live():
    """Settings for freshly seeded test databases. They are dropped afterwards."""
    if not all(map(_reachable, (27017, 1433, 5672, 5432))):
        pytest.skip("Docker Compose services are not running")
    admin = AdminSettings(environment="test", database_prefix=PREFIX)
    _drop_test_databases(admin)
    bootstrap.main(admin)
    port = _free_port()
    yield Settings(
        environment="test",
        model_provider="mock",
        index_sweep_seconds=1,
        questions_per_minute=1000,
        tool_calls_per_minute=1000,
        mcp_url=f"http://127.0.0.1:{port}/mcp",
        mcp_allowed_hosts=(f"127.0.0.1:{port}",),
        database_prefix=PREFIX,
        worker_retry_delays_ms=(100, 100),
        worker_poll_seconds=0.05,
        vessel_retry_max_seconds=1,
        health_timeout_seconds=5,
        tessdata_dir=TESSDATA,
    )
    _drop_test_databases(admin)


@pytest.fixture(scope="session")
def api(live):
    with TestClient(create_app(live)) as client:
        yield client


def offline_model():
    return ModelGateway(MockProvider(), make_settings())


@pytest.fixture(scope="session")
def mcp_server(live):
    """The real MCP server, reached over HTTP like any other client would."""
    port = int(live.mcp_url.split(":")[2].split("/")[0])
    config = uvicorn.Config(create_mcp_app(live), port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    wait_for(lambda: server.started)
    yield live.mcp_url
    server.should_exit = True
    thread.join(10)


class SwitchModel:
    """The worker's model. A test may put another one inside."""

    name = "test-model"

    def __init__(self):
        self.inner = offline_model()

    async def find_fields(self, request):
        return await self.inner.find_fields(request)


class WorkerThread:
    """The real worker, on queues of its own. It can be stopped and started again."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.model = SwitchModel()
        self.tracer_provider = TracerProvider()  # A test may add an exporter.
        self.topology = Topology(prefix=f"test-{uuid.uuid4().hex[:8]}.")

    def start(self) -> None:
        self._ready = threading.Event()
        self._thread = threading.Thread(target=lambda: asyncio.run(self._run()), daemon=True)
        self._thread.start()
        assert self._ready.wait(10)

    async def _run(self) -> None:
        self._loop, self._stop = asyncio.get_running_loop(), asyncio.Event()
        self._ready.set()
        use_tracer(self.tracer_provider)
        databases = Databases(self.settings)
        handler = business_handler(databases, self.model)
        try:
            await SyncWorker(self.settings, handler, self.topology, databases).run(self._stop)
        finally:
            await databases.close()

    def stop(self) -> None:
        self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(15)
        assert not self._thread.is_alive()

    async def send(self, *events) -> None:
        from app.messaging import publish

        async with await connect(self.settings) as connection:
            channel = await connection.channel(publisher_confirms=True)
            exchange = await channel.get_exchange(self.topology.exchange)
            for event in events:
                await publish(exchange, event)

    async def remove_queues(self) -> None:
        async with await connect(self.settings) as connection:
            channel = await connection.channel()
            retries = (self.topology.retry(d) for d in self.settings.worker_retry_delays_ms)
            for name in {self.topology.queue, self.topology.dead, *retries}:
                await channel.queue_delete(name)
            await channel.exchange_delete(self.topology.exchange)


@pytest.fixture(scope="session")
def worker(live):
    thread = WorkerThread(live)
    thread.start()
    yield thread
    thread.stop()
    asyncio.run(thread.remove_queues())


def wait_for(check, seconds: float = 20):
    """Polls until `check()` is true and returns its value."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(0.05)
    raise AssertionError(f"nothing happened within {seconds} s")
