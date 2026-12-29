"""Checks the running Docker Compose stack, including outages and recovery.

Stops and restarts the local containers. No data is removed.
"""

import asyncio
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import get_settings  # noqa: E402
from app.databases import Databases  # noqa: E402
from app.demo_data import CLIENTS  # noqa: E402
from app.messaging import Event, Topology, connect, publish  # noqa: E402
from app.tenancy import TenantContext  # noqa: E402
from demo_documents import read, sample  # noqa: E402

LONG_RUNNING = {
    "mongodb",
    "sqlserver",
    "rabbitmq",
    "postgres",
    "api",
    "worker",
    "mcp",
    "web",
    "jaeger",
}
WEB = "http://127.0.0.1:4200"
results: list[bool] = []


def report(name: str, ok: bool, detail: str = "") -> None:
    results.append(ok)
    print(
        f"{'PASS' if ok else 'FAIL'}  {name}{f'  ({detail})' if detail else ''}",
        flush=True,
    )


def compose(*args: str) -> str:
    done = subprocess.run(
        ["docker", "compose", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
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


def call(
    method: str,
    path: str,
    user: str,
    body: dict | None = None,
    correlation_id: str = "validate",
):
    """Goes through the web container, so its forwarding is checked as well."""

    def send(method, path, headers, body):
        data = json.dumps(body).encode() if body is not None else None
        headers |= {"Content-Type": "application/json"}
        request = urllib.request.Request(f"{WEB}/api/v1{path}", data, headers, method=method)
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)

    token = send("POST", "/demo/token", {}, {"user_id": user})["access_token"]
    headers = {"Authorization": f"Bearer {token}", "X-Client-ID": "northstar"}
    headers["X-Correlation-ID"] = correlation_id
    return send(method, path, headers, body)


def web_app_loads() -> bool:
    with urllib.request.urlopen(WEB, timeout=5) as response:
        return "<app-root>" in response.read().decode()


async def mcp_tools() -> int:
    """Signs in to the MCP container and calls one tool through the protocol."""
    token = call("POST", "/mcp-token", "nina.northstar", {})["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    async with (
        httpx2.AsyncClient(headers=headers) as http,
        Client(streamable_http_client("http://127.0.0.1:8100/mcp", http_client=http)) as client,
    ):
        found = await client.call_tool("supplier_lookup", {"supplier": "SUP-001"})
        return 0 if found.is_error else len((await client.list_tools()).tools)


def one_trace_for_a_question() -> set[str]:
    """Asks something new, then reads from the trace viewer which services took part."""
    number = uuid.uuid4().hex
    ask(f"How often is the seal of the CWP-120 replaced, case {number[:6]}?", number)
    clock = datetime.now(UTC)
    query = {
        "query.service_name": "maritime-erp-api",
        "query.operation_name": "POST /api/v1/assistant/questions",
        "query.start_time_min": (clock - timedelta(minutes=2)).isoformat(),
        "query.start_time_max": (clock + timedelta(minutes=2)).isoformat(),
        "query.search_depth": 50,
    }
    url = f"http://127.0.0.1:16686/api/v3/traces?{urllib.parse.urlencode(query)}"
    for _ in range(20):
        time.sleep(1)  # Spans are sent in the background, every five seconds.
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                text = response.read().decode()
        except urllib.error.HTTPError:  # Nothing has arrived yet.
            continue
        services: dict[str, set[str]] = {}
        wanted = None
        for r in json.loads(text)["result"]["resourceSpans"]:
            names = {a["key"]: a["value"] for a in r["resource"]["attributes"]}
            for span in (s for scope in r["scopeSpans"] for s in scope["spans"]):
                services.setdefault(span["traceId"], set()).add(names["service.name"]["stringValue"])
                if number in json.dumps(span.get("attributes", [])):
                    wanted = span["traceId"]
        if wanted and len(services[wanted]) > 1:
            return set() if "CWP-120" in text or "seal" in text else services[wanted]
    return set()


def ask(question: str, correlation_id: str = "validate") -> dict:
    body = {"question": question}
    return call("POST", "/assistant/questions", "dev.northstar", body, correlation_id)


def whole_order() -> bool:
    """The P1 demo registers a new company and stops with an error at the first failed step."""
    done = subprocess.run([sys.executable, ROOT / "scripts" / "demo.py"], capture_output=True)
    return done.returncode == 0


def save_card() -> int:
    """Saves SUP-001's Contact Card again, unchanged. Returns its new version."""
    path = "/suppliers/SUP-001/contact-card"
    card = call("GET", path, "nina.northstar")
    body = {"expected_version": card["version"]} | {k: card[k] for k in ("contact", "vessel_ids")}
    return call("PUT", path, "nina.northstar", body)["version"]


def in_sync(version: int) -> bool:
    rows = call("GET", "/sync/reconciliation", "nina.northstar")
    row = next(r for r in rows if r["supplier_id"] == "SUP-001")
    return (row["card_version"], row["result"]) == (version, "IN_SYNC")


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
    report(
        "Services are healthy",
        all(now.get(s) == "healthy" for s in LONG_RUNNING),
        str(now),
    )
    report("Bootstrap finished without errors", now.get("bootstrap") == "exited:0")
    report("API can sign in to every store", down() == set())
    report("Worker processes an event", asyncio.run(probe_worker()))

    report("Web app loads and reaches the API", web_app_loads() and bool(save_card()))

    report("MCP server offers its eight tools", asyncio.run(mcp_tools()) == 8)
    seal = "How often is the mechanical seal of the CWP-120 replaced?"
    found = ask(seal)
    report(
        "Assistant answers from a document through the MCP container",
        any("8,000 hours" in c["text"] for c in found["claims"]),
        "run scripts/demo-assistant.ps1 first" if not found["claims"] else "",
    )

    services = one_trace_for_a_question()
    report(
        "One trace covers API and MCP server, without the question's words",
        services == {"maritime-erp-api", "maritime-erp-mcp"},
        ", ".join(sorted(services)),
    )

    compose("stop", "-t", "5", "postgres", "mcp", "jaeger")
    index = {f"knowledge:{c}" for c in CLIENTS}
    report("Search index outage is reported", wait_for(lambda: down() == index, 15))
    lookup, search = ask("What is the approval status of SUP-001?"), ask(seal)
    report(
        "Without index, tools and trace viewer: facts still work, and nothing is invented",
        (lookup["status"], search["status"], search["claims"]) == ("ANSWERED", "ABSTAINED", []),
    )
    report("Without them, a whole order runs from registration to acknowledgement", whole_order())
    compose("start", "postgres", "mcp", "jaeger")
    recovered = wait_for(lambda: states().get("mcp") == "healthy" and down() == set(), 60)
    report(
        "Assistant answers again afterwards",
        recovered and ask(seal)["status"] == "ANSWERED",
    )

    before = asyncio.run(read_counts())
    compose("stop", "-t", "15", "rabbitmq", "sqlserver")
    expected = {"rabbitmq", *(f"sqlserver:{c}" for c in CLIENTS)}
    report(
        "Outage is reported, and only for what is down",
        wait_for(lambda: down() == expected, 15),
    )
    now = states()
    running = all(not now[s].startswith("exited") for s in ("api", "worker"))
    report("API and worker keep running during the outage", running)

    version = save_card()
    report("Contact Card can be saved during the outage", version > 0, f"version {version}")

    compose("start", "rabbitmq", "sqlserver")
    compose("restart", "-t", "15", "mongodb")
    report("API recovers without a restart", wait_for(lambda: down() == set(), 90))
    healthy = wait_for(lambda: all(states().get(s) == "healthy" for s in LONG_RUNNING), 60)
    report("All services are healthy again", healthy)
    report("Worker reconnects and processes an event", asyncio.run(probe_worker()))
    report(
        "The saved card reaches every system afterwards",
        wait_for(lambda: in_sync(version), 60),
    )
    scan = read("03-quality-certificate-scan.pdf", sample(3), "SUP-002", "QUALITY_CERTIFICATE")
    found = {f["name"]: f["value"] for f in scan["fields"]}
    ok = (scan["read_by"], found["certificate_number"]) == ("OCR", "FICT-QM-2002")
    report("Worker container reads a scan with OCR", ok)
    after = asyncio.run(read_counts())
    report("Data is still there after the restarts", before == after, str(after))

    lines = (ROOT / ".env").read_text().splitlines()
    pairs = [line.split("=", 1) for line in lines if "=" in line]
    secrets = [v.strip() for k, v in pairs if "PASSWORD" in k or "SECRET" in k]
    logs = compose("logs", "--no-color")
    report(
        "No secret appears in the container logs",
        not any(s and s in logs for s in secrets),
    )

    report("No bank or tax reference appears in the container logs", "FICT-" not in logs)

    print(f"\n{sum(results)} of {len(results)} checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
