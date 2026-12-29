"""Load on separate API and MCP server processes over HTTP, and the time of single queries.

One computer runs the databases, the servers and the callers, so this compares settings and
finds bottlenecks. It does not predict production.
"""

import json
import os
import platform
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx2
from benchmark import times
from conftest import _free_port, wait_for
from test_workflows import NORTH, STAFF, VESSEL, day

from app.databases import postgres_connect, tenant_sql_connect
from app.demo_data import USERS
from app.embeddings import get_embedder
from app.retrieval import candidates
from app.security import issue_token
from app.tenancy import TenantContext

ASKERS = ("nina.northstar", "petra.northstar", "fay.northstar", "finn.northstar", "dev.northstar")
QUESTIONS = (
    "How often is the mechanical seal of the CWP-120 replaced?",
    "How tight should the bolts of the BAP-115 be?",
    "Which grease is right for the CWP-120 bearings?",
    "Where are the service engineers of Blue Anchor?",
    "Impeller clearance limit of the CWP-120",
)
TIMEOUT = 15


@contextmanager
def servers(live):
    """The API and the MCP server as they run in production: each in a process of its own."""
    ports = {"api": _free_port(), "mcp": _free_port()}
    environment = os.environ | {
        "ERP_ENVIRONMENT": "test",
        "ERP_DATABASE_PREFIX": live.database_prefix,
        "ERP_MODEL_PROVIDER": "mock",
        "ERP_QUESTIONS_PER_MINUTE": "1000",
        "ERP_TOOL_CALLS_PER_MINUTE": "1000",
        "ERP_MCP_URL": f"http://127.0.0.1:{ports['mcp']}/mcp",
        "ERP_MCP_ALLOWED_HOSTS": json.dumps([f"127.0.0.1:{ports['mcp']}"]),
        "ERP_LOG_LEVEL": "ERROR",
    }
    factories = {"api": "app.main:create_app", "mcp": "app.mcp_server:create_mcp_app"}
    running = [
        subprocess.Popen(  # noqa: S603 - fixed command
            [sys.executable, "-m", "uvicorn", "--factory", factories[name], "--no-access-log"]
            + ["--port", str(port), "--log-level", "warning"],
            env=environment,
        )
        for name, port in ports.items()
    ]

    def ready(port):
        try:
            return httpx2.get(f"http://127.0.0.1:{port}/health/live", timeout=2).is_success
        except httpx2.HTTPError:
            return False

    try:
        for port in ports.values():
            wait_for(lambda port=port: ready(port), 60)
        yield f"http://127.0.0.1:{ports['api']}/api/v1"
    finally:
        for process in running:
            process.terminate()
        for process in running:
            process.wait(15)


def _load(call, count: int, together: int) -> dict:
    spent, failed, timeouts = [], 0, 0

    def one(n):
        started = time.perf_counter()
        try:
            ok = call(n)
        except httpx2.TimeoutException:
            return None, "timeout"
        except httpx2.HTTPError:
            return None, "failed"
        return (time.perf_counter() - started) * 1000, "ok" if ok else "failed"

    begin = time.perf_counter()
    with ThreadPoolExecutor(together) as pool:
        for milliseconds, outcome in pool.map(one, range(count)):
            failed += outcome == "failed"
            timeouts += outcome == "timeout"
            if outcome == "ok":
                spent.append(milliseconds)
    seconds = time.perf_counter() - begin
    found = times(spent) if spent else {}
    return found | {
        "together": together,
        "requests": count,
        "per_second": round(len(spent) / seconds, 1),
        "failed": failed,
        "timeouts": timeouts,
    }


