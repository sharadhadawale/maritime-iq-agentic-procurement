"""Checks the running Docker Compose stack, including outages and recovery.

Stops and restarts the local containers. No data is removed.
"""

import asyncio
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import get_settings  # noqa: E402
from app.databases import Databases  # noqa: E402
from app.demo_data import CLIENTS  # noqa: E402
from app.messaging import Event, Topology, connect, publish  # noqa: E402
from app.tenancy import TenantContext  # noqa: E402

LONG_RUNNING = {"mongodb", "sqlserver", "rabbitmq", "api", "worker"}
results: list[bool] = []


def report(name: str, ok: bool, detail: str = "") -> None:
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}{f'  ({detail})' if detail else ''}", flush=True)


def compose(*args: str) -> str:
    done = subprocess.run(
        ["docker", "compose", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8"
    )
    if done.returncode:
        raise RuntimeError(done.stderr.strip()[-400:])
    return done.stdout


def states() -> dict[str, str]:
    rows = [json.loads(line) for line in compose("ps", "-a", "--format", "json").splitlines()]
    return {r["Service"]: r["Health"] or f"{r['State']}:{r['ExitCode']}" for r in rows}


def down() -> set[str] | None:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/health/ready", timeout=8) as r:
            body = json.load(r)
    except urllib.error.HTTPError as exc:
        body = json.load(exc)
    except OSError:
        return None
    return {d["name"] for d in body["dependencies"] if d["status"] == "down"}


def wait_for(check, seconds: int) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(1)
    return False


async def counts(databases: Databases) -> dict[str, int]:
    found = {"jcds suppliers": await databases.jcds.suppliers.count_documents({})}
    for tenant in map(TenantContext, CLIENTS):
        cards = databases.registry(tenant).contact_cards
        found[f"{tenant.client_id} cards"] = await cards.count_documents({})
        rows = await databases.sql(
            tenant, "SELECT COUNT(*) AS n FROM procurement.purchase_transaction"
        )
        found[f"{tenant.client_id} purchases"] = rows[0]["n"]
    return found


async def read_counts() -> dict[str, int]:
    databases = Databases(get_settings())
    try:
        return await counts(databases)
    finally:
        await databases.close()


async def probe_worker() -> bool:
    """Sends an event through the real queue and waits for the worker container."""
    settings = get_settings()
    event = Event(
        event_id=uuid.uuid4(),
        event_type="foundation.probe",
        client_id="northstar",
        occurred_at=datetime.now(UTC),
        correlation_id="validate",
    )
    connection = await connect(settings)
    async with connection:
        channel = await connection.channel(publisher_confirms=True)
        await publish(await channel.get_exchange(Topology().exchange), event)
    databases = Databases(settings)
    try:
        inbox = databases.registry(TenantContext("northstar")).processed_events
        for _ in range(60):
            if await inbox.find_one({"_id": str(event.event_id)}):
                return True
            await asyncio.sleep(0.25)
        return False
    finally:
        await databases.close()


def main() -> int:
    compose("config", "-q")
    report("Compose file is valid", True)
    now = states()
    report("Services are healthy", all(now.get(s) == "healthy" for s in LONG_RUNNING), str(now))
    report("Bootstrap finished without errors", now.get("bootstrap") == "exited:0")
    report("API can sign in to every store", down() == set())
    report("Worker processes an event", asyncio.run(probe_worker()))

    before = asyncio.run(read_counts())
    compose("stop", "-t", "15", "rabbitmq", "sqlserver")
    expected = {"rabbitmq", *(f"sqlserver:{c}" for c in CLIENTS)}
    report("Outage is reported, and only for what is down", wait_for(lambda: down() == expected, 15))
    now = states()
    running = all(not now[s].startswith("exited") for s in ("api", "worker"))
    report("API and worker keep running during the outage", running)

    compose("start", "rabbitmq", "sqlserver")
    compose("restart", "-t", "15", "mongodb")
    report("API recovers without a restart", wait_for(lambda: down() == set(), 90))
    healthy = wait_for(lambda: all(states().get(s) == "healthy" for s in LONG_RUNNING), 60)
    report("All services are healthy again", healthy)
    report("Worker reconnects and processes an event", asyncio.run(probe_worker()))
    after = asyncio.run(read_counts())
    report("Data is still there after the restarts", before == after, str(after))

    lines = (ROOT / ".env").read_text().splitlines()
    pairs = [line.split("=", 1) for line in lines if "=" in line]
    secrets = [v.strip() for k, v in pairs if "PASSWORD" in k or "SECRET" in k]
    logs = compose("logs", "--no-color")
    report("No secret appears in the container logs", not any(s and s in logs for s in secrets))

    print(f"\n{sum(results)} of {len(results)} checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
