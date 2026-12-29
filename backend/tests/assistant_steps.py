"""Steps shared by the P3 workflow tests: documents, MCP calls and questions."""

import asyncio
import json
import uuid

import httpx2
from conftest import wait_for
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from test_workflows import NORTH, STAFF, VESSEL, day
from test_workflows_documents import ANCHOR, CREST, Documents

from app import knowledge_samples
from app.demo_data import USERS
from app.model_gateway import ModelGateway, Reply
from app.samples import quotation, render
from app.security import Principal, issue_mcp_token
from app.tenancy import TenantContext

OCEAN_STAR, PUMP = "VSL-N3", "Marine water pump"
DEVELOPER = "dev.northstar"


class Scripted:
    """A model whose answers are fixed by the test."""

    name, mocked = "scripted", False

    def __init__(self, *answers):
        self.answers, self.tasks = list(answers), []

    async def answer(self, task):
        self.tasks.append(task)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return Reply(answer(task) if callable(answer) else answer, self.name, 1000, 100)


class Assistant(Documents):
    def ask(self, question, user=DEVELOPER, client=NORTH, expect=None):
        body = {"question": question}
        return self.call(user, "POST", "/assistant/questions", client, body, expect)

    def with_model(self, provider):
        """Replaces the model behind the gateway of the running API."""
        gateway = ModelGateway(provider, self.live, self.api.app.state.databases)
        self.api.app.state.model_gateway = gateway
        return provider

    def principal(self, user, client):
        u = USERS[user]
        return Principal(user, frozenset(u.roles), frozenset({client}))

    def mcp(self, work, user="nina.northstar", client=NORTH, token=None):
        """Runs `work(client)` with the official MCP client over HTTP."""
        token = token or issue_mcp_token(
            self.live, self.principal(user, client), TenantContext(client)
        )

        async def run():
            headers = {"Authorization": f"Bearer {token}"}
            async with (
                httpx2.AsyncClient(headers=headers) as http,
                Client(streamable_http_client(self.live.mcp_url, http_client=http)) as session,
            ):
                return await work(session)

        return asyncio.run(run())

    def tool(self, name, user="nina.northstar", client=NORTH, **arguments):
        return self.mcp(lambda c: c.call_tool(name, arguments), user, client)

    def indexed(self, client=NORTH):
        tenant = TenantContext(client)
        query = "SELECT document_id, count(*) AS n FROM chunk GROUP BY document_id"

        async def read(db):
            return await db.knowledge(tenant, lambda pg: pg.execute(query).fetchall())

        return {r["document_id"]: r["n"] for r in self.database(read)}

    def accept(self, content, owner, kind, client=NORTH, indexed=True, **options):
        """Uploads, accepts and waits until the worker has indexed it."""
        document = self.read(content, owner=owner, kind=kind, client=client, **options)
        done = self.review(document, client=client, reason="Checked in a test")
        if indexed:
            wait_for(lambda: done["document_id"] in self.indexed(client))
        return done

    def withdraw(self, document, user="joan.jcds", client=NORTH, expect=None):
        path = f"/documents/{document['document_id']}/withdraw"
        body = {"expected_version": document["record_version"], "reason": "No longer valid"}
        return self.call(user, "POST", path, client, body, expect)

    def assign(self, supplier_id, vessel_id, client=NORTH):
        path = f"/suppliers/{supplier_id}/contact-card"
        card = self.call(STAFF[client], "GET", path, client)
        vessels = sorted({*card["vessel_ids"], vessel_id})
        body = {"expected_version": card["version"], "contact": card["contact"]}
        self.call(STAFF[client], "PUT", path, client, body | {"vessel_ids": vessels})

        def assigned():
            found = self.tool("vessel_supplier_assignment_lookup", vessel_id=vessel_id)
            return supplier_id in json.dumps(found.structured_content)

        wait_for(assigned)

    def pump_rfq(self, suppliers, **changes):
        def limit(name, value, unit):
            return {
                "kind": "TECHNICAL",
                "name": name,
                "operator": "MIN",
                "value": value,
                "unit": unit,
            }

        body = {
            "title": "Marine water pumps for Ocean Star",
            "vessel_id": OCEAN_STAR,
            "currency": "USD",
            "quote_due": day(7),
            "required_by": day(60),
            "budget": "5000.00",
            "delivery_terms": "DAP",
            "lines": [{"item": PUMP, "quantity": "2", "unit": "EA"}],
            "requirements": [
                limit("Maximum pressure", "10", "bar"),
                limit("Flow rate", "110", "m3/h"),
            ],
            "supplier_ids": suppliers,
        } | changes
        return self.call(STAFF[NORTH], "POST", "/rfqs", NORTH, body)["rfq_id"]

    def quote(self, rfq_id, supplier_id, name, price, total, pressure, delivery="21 days"):
        number = f"FICT-Q-{uuid.uuid4().int % 10**8}"
        specs = [("Flow rate", "120 m3/h"), ("Maximum pressure", pressure)]
        content = render(
            quotation(name, number, [(PUMP, "2", "EA", price)], specs, total, delivery=delivery)
        )
        return self.accept(content, supplier_id, "QUOTATION", rfq_id=rfq_id)

    def fill_library(self):
        """The four long documents, accepted and indexed for Northstar."""
        found = {}
        for d in knowledge_samples.build():
            name = d["file"].removesuffix(".pdf")
            found[name] = self.accept(render(d["blocks"]), d["supplier_id"], d["kind"])
        return found

    def set_up_flagship(self):
        """Ocean Star sails in 40 days. Three suppliers quote: good, late, and too weak."""
        path = f"/vessels/{OCEAN_STAR}/departure"
        self.call(STAFF[NORTH], "PUT", path, NORTH, {"next_departure": day(40)})
        name = f"Cheap Pumps {uuid.uuid4().hex[:6]} (fictional)"
        cheap = self.register(legal_name=name)
        self.save_card(cheap, vessels=[VESSEL[NORTH], OCEAN_STAR])
        self.enter_bank(cheap)
        self.verify_bank(cheap)
        for supplier_id in ("SUP-001", "SUP-002"):
            self.assign(supplier_id, OCEAN_STAR)
        rfq_id = self.pump_rfq(["SUP-001", "SUP-002", cheap])
        self.quote(rfq_id, "SUP-001", CREST, "1850.00", "3,700.00", "16 bar")
        self.quote(rfq_id, "SUP-002", ANCHOR, "1790.00", "3,580.00", "12 bar", delivery="8 weeks")
        self.quote(rfq_id, cheap, name, "500.00", "1,000.00", "6 bar")
        return {"rfq_id": rfq_id, "cheap": cheap}
