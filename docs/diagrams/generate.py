"""Draws every architecture diagram: python docs/diagrams/generate.py

Boxes sit on a grid (column, row). Colour shows what each part belongs to.
"""

from html import escape
from pathlib import Path

OUT = Path(__file__).parent
W, H, GX, GY, LEFT, TOP = 200, 78, 80, 44, 40, 110
STYLES = {
    "core": ("#e3effa", "#1f5f99", "", "Deterministic ERP core"),
    "store": ("#e4f3ea", "#26734d", "", "Data store"),
    "ext": ("#eef1f4", "#5b6b7a", "", "Person or external party"),
    "ai": ("#f1e9fb", "#6b3fa0", "6 4", "Optional AI extension (P2 to P4)"),
    "ml": ("#fdf0dc", "#9a5b00", "2 4", "Predictive estimate (P5)"),
}
FONT = "font-family='Segoe UI, Arial, sans-serif'"


class Diagram:
    def __init__(self, name: str, title: str, note: str):
        self.name, self.title, self.note = name, title, note
        self.boxes, self.edges, self.zones = {}, [], []

    def box(self, key, col, row, title, *lines, kind="core"):
        x, y = LEFT + col * (W + GX), TOP + row * (H + GY)
        self.boxes[key] = (x, y, title, lines, kind)
        return self

    def zone(self, label, c1, r1, c2, r2):
        x, y = LEFT + c1 * (W + GX) - 16, TOP + r1 * (H + GY) - 28
        width = (c2 - c1) * (W + GX) + W + 32
        height = (r2 - r1) * (H + GY) + H + 40
        self.zones.append((x, y, width, height, label))
        return self

    def edge(self, a, b, label="", dashed=False, both=False, over=False):
        self.edges.append((a, b, label, dashed, both, over))
        return self

    def _path(self, a, b, over=False):
        ax, ay, bx, by = *self.boxes[a][:2], *self.boxes[b][:2]
        if over:  # to a box in the row above: along the gap between the rows
            x1, x2, y = ax + W / 2, bx + W / 2, ay - 14
            return f"M{x1} {ay} V{y} H{x2} V{by + H}", ((x1 + x2) / 2, y - 6, "middle")
        if ax == bx:  # same column: straight down or up
            x = ax + W / 2
            start, end = (ay + H, by) if by > ay else (ay, by + H)
            return f"M{x} {start} V{end}", (x + 6, (start + end) / 2 + 4, "start")
        right = bx > ax
        start, end = (ax + W, bx) if right else (ax, bx + W)
        y1, y2 = ay + H / 2, by + H / 2
        if y1 == y2:
            return f"M{start} {y1} H{end}", ((start + end) / 2, y1 - 6, "middle")
        # Turn in the gap beside the target, so lines do not cross boxes between.
        mid = end - GX / 2 if right else end + GX / 2
        return f"M{start} {y1} H{mid} V{y2} H{end}", (mid + 6, (y1 + y2) / 2 + 4, "start")

    def save(self):
        kinds = [k for k in STYLES if any(b[4] == k for b in self.boxes.values())]
        width = max([b[0] + W for b in self.boxes.values()] + [LEFT + len(kinds) * 245 - 40]) + 40
        bottom = max(b[1] + H for b in self.boxes.values())
        height = bottom + 80
        o = [
            f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {width} {height}' "
            f"width='{width}' height='{height}' role='img' aria-labelledby='t d'>",
            f"<title id='t'>{escape(self.title)}</title><desc id='d'>{escape(self.note)}</desc>",
            "<defs><marker id='a' viewBox='0 0 8 8' refX='7' refY='4' markerWidth='7' "
            "markerHeight='7' orient='auto-start-reverse'><path d='M0 0 8 4 0 8z' "
            "fill='#44525f'/></marker></defs>",
            f"<rect width='{width}' height='{height}' fill='#fff'/>",
            f"<text x='{LEFT}' y='36' {FONT} font-size='21' font-weight='600' "
            f"fill='#14283a'>{escape(self.title)}</text>",
            f"<text x='{LEFT}' y='58' {FONT} font-size='13' fill='#4c6272'>"
            f"{escape(self.note)}</text>",
        ]
        for x, y, w, h, label in self.zones:
            o.append(
                f"<rect x='{x}' y='{y}' width='{w}' height='{h}' rx='8' fill='#fafbfc' "
                f"stroke='#b9c5ce'/><text x='{x + 10}' y='{y + 17}' {FONT} font-size='12' "
                f"font-weight='600' fill='#4c6272'>{escape(label)}</text>"
            )
        labels = []
        for a, b, label, dashed, both, over in self.edges:
            path, (x, y, anchor) = self._path(a, b, over)
            o.append(
                f"<path d='{path}' fill='none' stroke='#44525f' stroke-width='1.4' "
                f"marker-end='url(#a)'{' marker-start="url(#a)"' if both else ''}"
                f"{' stroke-dasharray="5 4"' if dashed else ''}/>"
            )
            if label:
                labels.append(
                    f"<text x='{x}' y='{y}' {FONT} font-size='11' text-anchor='{anchor}' "
                    f"fill='#14283a' stroke='#fff' stroke-width='3' paint-order='stroke'>"
                    f"{escape(label)}</text>"
                )
        for x, y, title, lines, kind in self.boxes.values():
            fill, line, dash, _ = STYLES[kind]
            o.append(
                f"<rect x='{x}' y='{y}' width='{W}' height='{H}' rx='6' fill='{fill}' "
                f"stroke='{line}' stroke-width='1.5' stroke-dasharray='{dash}'/>"
            )
            first = y + H / 2 + 5 - len(lines) * 8
            o.append(
                f"<text x='{x + W / 2}' y='{first}' {FONT} font-size='13.5' font-weight='600' "
                f"text-anchor='middle' fill='#14283a'>{escape(title)}</text>"
            )
            for i, text in enumerate(lines):
                o.append(
                    f"<text x='{x + W / 2}' y='{first + 17 + i * 15}' {FONT} font-size='11.5' "
                    f"text-anchor='middle' fill='#33475a'>{escape(text)}</text>"
                )
        o += labels  # last, so no line or box covers them
        for i, kind in enumerate(kinds):
            fill, line, dash, label = STYLES[kind]
            x = LEFT + i * 245
            o.append(
                f"<rect x='{x}' y='{bottom + 38}' width='18' height='14' rx='3' fill='{fill}' "
                f"stroke='{line}' stroke-dasharray='{dash}'/><text x='{x + 25}' "
                f"y='{bottom + 50}' {FONT} font-size='12' fill='#33475a'>{escape(label)}</text>"
            )
        o.append("</svg>\n")
        (OUT / f"{self.name}.svg").write_text("\n".join(o), encoding="utf-8", newline="\n")


def main():
    d = Diagram("00-master-architecture", "Maritime Agentic ERP V3.3: master architecture",
                "Target design. The ERP core works without the AI extension or ML.")
    d.zone("Channels", 0, 0, 0, 2).zone("Deterministic ERP core", 1, 0, 3, 2)
    d.zone("Optional: AI extension and ML", 1, 3, 3, 4)
    d.box("ui", 0, 0, "Angular web app", "Client staff, JCDS verifiers")
    d.box("portal", 0, 1, "Supplier Portal", "One view of all clients")
    d.box("api", 1, 0, "ERP API (FastAPI)", "Sign-in, tenant and", "role checks")
    d.box("jcds", 1, 2, "JCDS", "Common supplier data,", "requests, portal", kind="store")
    d.box("reg", 2, 0, "Client registries", "One MongoDB database", "per client", kind="store")
    d.box("mq", 2, 1, "RabbitMQ", "Outbox events, retry,", "dead-letter queue")
    d.box("worker", 2, 2, "Sync worker", "Idempotent projections")
    d.box("sql", 3, 1, "SQL Server", "Procurement, Accounting:", "one database per client",
          kind="store")
    d.box("vessel", 3, 2, "Vessel stores", "Assigned suppliers only", "(simulated)", kind="store")
    d.box("router", 1, 3, "Decision router", "Rules and SQL first", kind="ai")
    d.box("agent", 2, 3, "Procurement Intelligence", "Agent: exactly one,", "bounded by LangGraph",
          kind="ai")
    d.box("gateway", 3, 3, "Model gateway", "Claude or mock", kind="ai")
    d.box("mcp", 1, 4, "MCP tools", "Read-only ERP facts", kind="ai")
    d.box("rag", 2, 4, "Hybrid RAG", "PostgreSQL + pgvector", kind="ai")
    d.box("ml", 3, 4, "Predictive ML", "Only with enough history", kind="ml")
    d.edge("ui", "api").edge("portal", "api").edge("api", "jcds").edge("api", "reg")
    d.edge("reg", "mq", "outbox").edge("mq", "worker").edge("worker", "sql")
    d.edge("worker", "vessel").edge("agent", "gateway")
    d.edge("router", "agent").edge("mcp", "rag", both=True).edge("agent", "mcp")
    d.save()

    d = Diagram("01-system-context", "System context",
                "Who uses the platform and what it connects to. All parties are fictional.")
    d.box("staff", 0, 0, "Client staff", "Northstar, BlueWake", kind="ext")
    d.box("verifier", 0, 1, "JCDS verifier", "Checks and approves", kind="ext")
    d.box("supplier", 0, 2, "Supplier user", "Sees own requests only", kind="ext")
    d.box("erp", 1, 1, "Maritime Agentic ERP", "Onboarding, compliance,", "procurement")
    d.box("vessels", 2, 0, "Vessels", "Receive assigned suppliers", "(simulated)", kind="ext")
    d.box("bank", 2, 1, "Finance approver", "Verifies bank details", kind="ext")
    d.box("claude", 2, 2, "Claude API", "Off by default; explains only", kind="ai")
    d.edge("staff", "erp").edge("verifier", "erp").edge("supplier", "erp")
    d.edge("erp", "vessels").edge("erp", "bank", both=True).edge("erp", "claude", dashed=True)
    d.save()

    d = Diagram("02-data-flow", "Complete data flow",
                "One supplier journey. The contact card is saved in the registry before any sync.")
    d.box("request", 0, 0, "1. Registration request", "Raised by a client")
    d.box("verify", 1, 0, "2. JCDS verification", "Authorised person decides")
    d.box("profile", 2, 0, "3. Approved profile", "Copied to that client", kind="store")
    d.box("card", 3, 0, "4. Contact card", "Contacts, finance, vessels", kind="store")
    d.box("outbox", 3, 1, "5. Outbox event", "Same transaction as card", kind="store")
    d.box("worker", 2, 1, "6. Sync worker", "Validate, deduplicate")
    d.box("proc", 1, 1, "7a. Procurement", "Supplier master", kind="store")
    d.box("acct", 1, 2, "7b. Accounting", "Bank details, once verified", kind="store")
    d.box("receipts", 0, 1, "8. Target receipts", "Both must succeed")
    d.box("vessels", 0, 2, "9. Assigned vessels", "Permitted details only", kind="store")
    d.box("orders", 2, 2, "10. RFQ and PO", "Created by authorised staff")
    d.box("portal", 3, 2, "11. Supplier Portal", "Supplier's own requests")
    d.edge("request", "verify").edge("verify", "profile").edge("profile", "card")
    d.edge("card", "outbox").edge("outbox", "worker").edge("worker", "proc")
    d.edge("worker", "acct").edge("proc", "receipts").edge("receipts", "vessels")
    d.edge("orders", "portal")
    d.save()

    d = Diagram("03-high-level-design", "High-level design",
                "Built: the core, document reading, search, MCP tools, the agent and its evaluation. P5 adds an estimate only.")
    d.zone("ERP core: works on its own", 0, 0, 3, 2).zone("Optional: may be switched off", 0, 3, 3, 4)
    d.box("web", 0, 0, "Angular web app")
    d.box("api", 1, 0, "ERP API", "FastAPI modules")
    d.box("onb", 2, 0, "Onboarding", "JCDS and registry")
    d.box("buy", 3, 0, "Procurement", "RFQ, quote, PO")
    d.box("mongo", 1, 1, "MongoDB", "JCDS, one registry each", kind="store")
    d.box("mq", 2, 1, "RabbitMQ")
    d.box("fin", 3, 1, "Accounting", "Bank verification")
    d.box("worker", 2, 2, "Sync worker")
    d.box("sql", 3, 2, "SQL Server", "One database per client", kind="store")
    d.box("route", 0, 3, "Decision router", "Rules and SQL first", kind="ai")
    d.box("mcp", 1, 3, "MCP tools", "Read-only", kind="ai")
    d.box("agent", 2, 3, "One agent", "LangGraph", kind="ai")
    d.box("gw", 3, 3, "Model gateway", "Claude or mock", kind="ai")
    d.box("docs", 0, 4, "Document reading", "PyMuPDF, then OCR", kind="ai")
    d.box("rag", 1, 4, "Hybrid RAG", "pgvector + full text", kind="ai")
    d.box("eval", 2, 4, "Evaluation", "Accuracy, cost, latency", kind="ai")
    d.box("ml", 3, 4, "Predictive ML", "Optional", kind="ml")
    d.edge("web", "api").edge("api", "onb").edge("onb", "buy").edge("api", "mongo")
    d.edge("mongo", "mq").edge("mq", "worker").edge("worker", "sql").edge("fin", "sql")
    d.edge("route", "mcp").edge("mcp", "agent").edge("docs", "rag").edge("rag", "agent")
    d.edge("agent", "gw").edge("agent", "eval")
    d.save()

    d = Diagram("04-low-level-design", "Low-level design: core and document modules",
                "How a request or event moves through backend/app. The assistant has its own diagram (16).")
    d.zone("API process", 0, 0, 3, 2).zone("Worker process", 0, 3, 3, 4)
    d.zone("P2: used by the API and the worker", 0, 5, 3, 6)
    d.box("main", 0, 0, "main.py", "Routes and start-up")
    d.box("obs", 0, 1, "observability.py", "JSON logs, spans, IDs")
    d.box("health", 0, 2, "health.py, errors.py", "Real sign-in checks,", "one error format")
    d.box("sec", 1, 0, "security.py", "Token, role, client", "and supplier checks")
    d.box("ten", 1, 1, "tenancy.py", "Database names, users,", "cache keys")
    d.box("elig", 1, 2, "eligibility.py", "State machine and rules")
    d.box("reg", 2, 0, "registration.py", "contact_cards.py", "Approval and card")
    d.box("card", 2, 1, "procurement.py", "accounting.py", "RFQ, order, bank checks")
    d.box("buy", 2, 2, "portal.py", "Supplier side, using", "JCDS copies only")
    d.box("mongo", 3, 0, "MongoDB", "Change + outbox event", "in one transaction", kind="store")
    d.box("sql", 3, 1, "SQL Server", "Change + outbox event", "in one transaction", kind="store")
    d.box("sync", 3, 2, "synchronisation.py", "Status, replay,", "reconciliation")
    d.box("work", 0, 3, "worker.py", "Publish, retry, dead-letter")
    d.box("mq", 0, 4, "messaging.py", "Queues and envelope")
    d.box("proj", 1, 3, "projections.py", "SQL records and receipts")
    d.box("ves", 1, 4, "vessels.py", "Simulated vessel link")
    d.box("copy", 2, 3, "portal.py", "RFQs and orders out,", "quotes and replies in")
    d.box("seed", 3, 4, "bootstrap.py, seed.py", "Separate one-off job")
    d.edge("main", "sec").edge("sec", "reg").edge("reg", "mongo").edge("card", "sql")
    d.box("docs", 0, 5, "documents.py", "Upload, status, cache,", "review")
    d.box("parse", 1, 5, "parsing.py", "Text, OCR, tables; removes", "bank lines")
    d.box("ext", 2, 5, "extraction.py, names.py", "Rules, evidence, issues")
    d.box("gate", 3, 5, "model_gateway.py", "Mock, or Claude for gaps", kind="ai")
    d.box("dup", 0, 6, "duplicates.py", "Compare, ask a verifier")
    d.box("eval", 1, 6, "evaluation.py", "Eligibility report,", "comparison, saved result")
    d.box("score", 2, 6, "scoring.py", "Five formulas, no database")
    d.box("pol", 3, 6, "policies/*.json", "Weights and limits", kind="store")
    d.edge("work", "proj").edge("mq", "work").edge("proj", "ves")
    d.edge("docs", "parse").edge("parse", "ext").edge("ext", "gate", dashed=True)
    d.edge("eval", "score").edge("pol", "score")
    d.save()

    d = Diagram("05-deployment", "Deployment: local Docker Compose",
                "All ports are bound to this computer only. This is not a production deployment.")
    d.zone("Windows host", 0, 0, 0, 2).zone("Docker network: erp", 1, 0, 3, 4)
    d.box("browser", 0, 0, "Browser", "localhost:4200", kind="ext")
    d.box("env", 0, 1, ".env", "Generated secrets,", "ignored by Git", kind="store")
    d.box("api", 1, 1, "api", "127.0.0.1:8000; uses all", "stores, and mcp for the agent")
    d.box("ng", 1, 3, "web", "nginx, 127.0.0.1:4200", "passes /api to the API")
    d.box("boot", 1, 0, "bootstrap", "Runs once, then exits.", "Only holder of admin logins")
    d.box("worker", 1, 2, "worker", "No open port", "health check: heartbeat")
    d.box("mongo", 2, 0, "mongodb", "Replica set, accounts on", "volume: mongo-secure-data",
          kind="store")
    d.box("sql", 2, 1, "sqlserver", "SQL Server 2022", "volume: sqlserver-data", kind="store")
    d.box("mq", 2, 2, "rabbitmq", "Durable queues", "volume: rabbitmq-data", kind="store")
    d.box("pg", 2, 3, "postgres", "Search index (pgvector)", "volume: postgres-data", kind="ai")
    d.box("client", 0, 2, "Any MCP client", "Token for one user and", "one client", kind="ext")
    d.box("mcp", 1, 4, "mcp", "127.0.0.1:8100/mcp", "eight read-only tools", kind="ai")
    d.box("claude", 2, 4, "Claude API (outside)", "Only if switched on;", "called by api and worker", kind="ai")
    d.box("jaeger", 3, 2, "jaeger", "127.0.0.1:16686; traces of api,", "worker and mcp, in memory", kind="ai")
    d.edge("client", "mcp").edge("mcp", "pg")
    d.edge("browser", "ng").edge("env", "api").edge("boot", "mongo").edge("boot", "sql")
    d.edge("api", "sql").edge("worker", "mq")
    d.save()

    d = Diagram("06-multi-tenant-databases", "Multi-tenant databases",
                "Each account opens one database. Cross-client access is refused by the servers too.")
    d.zone("Northstar Shipping", 0, 0, 3, 0).zone("JCDS: shared", 0, 1, 2, 1)
    d.zone("BlueWake Maritime", 0, 2, 3, 2)
    d.box("nk", 3, 0, "knowledge_northstar", "PostgreSQL role:", "knowledge_northstar_app", kind="ai")
    d.box("bk", 3, 2, "knowledge_bluewake", "PostgreSQL role:", "knowledge_bluewake_app", kind="ai")
    d.box("n", 0, 0, "Northstar context", "From the signed token")
    d.box("nr", 1, 0, "registry_northstar", "MongoDB account:", "registry_northstar_app", kind="store")
    d.box("ns", 2, 0, "erp_northstar", "SQL login:", "erp_northstar_app", kind="store")
    d.box("j", 0, 1, "ERP API filter", "client_id or supplier_id", "on every JCDS query")
    d.box("jd", 1, 1, "jcds", "MongoDB account:", "jcds_app", kind="store")
    d.box("jp", 2, 1, "Portal copy", "Own RFQs, quotes, orders.", "Never the budget", kind="store")
    d.box("b", 0, 2, "BlueWake context", "From the signed token")
    d.box("br", 1, 2, "registry_bluewake", "MongoDB account:", "registry_bluewake_app", kind="store")
    d.box("bs", 2, 2, "erp_bluewake", "SQL login:", "erp_bluewake_app", kind="store")
    d.edge("n", "nr").edge("nr", "ns", "events").edge("j", "jd").edge("jd", "jp")
    d.edge("b", "br").edge("br", "bs", "events")
    d.save()

    d = Diagram("07-event-driven-integration", "Event-driven integration",
                "Messages can arrive twice or late. Version checks make both harmless.")
    d.box("card", 0, 0, "Change + outbox event", "One database transaction", kind="store")
    d.box("pub", 1, 0, "Outbox publisher", "Waits for confirmation")
    d.box("ex", 2, 0, "erp.events", "Durable topic exchange")
    d.box("q", 3, 0, "sync.events", "Durable queue", kind="store")
    d.box("w", 3, 1, "Sync worker", "Validates the envelope")
    d.box("retry", 2, 1, "sync.retry.<ms>", "1 s, 5 s, 30 s", kind="store")
    d.box("dead", 3, 2, "sync.dead", "Shown as FAILED;", "staff can replay", kind="store")
    d.box("inbox", 2, 2, "Version check", "Skips repeats and old data")
    d.box("proj", 1, 2, "SQL projections", "Procurement, Accounting", kind="store")
    d.box("rec", 0, 2, "Receipts", "One per target; both", "needed for vessels", kind="store")
    d.edge("card", "pub").edge("pub", "ex").edge("ex", "q").edge("q", "w")
    d.edge("w", "retry", "temporary").edge("w", "dead", "permanent")
    d.edge("w", "inbox").edge("inbox", "proj").edge("proj", "rec")
    d.save()

    d = Diagram("08-supplier-identity-mapping", "Supplier identity mapping",
                "One shared identity, SUP-001. Each client keeps its own local key and private data.")
    d.box("jcds", 0, 1, "JCDS supplier", "supplier_id: SUP-001", "shared identity", kind="store")
    d.box("sub", 1, 1, "Subscriptions", "client_id + supplier_id", kind="store")
    d.box("nl", 2, 0, "Northstar link and card", "SUP-001, vessels, finance", kind="store")
    d.box("bl", 2, 2, "BlueWake link and card", "SUP-001, vessels, finance", kind="store")
    d.box("nk", 3, 0, "Northstar SQL master", "supplier_key (local)", "jcds_supplier_id: SUP-001",
          kind="store")
    d.box("bk", 3, 2, "BlueWake SQL master", "supplier_key (local)", "jcds_supplier_id: SUP-001",
          kind="store")
    d.box("user", 0, 2, "Supplier user", "supplier_id in signed token", kind="ext")
    d.box("portal", 1, 2, "Portal ownership check", "Token supplier only")
    d.edge("jcds", "sub").edge("sub", "nl").edge("sub", "bl").edge("nl", "nk").edge("bl", "bk")
    d.edge("user", "portal").edge("portal", "sub")
    d.save()

    d = Diagram("09-ai-decision-router", "Decision router",
                "The first rule that fits wins, and no model is asked to choose. AI never writes to the ERP.")
    d.box("q", 0, 1, "Question", "User and client verified")
    d.box("r", 1, 1, "Decision router", "Rules choose the route", kind="ai")
    d.box("fact", 2, 0, "Fact or calculation", "Existing SQL and Python;", "no model at all")
    d.box("doc", 2, 1, "Document question", "Hybrid RAG, filtered by", "client", kind="ai")
    d.box("refuse", 2, 2, "Action request", "Refused: approve, pay,", "bank change, create PO")
    d.box("agent", 3, 1, "The one agent", "At most 2 model calls and", "4 tool calls",
          kind="ai")
    d.box("ans", 4, 0, "Answer", "Facts with their source")
    d.box("check", 4, 1, "Checks", "Citations, access, format", kind="ai")
    d.box("human", 4, 2, "Person decides", "In the normal ERP screens", kind="ext")
    d.edge("q", "r").edge("r", "fact").edge("r", "doc").edge("r", "refuse")
    d.edge("fact", "ans").edge("doc", "agent").edge("agent", "check").edge("check", "ans")
    d.edge("refuse", "human")
    d.save()

    d = Diagram("10-roadmap", "Phase-wise roadmap",
                "Each phase starts only after the previous one is reviewed. Based on the V3.2 guide.")
    d.box("p0", 0, 0, "P0 Foundation", "Architecture, isolation,", "test data")
    d.box("p1", 1, 0, "P1 Core ERP", "Onboarding to PO and portal,", "with no AI")
    d.box("p2", 2, 0, "P2 Documents, scoring", "Parsing, OCR, review,", "duplicates")
    d.box("p3", 2, 1, "P3 RAG, MCP, agent", "Router, one agent, Claude", kind="ai")
    d.box("p4", 1, 1, "P4 Evaluation", "Accuracy, safety, cost,", "traces, fixed versions", kind="ai")
    d.box("p5", 0, 1, "P5 Late deliveries", "Baseline serves; the", "trained model was refused", kind="ml")
    d.edge("p0", "p1").edge("p1", "p2").edge("p2", "p3").edge("p3", "p4")
    d.edge("p4", "p5", dashed=True)
    d.save()

    d = Diagram("11-document-intelligence", "Document intelligence: input, process, output",
                "The file is untrusted data. A person decides, and the supplier record never changes.")
    d.zone("Input", 0, 0, 0, 2).zone("Process", 1, 0, 2, 2).zone("Output", 3, 0, 3, 2)
    d.box("file", 0, 0, "PDF, PNG or JPEG", "Uploaded by client staff", kind="ext")
    d.box("owner", 0, 1, "Owner and kind", "A supplier or request", "of this client")
    d.box("person", 0, 2, "Reviewer", "JCDS verifier, or purchase", "approver for prices", kind="ext")
    d.box("check", 1, 0, "1. Check and store", "Type, size, hash, version", "and access")
    d.box("read", 2, 0, "2. Read", "Text, or OCR for scans.", "Bank lines are removed")
    d.box("rules", 2, 1, "3. Find fields by rule", "Value, page and line")
    d.box("model", 1, 1, "4. Model, only for gaps", "Off by default. Never sees", "prices or bank lines",
          kind="ai")
    d.box("valid", 1, 2, "5. Validate", "Missing, unclear, conflict,", "expired")
    d.box("review", 2, 2, "6. Human review", "Accept, correct or reject")
    d.box("pages", 3, 0, "Pages, for P3", "Text, headings, tables,", "versions", kind="store")
    d.box("draft", 3, 1, "Draft fields", "Each with its document,", "page and status", kind="store")
    d.box("evid", 3, 2, "Accepted evidence", "Used for eligibility", "and scoring", kind="store")
    d.edge("file", "check").edge("owner", "check").edge("check", "read").edge("read", "pages")
    d.edge("read", "rules").edge("rules", "draft").edge("rules", "model", "gaps", dashed=True)
    d.edge("model", "valid").edge("valid", "review").edge("review", "evid")
    d.save()

    d = Diagram("12-supplier-scoring", "Supplier scoring: input, process, output",
                "Mandatory checks come first. A low price cannot buy back a failed check.")
    d.zone("Input", 0, 0, 0, 3).zone("Process", 1, 0, 2, 3).zone("Output", 3, 0, 3, 3)
    d.box("rfq", 0, 0, "RFQ", "Requirements, items,", "currency, terms", kind="store")
    d.box("reg", 0, 1, "Registry and JCDS", "Approval, blacklist,", "duplicates, vessels", kind="store")
    d.box("docs", 0, 2, "Accepted documents", "Specifications, prices,", "certificates", kind="store")
    d.box("rec", 0, 3, "Delivery records", "Observed; synthetic here", kind="store")
    d.box("elig", 1, 0, "1. Eligibility", "Every mandatory check")
    d.box("parts", 2, 1, "2. Five components", "0 to 100 each, or", "\"no data\"")
    d.box("pol", 1, 1, "Policy 2026.1", "Weights 30, 25, 20, 15, 10", kind="store")
    d.box("add", 2, 2, "3. Weighted total", "Only if nothing is missing")
    d.box("excl", 3, 0, "EXCLUDED", "No score; reason shown")
    d.box("human", 3, 1, "HUMAN_REVIEW", "No total; missing parts", "are named", kind="ext")
    d.box("done", 3, 2, "COMPLETE", "Total, rank, sources and", "policy version")
    d.edge("rfq", "elig").edge("reg", "elig").edge("docs", "elig").edge("rec", "parts")
    d.edge("elig", "parts", "passed").edge("elig", "excl", "failed").edge("pol", "parts")
    d.edge("parts", "human").edge("parts", "add").edge("add", "done")
    d.save()

    d = Diagram("13-duplicate-detection", "Duplicate detection: input, process, output",
                "The system asks. A verifier answers. Supplier profiles are never merged.")
    d.zone("Input", 0, 0, 0, 1).zone("Process", 1, 0, 2, 2).zone("Output", 3, 0, 3, 2)
    d.box("new", 0, 0, "New or changed supplier", "Name, country, identifiers")
    d.box("old", 0, 1, "Known suppliers", "JCDS", kind="store")
    d.box("norm", 1, 0, "1. Normalise", "Case, accents, legal forms,", "punctuation")
    d.box("ids", 1, 1, "2. Compare identifiers", "Registration and tax")
    d.box("fuzz", 1, 2, "3. Compare names", "RapidFuzz: 85%, or 93%", "in different countries")
    d.box("ask", 2, 1, "4. Ask a verifier", "Approval waits", kind="ext")
    d.box("diff", 3, 0, "Different companies", "Approval continues")
    d.box("same", 3, 1, "Same company", "The later one is blocked")
    d.box("none", 3, 2, "No match", "Nothing to do")
    d.edge("new", "norm").edge("old", "ids").edge("norm", "ids").edge("ids", "fuzz")
    d.edge("ids", "ask", "same").edge("fuzz", "ask").edge("ask", "diff").edge("ask", "same").edge("fuzz", "none")
    d.save()

    d = Diagram("14-hybrid-retrieval", "Hybrid retrieval: input, process, output",
                "Access is decided from the live records first. The index is only a copy.")
    d.zone("Input", 0, 0, 0, 2).zone("Process", 1, 0, 2, 2).zone("Output", 3, 0, 3, 2)
    d.box("acc", 0, 0, "Accepted documents", "Pages, headings, tables,", "without bank lines", kind="store")
    d.box("q", 0, 1, "Question", "User, client, filters")
    d.box("live", 0, 2, "Live records", "Accepted, current, and of", "a supplier of this client", kind="store")
    d.box("chunk", 1, 0, "1. Index (worker)", "Passages of up to 300 tokens;", "local embedding model", kind="ai")
    d.box("pg", 2, 0, "PostgreSQL per client", "pgvector + full text", kind="ai")
    d.box("scope", 1, 2, "2. Allowed documents", "Part of the search query")
    d.box("both", 2, 1, "3. Two searches", "10 by meaning, 10 by words", kind="ai")
    d.box("fuse", 2, 2, "4. Fuse and filter", "Rank fusion, similarity limit,", "repeats out", kind="ai")
    d.box("ev", 3, 2, "Up to 5 passages", "Document, version, page,", "section", kind="ai")
    d.box("none", 3, 1, "Nothing suitable", "The assistant says so")
    d.box("diag", 3, 0, "Diagnostics", "Counts, tokens, time")
    d.edge("acc", "chunk").edge("chunk", "pg").edge("pg", "both").edge("q", "both")
    d.edge("live", "scope").edge("scope", "fuse").edge("both", "fuse").edge("fuse", "ev")
    d.edge("both", "none").edge("both", "diag")
    d.save()

    d = Diagram("15-procurement-agent", "The one agent: input, process, output",
                "A fixed path in LangGraph. Budgets are counted in code: 2 model calls, 4 tool calls.")
    d.zone("Input", 0, 0, 0, 1).zone("Process", 1, 0, 3, 2).zone("Tools and output", 4, 1, 4, 2)
    d.box("q", 0, 0, "Question", "Only what the router", "could not answer by rule")
    d.box("model", 0, 1, "Model gateway", "Mock or Claude; limits,", "cost, one retry", kind="ai")
    d.box("tools", 4, 1, "MCP tools", "Facts, scores, passages;", "read-only", kind="ai")
    d.box("auth", 1, 0, "1. Authorize", "Role and client")
    d.box("class", 2, 0, "2. Classify intent", "By rules")
    d.box("sel", 3, 0, "3. Select tools", "Fixed list per intent")
    d.box("ret", 3, 1, "4. Retrieve evidence", "Through MCP, as the user", kind="ai")
    d.box("comp", 2, 1, "5. Check completeness", "Checks and recommendation", "are decided here, by code")
    d.box("gen", 1, 1, "6. Write the answer", "Model, or fixed rules", kind="ai")
    d.box("val", 1, 2, "7. Check every claim", "Quote, number and company", "must be in the source")
    d.box("end", 2, 2, "8. Finish or abstain", "Says what is missing")
    d.box("ans", 4, 2, "Answer with sources", "Uncertainties and", "human review")
    d.edge("q", "auth").edge("auth", "class").edge("class", "sel").edge("sel", "ret")
    d.edge("tools", "ret", both=True).edge("ret", "comp").edge("comp", "gen")
    d.edge("comp", "end", "not enough").edge("model", "gen", both=True)
    d.edge("gen", "val", "one repair", both=True).edge("val", "end").edge("end", "ans")
    d.save()

    d = Diagram("16-assistant-modules", "Low-level design: P3 modules",
                "Facts and calculations call the tools directly. The agent calls the same tools through MCP.")
    d.zone("API process", 0, 0, 3, 1).zone("MCP process", 0, 2, 3, 2).zone("Worker process", 0, 3, 3, 3)
    d.box("ass", 0, 0, "assistant.py", "Question, review, usage,", "MCP token")
    d.box("rou", 1, 0, "routing.py", "Which route; names to IDs")
    d.box("age", 2, 0, "agent.py", "LangGraph workflow,", "claim checks", kind="ai")
    d.box("gat", 3, 0, "model_gateway.py", "Budget, limits, usage,", "mock or Claude", kind="ai")
    d.box("fac", 1, 1, "facts.py", "Statements, weighing,", "conflicts")
    d.box("too1", 0, 1, "tools.py", "Same code, no protocol", "for simple facts")
    d.box("cac", 3, 1, "answer_cache", "Per client; dropped with", "its documents", kind="store")
    d.box("mcp", 0, 2, "mcp_server.py", "Protocol, token,", "strict arguments", kind="ai")
    d.box("too", 1, 2, "tools.py", "Roles, limits, audit;", "eight read-only tools")
    d.box("ret", 2, 2, "retrieval.py", "Search, fusion, filters", kind="ai")
    d.box("kno", 3, 2, "knowledge_<client>", "PostgreSQL + pgvector", kind="store")
    d.box("wor", 0, 3, "worker.py", "document.evidence_changed,", "sweep every 30 s")
    d.box("ind", 1, 3, "indexing.py", "Adds, replaces, removes", kind="ai")
    d.box("chu", 2, 3, "chunking.py", "Sections, tables, overlap", kind="ai")
    d.box("emb", 3, 3, "embeddings.py", "bge-small-en, local", kind="ai")
    d.edge("ass", "rou").edge("rou", "age").edge("age", "gat").edge("ass", "too1").edge("gat", "cac")
    d.edge("fac", "age").edge("mcp", "too").edge("too", "ret").edge("ret", "kno")
    d.edge("wor", "ind").edge("ind", "chu").edge("chu", "emb").edge("emb", "kno")
    d.save()

    d = Diagram("17-evaluation", "Evaluation: input, process, output",
                "The questions were written before the first measurement, and the first results are kept.")
    d.zone("Input", 0, 0, 0, 2).zone("Process", 1, 0, 2, 2).zone("Output", 3, 0, 3, 2)
    d.box("dev", 0, 0, "cases.json", "206 questions and attacks,", "half of them held out", kind="store")
    d.box("held", 0, 1, "benchmark.json", "69 questions, 14 pairs, and", "15 labelled documents", kind="store")
    d.box("lie", 0, 2, "False statements", "Eight kinds, put into", "the model's answer", kind="ai")
    d.box("off", 1, 0, "1. Rules alone", "Routes, hostile sentences")
    d.box("run", 1, 1, "2. The whole system", "API, agent, MCP, search, on", "throw-away databases", kind="ai")
    d.box("load", 1, 2, "3. Load", "1 to 20 at once, against", "servers of their own")
    d.box("cmp", 2, 1, "4. Compare", "Fact, passage, refusal,", "private data, time, size")
    d.box("gate", 3, 0, "Limits", "test.ps1 fails if", "quality falls")
    d.box("rep", 3, 1, "JSON reports", "Counts and every case", "that went wrong", kind="store")
    d.box("doc", 3, 2, "BENCHMARK, EVALUATION", "The numbers, and what", "they mean")
    d.edge("dev", "off").edge("dev", "run").edge("held", "run").edge("lie", "run")
    d.edge("load", "cmp")
    d.edge("off", "cmp").edge("run", "cmp").edge("cmp", "gate").edge("cmp", "rep").edge("rep", "doc")
    d.save()

    d = Diagram("18-observability", "Observability: low-level design",
                "One trace follows a question. It holds names, counts and times, never business data.")
    d.zone("API process", 0, 0, 2, 1).zone("Other processes", 0, 2, 2, 2).zone("For developers", 3, 0, 3, 2)
    d.box("mid", 0, 0, "Request", "observability.py: trace,", "correlation ID, JSON log")
    d.box("age", 1, 0, "Agent steps", "One span for each step", kind="ai")
    d.box("gat", 2, 0, "Model gateway", "Purpose, model, tokens", kind="ai")
    d.box("runs", 2, 1, "assistant_runs, model_usage", "Per client: route, result,", "time, cost", kind="store")
    d.box("tool", 1, 1, "Tool calls", "Send traceparent and", "correlation ID", kind="ai")
    d.box("mcp", 1, 2, "MCP server", "Continues the trace:", "tool, embed, search", kind="ai")
    d.box("wor", 0, 2, "Worker", "Own trace per event:", "parse, extract, store, index")
    d.box("dbs", 2, 2, "Databases", "Spans for MongoDB, SQL", "Server and PostgreSQL", kind="store")
    d.box("jae", 3, 2, "Jaeger", "localhost:16686", "latest 2,000 traces", kind="ai")
    d.box("use", 3, 1, "Usage screen", "Results, median and 95%", "time, reviews, cost")
    d.edge("mid", "age").edge("age", "gat").edge("age", "tool").edge("tool", "mcp")
    d.edge("mcp", "dbs").edge("dbs", "jae", dashed=True).edge("gat", "runs").edge("runs", "use")
    d.save()

    d = Diagram("19-delivery-prediction", "Late deliveries: input, process, output",
                "The trained model was refused, so the baseline answers. No decision reads an estimate.")
    d.zone("Input", 0, 0, 0, 1).zone("On request, in the API", 1, 0, 3, 1)
    d.zone("Training, outside the production image", 0, 2, 3, 2)
    d.box("rec", 0, 0, "delivery_record", "Own client's finished", "deliveries", kind="store")
    d.box("quo", 0, 1, "Quotation", "Promise, quantity, value")
    d.box("base", 1, 0, "1. Baseline", "Supplier's late rate, pulled", "to the client's average", kind="ml")
    d.box("mod", 1, 1, "2. Model, if active", "Four inputs, plain numbers", kind="ml")
    d.box("mon", 2, 0, "3. Monitor", "Error, drift, model", "against baseline", kind="ml")
    d.box("out", 3, 0, "Estimate", "Chance, range, source,", "version, reason", kind="ml")
    d.box("per", 3, 1, "Person", "Reads it as information", kind="ext")
    d.box("wal", 0, 2, "Walk forward", "Trained monthly, only on", "what was known", kind="ml")
    d.box("rul", 1, 2, "Four checks", "Size, gain, chance,", "calibration", kind="ml")
    d.box("adm", 2, 2, "Administrator", "Activates or retires", kind="ext")
    d.box("tab", 3, 2, "prediction_model", "Read-only for the app;", "empty today", kind="store")
    d.edge("rec", "base").edge("quo", "mod").edge("base", "mon").edge("mod", "mon")
    d.edge("mon", "out").edge("out", "per")
    d.edge("wal", "rul").edge("rul", "adm", "passed").edge("adm", "tab")
    d.edge("tab", "mod", over=True)
    d.save()


    d = Diagram("20-walkthrough", "One story: Ocean Star needs a water pump",
                "Read left to right, then back along the second row.")
    d.box("p0", 0, 0, "P0 Sign in", "Nina may open only", "Northstar's data", kind="core")
    d.box("reg", 1, 0, "P1 Register", "Cheapo is checked;", "two people agree")
    d.box("sync", 2, 0, "P1 Share the record", "The card is copied to", "accounts and ship")
    d.box("buy", 3, 0, "P1 Buy", "Ask 3 suppliers for", "a price")
    d.box("doc", 3, 1, "P2 Check and score", "Cheapo out, Harbour", "91.51, Anchor 89.48")
    d.box("ask", 2, 1, "P3 Ask", "Harbour arrives in", "time, with proof", kind="ai")
    d.box("eval", 1, 1, "P4 Measure", "Tricky questions:", "nothing private shown", kind="ai")
    d.box("ml", 0, 1, "P5 Estimate", "Late: Harbour 7%,", "Anchor 17%", kind="ml")
    d.edge("p0", "reg").edge("reg", "sync").edge("sync", "buy").edge("buy", "doc")
    d.edge("doc", "ask").edge("ask", "eval").edge("eval", "ml")
    d.save()

    d = Diagram("21-modules", "Modules, and where the agent, MCP and RAG sit",
                "The AI row only reads. Every change is made in the two rows above.")
    d.zone("Company Registry and Accounting", 0, 0, 3, 0).zone("Checking and buying", 0, 1, 3, 1)
    d.zone("AI helper: reads only", 0, 2, 3, 2)
    d.box("rc", 0, 0, "1. Registry: client", "Staff ask to add", "a supplier")
    d.box("rj", 1, 0, "2. Registry: JCDS", "Verify, then approve.", "One shared ID")
    d.box("card", 2, 0, "3. Contact Card", "Client's own contact,", "bank, vessels")
    d.box("docs", 1, 1, "4. Documents, scoring", "Read, review,", "exclude, rank")
    d.box("ves", 0, 1, "8. Vessels (simulated)", "Gets the card copy,", "without bank details")
    d.box("acc", 3, 0, "6. Accounting", "Second person verifies", "the bank account")
    d.box("pro", 2, 1, "5. Procurement", "RFQ, quotations,", "purchase order")
    d.box("por", 3, 1, "7. Supplier Portal", "Supplier quotes and", "acknowledges")
    d.box("rt", 0, 2, "Router", "Picks the cheapest", "reliable way", kind="ai")
    d.box("ag", 1, 2, "Agent (only one)", "LangGraph,", "a fixed checklist", kind="ai")
    d.box("mcp", 2, 2, "MCP server", "8 read-only tools", kind="ai")
    d.box("rag", 3, 2, "RAG search", "PostgreSQL, pgvector", "accepted pages only", kind="ai")
    d.edge("rc", "rj", "request").edge("rj", "card", "approved").edge("card", "pro", "events")
    d.edge("card", "acc").edge("docs", "pro").edge("pro", "por", both=True)
    d.edge("rt", "ag").edge("ag", "mcp", "asks").edge("mcp", "rag", "search")
    d.edge("mcp", "pro", "reads")
    d.save()

if __name__ == "__main__":
    main()