def load(live, rfq_id: str, base: str) -> dict:
    headers = {
        u: {"Authorization": f"Bearer {issue_token(live, u, USERS[u])}", "X-Client-ID": NORTH}
        for u in {*ASKERS, STAFF[NORTH]}
    }
    limits = httpx2.Limits(max_connections=50)
    with httpx2.Client(timeout=TIMEOUT, limits=limits) as http:

        def get(path):
            return lambda n: http.get(base + path, headers=headers[STAFF[NORTH]]).is_success

        def ask(*questions, wanted="ANSWERED"):
            def call(n):
                body = {"question": questions[n % len(questions)]}
                user = headers[ASKERS[n % len(ASKERS)]]
                r = http.post(f"{base}/assistant/questions", headers=user, json=body)
                return r.is_success and r.json()["status"] == wanted

            return call

        def new_rfq(n):
            body = {
                "title": f"Load test {n}",
                "vessel_id": VESSEL[NORTH],
                "currency": "USD",
                "quote_due": day(7),
                "required_by": day(30),
                "budget": "1000.00",
                "lines": [{"item": "Shackle", "quantity": "4", "unit": "EA"}],
                "supplier_ids": ["SUP-001"],
            }
            return http.post(f"{base}/rfqs", headers=headers[STAFF[NORTH]], json=body).is_success

        advice = f"Recommend a supplier for {rfq_id}"
        cold = {}
        for name, call in (("document question", ask(QUESTIONS[0])), ("agent", ask(advice))):
            started = time.perf_counter()
            assert call(0), name
            cold[name] = round((time.perf_counter() - started) * 1000)
        plans = {
            "Read one supplier (MongoDB, SQL Server)": (get("/suppliers/SUP-001"), 200),
            "Create an RFQ (SQL Server, outbox)": (new_rfq, 100),
            "Assistant: exact fact": (ask("What is the approval status of SUP-001?"), 200),
            "Assistant: document question": (ask(*QUESTIONS), 100),
            "Assistant: recommendation (agent)": (ask(advice), 60),
        }
        result = {}
        for name, (call, count) in plans.items():
            _load(call, 10, 2)  # Warm up. Not counted.
            result[name] = [_load(call, count, n) for n in (1, 5, 10, 20)]
    return {"first_question_after_a_start_ms": cold, "warm": result}


def queries(erp) -> dict:
    """Single statements, with and without opening a connection. One at a time, warm."""
    live, tenant, prefix = erp.live, TenantContext(NORTH), erp.live.database_prefix

    def timed(work, count=100):
        work()
        spent = []
        for _ in range(count):
            started = time.perf_counter()
            work()
            spent.append((time.perf_counter() - started) * 1000)
        return times(spent)

    history = (
        "SELECT item, COUNT(*) AS n, SUM(quantity * unit_price) AS total "
        "FROM procurement.purchase_transaction GROUP BY item"
    )

    def sql_open():
        tenant_sql_connect(live, tenant, 5).close()

    def postgres():
        return postgres_connect(
            live,
            prefix + tenant.knowledge_database,
            prefix + tenant.knowledge_user,
            live.knowledge_password(NORTH),
        )

    found = {"SQL Server: open and close a connection": timed(sql_open)}
    connection = tenant_sql_connect(live, tenant, 5)
    found["SQL Server: purchase totals by item"] = timed(
        lambda: connection.cursor().execute(history).fetchall()
    )
    connection.close()
    found["PostgreSQL: open and close a connection"] = timed(lambda: postgres().close())
    embedder = get_embedder(live.models_dir)
    question = QUESTIONS[0]
    vector = embedder.query(question)
    found["Embedding of one question (local model)"] = timed(lambda: embedder.query(question))
    with postgres() as pg:
        documents = [
            r["document_id"] for r in pg.execute("SELECT document_id FROM indexed_document")
        ]
        found["PostgreSQL: hybrid search"] = timed(
            lambda: candidates(pg, NORTH, documents, question, vector, 10)
        )

    async def mongo(db):
        suppliers, spent = db.registry(tenant).suppliers, []
        await suppliers.find_one({"_id": "SUP-001"})
        for _ in range(100):
            started = time.perf_counter()
            await suppliers.find_one({"_id": "SUP-001"})
            spent.append((time.perf_counter() - started) * 1000)
        return times(spent)

    found["MongoDB: one supplier"] = erp.database(mongo)
    return found


def computer() -> dict:
    return {
        "system": f"{platform.system()} {platform.release()} ({platform.version()})",
        "processor": platform.processor(),
        "logical_processors": os.cpu_count(),
    }
