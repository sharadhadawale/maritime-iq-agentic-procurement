"""How likely is a late delivery? A baseline from observed records, and room for a model.

The baseline is the supplier's own late rate, pulled towards the client's average while there
are few records. A trained model is used only after an administrator activated it, and never
where it is out of its depth. docs/PREDICTION.md explains the rules and the measurements.

A prediction is advice. Eligibility, scores, recommendations and orders do not read it.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Path
from pydantic import BaseModel, ConfigDict, Field

from app.databases import Databases, Sql
from app.dependencies import ClientUser, Db, Tenant
from app.eligibility import today
from app.errors import AppError
from app.tenancy import TenantContext

router = APIRouter(prefix="/api/v1", tags=["predictions"])

BASELINE_VERSION = "late-rate-1"
# The client's average counts as much as this many deliveries of the supplier.
PRIOR_DELIVERIES = 5
Z90 = 1.6449  # A range that should hold the true rate 9 times in 10.
FEATURES = ("supplier_late_rate", "promised_days", "quantity", "log_value")
# With fewer cases the measures below move too much by chance to mean anything.
WARM_UP = 20  # Finished deliveries needed before the first prediction counts.
MONITOR_WINDOW, MONITOR_MINIMUM, DRIFT_MINIMUM = 200, 50, 100
DRIFT_LIMIT = 0.2


@dataclass(frozen=True)
class Delivery:
    """A finished delivery. Everything but the last date was known when it was ordered."""

    supplier_id: str
    ordered_on: date
    promised_on: date
    quantity: float
    value: float
    currency: str
    delivered_on: date

    @property
    def late(self) -> bool:
        return self.delivered_on > self.promised_on

    @property
    def promised_days(self) -> int:
        return (self.promised_on - self.ordered_on).days


# --- Baseline


@dataclass(frozen=True)
class Baseline:
    probability: float
    low: float
    high: float
    supplier_deliveries: int
    supplier_late: int


def known_on(history: Sequence[Delivery], day: date) -> list[Delivery]:
    """What could be known on that morning. This is what prevents target leakage."""
    return [d for d in history if d.delivered_on < day]


def baseline(known: Sequence[Delivery], supplier_id: str) -> Baseline:
    late = sum(d.late for d in known)
    average = (late + 1) / (len(known) + 2)
    own = [d.late for d in known if d.supplier_id == supplier_id]
    n = len(own) + PRIOR_DELIVERIES
    p = (sum(own) + PRIOR_DELIVERIES * average) / n
    # Wilson's range, which stays between 0 and 1.
    centre = (p + Z90**2 / (2 * n)) / (1 + Z90**2 / n)
    half = Z90 * math.sqrt(p * (1 - p) / n + Z90**2 / (4 * n * n)) / (1 + Z90**2 / n)
    return Baseline(p, max(0.0, centre - half), min(1.0, centre + half), len(own), sum(own))


# --- Model


class Curve(BaseModel):
    """One logistic regression: an intercept and a weight for each scaled feature."""

    intercept: float
    weights: list[float] = Field(min_length=len(FEATURES), max_length=len(FEATURES))


class DelayModel(BaseModel):
    """Plain numbers instead of a pickled object, which could run code when it is loaded."""

    model_config = ConfigDict(extra="forbid")

    version: str
    features: tuple[str, ...]
    trained_on: date = Field(description="Only deliveries finished before this day were used")
    training_deliveries: int
    currency: str
    centre: list[float]
    scale: list[float]
    lowest: list[float]
    highest: list[float]
    curve: Curve
    resampled: list[Curve] = Field(description="The same fit on resampled orders, for the range")


def features(known: Sequence[Delivery], order: "Order") -> list[float]:
    return [
        baseline(known, order.supplier_id).probability,
        float(order.promised_days),
        float(order.quantity),
        math.log(max(order.value, 0.01)),
    ]


@dataclass(frozen=True)
class Order:
    supplier_id: str
    promised_days: int
    quantity: float
    value: float
    currency: str


def as_order(d: Delivery) -> Order:
    return Order(d.supplier_id, d.promised_days, d.quantity, d.value, d.currency)


def _probability(curve: Curve, scaled: list[float]) -> float:
    x = curve.intercept + sum(w * v for w, v in zip(curve.weights, scaled, strict=True))
    return 1 / (1 + math.exp(-max(-35.0, min(35.0, x))))


def score(model: DelayModel, values: list[float]) -> tuple[float, float, float]:
    """The probability, and the range that 90% of the resampled fits give."""
    scaled = [(v - c) / s for v, c, s in zip(values, model.centre, model.scale, strict=True)]
    p = _probability(model.curve, scaled)
    if not model.resampled:
        return p, p, p
    others = sorted(_probability(c, scaled) for c in model.resampled)
    cut = int(len(others) * 0.05)
    return p, min(p, others[cut]), max(p, others[-1 - cut])


def why_not(model: DelayModel | None, values: list[float], currency: str) -> str | None:
    """Why the baseline must answer instead of the model, or nothing."""
    if model is None:
        return "No model has been accepted."
    if model.features != FEATURES:
        return "The active model expects other inputs."
    if currency != model.currency:
        return f"The model only knows orders in {model.currency}."
    for name, v, low, high in zip(FEATURES, values, model.lowest, model.highest, strict=True):
        if not low <= v <= high:
            return f"The model has seen no order like this one ({name.replace('_', ' ')})."
    return None


class DelayRisk(BaseModel):
    late_probability: float = Field(description="Chance of arriving after the promised day")
    range_low: float
    range_high: float
    source: Literal["BASELINE", "MODEL"]
    version: str
    baseline_probability: float
    why_baseline: str | None = Field(description="Why no model answered")
    supplier_deliveries: int = Field(description="Finished deliveries this is based on")
    supplier_late: int


def predict(
    known: Sequence[Delivery], order: Order, model: DelayModel | None, blocked: str | None = None
) -> DelayRisk:
    simple = baseline(known, order.supplier_id)
    p, low, high = simple.probability, simple.low, simple.high
    values = features(known, order)
    reason = blocked or why_not(model, values, order.currency)
    if model and not reason:
        p, low, high = score(model, values)
    return DelayRisk(
        late_probability=round(p, 3),
        range_low=round(low, 3),
        range_high=round(high, 3),
        source="BASELINE" if reason else "MODEL",
        version=BASELINE_VERSION if reason or not model else model.version,
        baseline_probability=round(simple.probability, 3),
        why_baseline=reason,
        supplier_deliveries=simple.supplier_deliveries,
        supplier_late=simple.supplier_late,
    )


# --- Monitoring


def brier(predicted: Sequence[float], late: Sequence[bool]) -> float | None:
    """Mean squared error of a probability: 0 is perfect, and lower is better."""
    if not late:
        return None
    return sum((p - y) ** 2 for p, y in zip(predicted, late, strict=True)) / len(late)


def drift(before: Sequence[float], recent: Sequence[float], bins: int = 4) -> float | None:
    """Population stability index. Empty when either side has too few cases to judge."""
    if min(len(before), len(recent)) < DRIFT_MINIMUM:
        return None
    ordered = sorted(before)
    edges = sorted({ordered[len(ordered) * i // bins] for i in range(1, bins)})

    def shares(values: Sequence[float]) -> list[float]:
        counts = [0] * (len(edges) + 1)
        for v in values:
            counts[sum(v >= e for e in edges)] += 1
        # Half a case is added so that an empty bin does not divide by zero.
        return [(c + 0.5) / (len(values) + 0.5 * len(counts)) for c in counts]

    pairs = zip(shares(before), shares(recent), strict=True)
    return sum((r - b) * math.log(r / b) for b, r in pairs)


class Quality(BaseModel):
    deliveries: int
    late: int
    brier_average_rate: float | None = Field(description="Error if every supplier were average")
    brier_baseline: float | None
    brier_model: float | None = Field(description="Only orders placed after the training")


class Drift(BaseModel):
    input: str
    index: float | None = Field(description="Above 0.2 needs a look. Empty: too few cases")


class Monitoring(BaseModel):
    serving: Literal["BASELINE", "MODEL"]
    version: str
    reason: str
    recent: Quality = Field(description="Each delivery judged by what was known when ordered")
    since_training: Quality | None
    drift: list[Drift]
    enough_for_training: bool
    retrain: list[str] = Field(description="Reasons to train again. Empty: none")
    last_delivery_on: date | None


# Decided before the first measurement; docs/PREDICTION.md gives the reasons.
MIN_PREDICTIONS, MIN_LATE = 200, 50


def _quality(
    history: Sequence[Delivery], judged: Sequence[Delivery], model: DelayModel | None
) -> Quality:
    late, simple, average, modelled = [], [], [], []
    for d in judged:
        known = known_on(history, d.ordered_on)
        if len(known) < WARM_UP:
            continue
        late.append(d.late)
        simple.append(baseline(known, d.supplier_id).probability)
        average.append((sum(k.late for k in known) + 1) / (len(known) + 2))
        if model:
            values = features(known, as_order(d))
            # As served: where the model must not answer, the baseline did.
            usable = not why_not(model, values, d.currency)
            modelled.append(score(model, values)[0] if usable else simple[-1])
    return Quality(
        deliveries=len(late),
        late=sum(late),
        brier_average_rate=brier(average, late),
        brier_baseline=brier(simple, late),
        brier_model=brier(modelled, late) if model else None,
    )


def monitor(history: Sequence[Delivery], model: DelayModel | None) -> Monitoring:
    history = sorted(history, key=lambda d: (d.delivered_on, d.ordered_on, d.supplier_id))
    recent = history[-MONITOR_WINDOW:]
    since = quality = None
    if model:
        since = [d for d in history if d.ordered_on >= model.trained_on]
        quality = _quality(history, since[-MONITOR_WINDOW:], model)
    middle = len(recent) // 2
    drifts = [
        Drift(
            input=name,
            index=drift(*(list(map(get, r)) for r in (recent[:middle], recent[middle:]))),
        )
        for name, get in (
            ("promised_days", lambda d: float(d.promised_days)),
            ("quantity", lambda d: d.quantity),
            ("log_value", lambda d: math.log(max(d.value, 0.01))),
        )
    ]
    retrain, reason = [], "No model has been accepted."
    serving: Literal["BASELINE", "MODEL"] = "BASELINE"
    if model and quality:
        serving, reason = "MODEL", "The active model has not done worse than the baseline."
        if quality.deliveries < MONITOR_MINIMUM:
            reason = f"Fewer than {MONITOR_MINIMUM} new deliveries: the model is not judged yet."
        elif quality.brier_model >= quality.brier_baseline:
            serving = "BASELINE"
            reason = "The active model did no better than the baseline on newer orders."
            retrain.append(reason)
        if len(since) >= MIN_PREDICTIONS:
            retrain.append(f"{len(since)} deliveries were ordered since the training.")
    if any(d.index is not None and d.index > DRIFT_LIMIT for d in drifts) and model:
        retrain.append("Recent orders look different from earlier ones.")
    enough = len(history) >= MIN_PREDICTIONS and sum(d.late for d in history) >= MIN_LATE
    if not model and enough:
        retrain.append("There is now enough history to train and judge a model.")
    return Monitoring(
        serving=serving,
        version=model.version if model and serving == "MODEL" else BASELINE_VERSION,
        reason=reason,
        recent=_quality(history, recent, None),
        since_training=quality,
        drift=drifts,
        enough_for_training=enough,
        retrain=retrain,
        last_delivery_on=history[-1].delivered_on if history else None,
    )


# --- Database


def read_history(sql: Sql) -> list[Delivery]:
    rows = sql.rows(
        "SELECT m.jcds_supplier_id AS supplier_id, t.order_date AS ordered_on, d.promised_on, "
        "t.quantity, t.quantity * t.unit_price AS value, t.currency, d.delivered_on "
        "FROM procurement.delivery_record d "
        "JOIN procurement.purchase_transaction t ON t.transaction_id = d.transaction_id "
        "JOIN procurement.supplier_master m ON m.supplier_key = t.supplier_key "
        "ORDER BY d.delivered_on, d.transaction_id"
    )
    return [
        Delivery(**r | {"quantity": float(r["quantity"]), "value": float(r["value"])}) for r in rows
    ]


def read_model(sql: Sql) -> DelayModel | None:
    row = sql.one("SELECT TOP 1 model FROM procurement.prediction_model ORDER BY decision_id DESC")
    return DelayModel.model_validate_json(row["model"]) if row and row["model"] else None


async def _load(db: Databases, tenant: TenantContext) -> tuple[list[Delivery], DelayModel | None]:
    return await db.sql_transaction(tenant, lambda sql: (read_history(sql), read_model(sql)))


# --- API


class QuotationRisk(DelayRisk):
    quotation_id: str
    supplier_id: str
    legal_name: str
    promised_days: int = Field(description="Quoted by the supplier. Not a prediction")


class RfqRisk(BaseModel):
    rfq_id: str
    predicted_on: date
    synthetic_history: bool = Field(description="True: a demonstration, not evidence")
    notice: str
    quotations: list[QuotationRisk]


NOTICE = (
    "An estimate from earlier deliveries, not a fact. It does not change eligibility, scores, "
    "recommendations or approvals."
)
RfqId = Annotated[str, Path(pattern=r"^RFQ-\d{5,9}$")]


@router.get("/rfqs/{rfq_id}/delivery-risk")
async def rfq_delivery_risk(rfq_id: RfqId, _: ClientUser, tenant: Tenant, db: Db) -> RfqRisk:
    """How likely each quotation of this RFQ would arrive late, if it were ordered today."""

    def work(sql: Sql):
        if not sql.one("SELECT 1 AS ok FROM procurement.rfq WHERE rfq_id = ?", rfq_id):
            raise AppError(404, "rfq_not_found", "RFQ not found.")
        quotations = sql.rows(
            "SELECT q.quotation_id, m.jcds_supplier_id AS supplier_id, m.legal_name, "
            "q.currency, q.total, q.lead_days, (SELECT SUM(l.quantity) FROM procurement.rfq_line l "
            "WHERE l.rfq_id = q.rfq_id) AS quantity "
            "FROM procurement.quotation q "
            "JOIN procurement.supplier_master m ON m.supplier_key = q.supplier_key "
            "WHERE q.rfq_id = ? ORDER BY m.jcds_supplier_id",
            rfq_id,
        )
        return quotations, read_history(sql), read_model(sql)

    quotations, history, model = await db.sql_transaction(tenant, work)
    state = monitor(history, model)
    blocked = state.reason if model and state.serving == "BASELINE" else None
    known = known_on(history, today())
    risks = []
    for q in quotations:
        order = Order(
            q["supplier_id"], q["lead_days"], float(q["quantity"]), float(q["total"]), q["currency"]
        )
        risks.append(
            QuotationRisk(
                quotation_id=q["quotation_id"],
                supplier_id=q["supplier_id"],
                legal_name=q["legal_name"],
                promised_days=q["lead_days"],
                **predict(known, order, model, blocked).model_dump(),
            )
        )
    return RfqRisk(
        rfq_id=rfq_id,
        predicted_on=today(),
        synthetic_history=db.settings.environment in ("local", "test"),
        notice=NOTICE,
        quotations=risks,
    )


@router.get("/predictions/delivery-risk/monitoring")
async def delivery_risk_monitoring(_: ClientUser, tenant: Tenant, db: Db) -> Monitoring:
    """How good the estimates were for finished deliveries, and which source answers now."""
    return monitor(*await _load(db, tenant))
