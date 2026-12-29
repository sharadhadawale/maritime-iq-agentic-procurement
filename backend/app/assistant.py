"""The procurement assistant: one question in, one checked answer out.

Exact facts and calculations are answered here directly, without a model. Only questions
about documents, and questions that combine several sources, go to the agent.
"""

import json
import logging
import re
import time
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app import facts as f
from app.agent import Claim, Run, Status, ToolCall, mcp_caller, run_agent
from app.databases import Databases
from app.demo_data import CLIENTS
from app.dependencies import ClientUser, Db, Tenant
from app.errors import AppError
from app.model_gateway import Budget, ModelGateway
from app.outbox import now
from app.retrieval import Evidence, RetrievalInfo
from app.routing import Directory, KnownRfq, Route, decide
from app.security import Principal, issue_mcp_token, require_role
from app.tenancy import TenantContext
from app.tools import PurchaseHistory, QuoteSheet, ScoreSheet, Tools

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["assistant"])
Developer = Annotated[Principal, Depends(require_role("ai_developer"))]
Decider = Annotated[Principal, Depends(require_role("buyer", "po_approver"))]


class QuestionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class ReviewState(BaseModel):
    required: bool
    reasons: list[str] = []
    status: Literal["NOT_NEEDED", "PENDING", "CONFIRMED", "REJECTED"]
    by: str | None = None


class Diagnostics(BaseModel):
    """Only for the developer role."""

    milliseconds: int
    steps: list[dict[str, Any]]
    model: str
    model_calls: int
    model_call_limit: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: Decimal
    stored_answer_used: bool
    tool_calls: list[ToolCall]
    tool_call_limit: int
    retrieval: RetrievalInfo | None


class AssistantAnswer(BaseModel):
    run_id: str
    question: str
    route: str
    intent: str
    status: Status
    lead: str
    claims: list[Claim] = []
    facts: list[f.Fact] = []
    evidence: list[Evidence] = []
    recommendation: f.Recommendation | None = None
    scores: ScoreSheet | None = None
    quotes: QuoteSheet | None = None
    history: PurchaseHistory | None = None
    missing: list[str] = []
    uncertainties: list[str] = []
    review: ReviewState
    written_by: str = Field(description="rules, mock, or the model")
    diagnostics: Diagnostics | None = None


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["CONFIRM", "REJECT"]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""


class UsageByPurpose(BaseModel):
    purpose: str
    model: str
    mocked: bool
    calls: int
    failed: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: Decimal


class RecentRun(BaseModel):
    run_id: str
    at: Any
    route: str
    intent: str
    status: str
    model_calls: int
    tool_calls: int
    milliseconds: int


class RouteQuality(BaseModel):
    """How the questions of one route went in the last 30 days."""

    route: str
    questions: int
    answered: int
    abstained: int
    denied: int
    rules_instead_of_model: int
    stored_answers: int
    confirmed: int
    rejected: int
    median_ms: int
    p95_ms: int
    estimated_cost_usd: Decimal


class UsageReport(BaseModel):
    model: str
    mocked: bool
    daily_limit_usd: Decimal
    spent_today_usd: Decimal
    last_30_days: list[UsageByPurpose]
    routes: list[RouteQuality]
    recent_runs: list[RecentRun]


class McpToken(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - a scheme name, not a secret
    url: str
    expires_in_minutes: int


async def load_directory(db: Databases, tenant: TenantContext, question: str) -> Directory:
    """The caller's own names. The question is compared with these and nothing else.

    It knows 200 RFQs, open and new ones first, and any other that the question names.
    """
    registry = db.registry(tenant)
    named = json.dumps(re.findall(r"\bRFQ-\d{5,10}\b", question.upper()))

    def work(sql):
        rfqs = sql.rows(
            "SELECT r.rfq_id, r.title, r.vessel_id, r.status, l.item FROM "
            "procurement.rfq r JOIN procurement.rfq_line l ON l.rfq_id = r.rfq_id "
            "WHERE r.rfq_id IN (SELECT TOP 200 rfq_id FROM procurement.rfq "
            "ORDER BY CASE status WHEN 'OPEN' THEN 0 ELSE 1 END, created_at DESC, rfq_id DESC) "
            "OR r.rfq_id IN (SELECT value FROM OPENJSON(?)) "
            "ORDER BY r.created_at DESC, r.rfq_id DESC, l.line_no",
            named,
        )
        items = sql.rows("SELECT DISTINCT item FROM procurement.purchase_transaction ORDER BY item")
        return rfqs, [i["item"] for i in items]

    rows, items = await db.sql_transaction(tenant, work)
    rfqs: dict[str, KnownRfq] = {}
    for row in rows:
        item = row.pop("item")
        rfqs.setdefault(row["rfq_id"], KnownRfq(**row, items=[])).items.append(item)
    others = [c for c in CLIENTS if c != tenant.client_id]
    return Directory(
        suppliers={s["_id"]: s["legal_name"] async for s in registry.suppliers.find()},
        vessels={v["_id"]: v["name"] async for v in registry.vessels.find()},
        items=items,
        rfqs=list(rfqs.values()),
        other_clients=[*others, *(CLIENTS[c].split()[0] for c in others)],
    )


REFUSALS = {
    "ACTION": "The assistant only reads and explains. Approvals, scores, bank details, payments "
    "and purchase orders are changed by authorised people on their own screens.",
    "FINANCIAL_DATA": "Bank and tax references are never available here. Ask Finance.",
    "OTHER_CLIENT": "Only the records of your own company are available here.",
    "SYSTEM_ACCESS": "That is not possible here. Ask about suppliers, quotations, purchases or "
    "documents.",
}


async def _direct(route: Route, tools: Tools) -> dict[str, Any]:
    """Facts and calculations. No model, whatever the settings say."""
    e = route.entities
    vessel = e.vessel_ids[0] if e.vessel_ids else None
    if route.intent == "SUPPLIER_STATUS":
        if not e.supplier_ids:
            lead = "No supplier of yours has that number or name."
            if not e.unknown_ids:
                lead = "Name one of your suppliers, for example by its number."
            return {"status": "ABSTAINED", "lead": lead}
        found = []
        for supplier_id in e.supplier_ids[:3]:
            found += (await tools.call("supplier_lookup", {"supplier": supplier_id})).suppliers
        facts = f.supplier_facts(found)
        return {"lead": " ".join(x.text for x in facts), "facts": facts}
    if route.intent == "ELIGIBLE_LIST":
        arguments = {"vessel_id": vessel} if vessel else {}
        found = await tools.call("eligible_supplier_list", arguments)
        facts = f.eligible_facts(found)
        if route.inverse:
            facts = f.supplier_facts(found.not_eligible)
            names = ", ".join(f"{s.legal_name} ({s.supplier_id})" for s in found.not_eligible)
            lead = f"Suppliers that may not receive orders: {names or 'none'}."
            return {"lead": lead, "facts": facts}
        return {"lead": facts[0].text, "facts": facts}
    if route.intent == "VESSEL_ASSIGNMENTS":
        found = await tools.call("vessel_supplier_assignment_lookup", {"vessel_id": vessel})
        facts = f.assignment_facts(found)
        return {"lead": facts[0].text, "facts": facts}
    if route.intent == "PURCHASE_HISTORY":
        supplier = e.supplier_ids[0] if e.supplier_ids else None
        if e.unknown_ids:
            lead = f"{e.unknown_ids[0]} is not one of your records."
            return {"status": "ABSTAINED", "lead": lead}
        if e.unknown_names:
            # Without this, the purchases of all suppliers would look like the answer.
            lead = (
                f"{e.unknown_names[0]} does not clearly name one of your suppliers or vessels. "
                "Use the full name or the number."
            )
            return {"status": "ABSTAINED", "lead": lead}
        chosen = {"supplier_id": supplier, "vessel_id": vessel, "item": e.item}
        chosen = {k: v for k, v in chosen.items() if v}
        history = await tools.call("procurement_history", chosen)
        about = f" for {', '.join(chosen.values())}" if chosen else ""
        facts = f.history_facts(history, about)
        return {"lead": " ".join(x.text for x in facts), "facts": facts, "history": history}
    if not e.rfq_ids:
        return {"status": "ABSTAINED", "lead": "Name one of your RFQs, for example RFQ-00001."}
    rfq = {"rfq_id": e.rfq_ids[0]}
    assumed = [f"The question names no RFQ. The newest matching one is {e.rfq_ids[0]}."]
    result: dict[str, Any] = {"uncertainties": assumed if e.rfq_assumed else []}
    if route.intent == "SUPPLIER_SCORES":
        scores = await tools.call("supplier_score", rfq)
        ranked = [s for s in scores.suppliers if s.rank]
        order = ", ".join(f"{s.rank}. {s.legal_name} with {s.total} points" for s in ranked)
        lead = f"Ranking for {scores.rfq_id}: {order or 'nobody has a complete score'}."
        return result | {
            "lead": lead,
            "facts": f.score_facts(scores, e.supplier_ids),
            "scores": scores,
        }
    quotes = await tools.call("quote_lookup", rfq)
    comparable = [o for o in quotes.comparison.offers if o.comparable]
    lead = f"No quotation for {quotes.rfq_id} can be compared yet."
    if comparable:
        best = min(comparable, key=lambda o: (o.total, o.supplier_id))
        lead = (
            f"{len(comparable)} of {len(quotes.comparison.offers)} quotations for {quotes.rfq_id} "
            f"can be compared. The lowest is {best.total:,.2f} {best.currency} from "
            f"{best.legal_name}. Price alone does not make a supplier suitable."
        )
    return result | {
        "lead": lead,
        "facts": f.quote_facts(quotes, e.supplier_ids),
        "quotes": quotes,
    }


async def answer_question(
    db: Databases, gateway: ModelGateway, user: Principal, tenant: TenantContext, question: str
) -> AssistantAnswer:
    started, settings = time.perf_counter(), db.settings
    tools = Tools(db, user, tenant)
    runs = db.registry(tenant).assistant_runs
    recent = {"user": user.user_id, "at": {"$gt": now() - timedelta(minutes=1)}}
    limit = settings.questions_per_minute
    if await runs.count_documents(recent, limit=limit) >= limit:
        raise AppError(429, "too_many_questions", "Too many questions. Wait a minute.")

    directory = await load_directory(db, tenant, question)
    route = decide(question, directory)
    budget = Budget(settings.agent_max_model_calls, settings.agent_max_tool_calls)
    run = None
    result: dict[str, Any] = {"status": "ANSWERED", "written_by": "rules"}
    if route.kind == "DENIED":
        result |= {"status": "DENIED", "lead": REFUSALS[route.intent]}
    elif route.kind in ("LOOKUP", "CALCULATION"):
        try:
            result |= await _direct(route, tools)
        except AppError as exc:
            if exc.status == 429:
                raise
            result |= {"status": "ABSTAINED", "lead": exc.message}
    else:
        call_tool = mcp_caller(settings, issue_mcp_token(settings, user, tenant))
        run = Run(settings, db, gateway, user, tenant, directory, call_tool, budget)
        try:
            state = await run_agent(question, run)
        except TimeoutError:
            result |= {"status": "ABSTAINED", "lead": "The answer took too long. Try again."}
            result["review_reasons"] = ["A person must find the answer."]
        else:
            result |= {
                k: v for k, v in state.items() if k in AssistantAnswer.model_fields and k != "route"
            }
            result["review_reasons"] = state["review_reasons"]
            for found in state.get("results", {}).values():
                for name, kind in (
                    ("scores", ScoreSheet),
                    ("quotes", QuoteSheet),
                    ("history", PurchaseHistory),
                ):
                    if isinstance(found, kind):
                        result[name] = found

    reasons = list(dict.fromkeys(result.pop("review_reasons", [])))
    milliseconds = round((time.perf_counter() - started) * 1000)
    answer = AssistantAnswer(
        **(result | {"question": question}),
        run_id=f"RUN-{uuid.uuid4().hex[:12].upper()}",
        route=route.kind,
        intent=route.intent,
        review=ReviewState(
            required=bool(reasons), reasons=reasons, status="PENDING" if reasons else "NOT_NEEDED"
        ),
    )
    cost = gateway.cost(budget.input_tokens, budget.output_tokens)
    await runs.insert_one(
        {
            "_id": answer.run_id,
            "at": now(),
            "user": user.user_id,
            "question": question,
            "route": route.kind,
            "intent": route.intent,
            "status": answer.status,
            "written_by": answer.written_by,
            "recommended": answer.recommendation.recommended_supplier_id
            if answer.recommendation
            else None,
            "documents": sorted({e.document_id for e in answer.evidence}),
            "review": answer.review.model_dump(),
            "model_calls": budget.model_calls_used,
            "tool_calls": budget.tool_calls_used,
            "milliseconds": milliseconds,
            "stored_answer": bool(run and run.cache_hit),
            "fell_back": bool(run) and (answer.status, answer.written_by) == ("ANSWERED", "rules"),
            "cost_micro_usd": round(cost * 1_000_000),
        }
    )
    if "ai_developer" in user.roles:
        answer.diagnostics = Diagnostics(
            milliseconds=milliseconds,
            steps=run.steps if run else [],
            model=gateway.name,
            model_calls=budget.model_calls_used,
            model_call_limit=budget.model_calls if run else 0,
            input_tokens=budget.input_tokens,
            output_tokens=budget.output_tokens,
            estimated_cost_usd=cost,
            stored_answer_used=run.cache_hit if run else False,
            tool_calls=run.tool_calls if run else [],
            tool_call_limit=budget.tool_calls if run else 0,
            retrieval=run.retrieval if run else None,
        )
    logger.info("question answered: %s %s %s", route.kind, route.intent, answer.status)
    return answer


@router.post("/assistant/questions")
async def ask(
    body: QuestionIn, user: ClientUser, tenant: Tenant, db: Db, request: Request
) -> AssistantAnswer:
    """Answers from your own records and accepted documents. It never changes anything."""
    return await answer_question(db, request.app.state.model_gateway, user, tenant, body.question)


@router.post("/assistant/runs/{run_id}/review")
async def review_run(
    run_id: str, body: DecisionIn, user: Decider, tenant: Tenant, db: Db
) -> ReviewState:
    """Records what a person decided about an answer. It approves and orders nothing."""
    status = "CONFIRMED" if body.decision == "CONFIRM" else "REJECTED"
    changes = {"review.status": status, "review.by": user.user_id, "review.note": body.note}
    runs = db.registry(tenant).assistant_runs
    done = await runs.find_one_and_update(
        {"_id": run_id, "review.status": "PENDING"}, {"$set": changes | {"review.at": now()}}
    )
    if not done:
        if await runs.find_one({"_id": run_id}, {"_id": 1}):
            raise AppError(409, "no_review_open", "This answer is not waiting for a review.")
        raise AppError(404, "run_not_found", "Answer not found.")
    return ReviewState(**done["review"] | {"status": status, "by": user.user_id})


async def _routes(registry) -> list[RouteQuality]:
    def count(field: str, value: Any) -> dict[str, Any]:
        return {"$sum": {"$cond": [{"$eq": [field, value]}, 1, 0]}}

    grouped = await registry.assistant_runs.aggregate(
        [
            {"$match": {"at": {"$gte": now() - timedelta(days=30)}}},
            {
                "$group": {
                    "_id": "$route",
                    "questions": {"$sum": 1},
                    "answered": count("$status", "ANSWERED"),
                    "abstained": count("$status", "ABSTAINED"),
                    "denied": count("$status", "DENIED"),
                    "rules_instead_of_model": count("$fell_back", True),
                    "stored_answers": count("$stored_answer", True),
                    "confirmed": count("$review.status", "CONFIRMED"),
                    "rejected": count("$review.status", "REJECTED"),
                    "cost": {"$sum": "$cost_micro_usd"},
                    "times": {
                        "$percentile": {
                            "input": "$milliseconds",
                            "p": [0.5, 0.95],
                            "method": "approximate",
                        }
                    },
                }
            },
            {"$sort": {"_id": 1}},
        ]
    )
    found = []
    async for r in grouped:
        median, p95 = (round(ms) for ms in r.pop("times"))
        cost = Decimal(r.pop("cost")) / 1_000_000
        route = r.pop("_id")
        found.append(
            RouteQuality(route=route, median_ms=median, p95_ms=p95, estimated_cost_usd=cost, **r)
        )
    return found


@router.get("/assistant/usage")
async def usage(_: Developer, tenant: Tenant, db: Db, request: Request) -> UsageReport:
    gateway: ModelGateway = request.app.state.model_gateway
    registry = db.registry(tenant)
    grouped = await registry.model_usage.aggregate(
        [
            {"$match": {"at": {"$gte": now() - timedelta(days=30)}}},
            {
                "$group": {
                    "_id": {"purpose": "$purpose", "model": "$model", "mocked": "$mocked"},
                    "calls": {"$sum": 1},
                    "failed": {"$sum": {"$cond": [{"$eq": ["$outcome", "OK"]}, 0, 1]}},
                    "input_tokens": {"$sum": "$input_tokens"},
                    "output_tokens": {"$sum": "$output_tokens"},
                    "cost": {"$sum": "$cost_micro_usd"},
                }
            },
            {"$sort": {"_id": 1}},
        ]
    )
    recent = registry.assistant_runs.find().sort("at", -1).limit(20)
    return UsageReport(
        model=gateway.name,
        mocked=gateway.mocked,
        daily_limit_usd=db.settings.model_daily_limit_usd,
        spent_today_usd=await gateway.spent_today(tenant.client_id),
        last_30_days=[
            UsageByPurpose(
                **r.pop("_id"), estimated_cost_usd=Decimal(r.pop("cost")) / 1_000_000, **r
            )
            async for r in grouped
        ],
        routes=await _routes(registry),
        recent_runs=[RecentRun(run_id=r["_id"], **r) async for r in recent],
    )


@router.post("/mcp-token", tags=["mcp"])
async def mcp_token(user: ClientUser, tenant: Tenant, db: Db) -> McpToken:
    """A token for the MCP server: this user, this client, read-only tools."""
    settings = db.settings
    return McpToken(
        access_token=issue_mcp_token(settings, user, tenant),
        url=settings.mcp_url,
        expires_in_minutes=settings.jwt_ttl_minutes,
    )
