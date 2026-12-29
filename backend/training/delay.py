"""Trains and judges the delivery-delay model. It is not part of the production image.

python -m training.delay                      measures both clients; changes nothing
python -m training.delay --activate CLIENT --by NAME   uses the model, if it passed every check
python -m training.delay --retire CLIENT --by NAME     goes back to the baseline

Each client is trained on its own deliveries only. Pooling them would show one client the
experience of another.
"""

import argparse
import asyncio
import json
import math
import random
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression

from app.config import REPO_ROOT, AdminSettings, Settings
from app.databases import Databases, sql_connect
from app.demo_data import CLIENTS
from app.predictions import (
    FEATURES,
    MIN_LATE,
    MIN_PREDICTIONS,
    WARM_UP,
    Curve,
    DelayModel,
    Delivery,
    as_order,
    baseline,
    brier,
    features,
    known_on,
    read_history,
    score,
)
from app.tenancy import TenantContext

REPORT = REPO_ROOT / "data" / "evaluation" / "delivery-model.json"

# --- Fixed before the first measurement. docs/PREDICTION.md gives the reasons.
STRENGTH = 1.0  # Regularisation. Not tuned: there is too little data to tune on.
ALARM = 0.3  # From this chance on, a delivery counts as "predicted late".
MIN_IMPROVEMENT = 0.05  # The Brier score must fall by 5% against the baseline.
CALIBRATION_LIMIT = 0.05  # The mean forecast may miss the observed rate by 5 points.
RESAMPLES = 2000


def _fit(x: np.ndarray, y: np.ndarray) -> Curve:
    model = LogisticRegression(alpha=STRENGTH, max_iter=500).fit(x, y)
    return Curve(intercept=float(model.intercept_[0]), weights=model.coef_[0].tolist())


def describe_orders(history: Sequence[Delivery]) -> dict[Delivery, list[float]]:
    """Every order as it looked on its own order date."""
    return {d: features(known_on(history, d.ordered_on), as_order(d)) for d in history}


def train(
    history: Sequence[Delivery],
    day: date,
    ranges: int = 0,
    described: dict[Delivery, list[float]] | None = None,
) -> DelayModel | None:
    """Uses only deliveries finished before `day`. No model if all of them ended alike."""
    known = known_on(history, day)
    if len({d.late for d in known}) < 2:
        return None
    described = described or describe_orders(known)
    x = np.array([described[d] for d in known])
    y = np.array([d.late for d in known])
    centre, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale < 1e-9] = 1.0
    scaled = (x - centre) / scale
    rng, others = np.random.default_rng(7), []
    while len(others) < ranges:
        pick = rng.integers(0, len(y), len(y))
        if len(set(y[pick].tolist())) == 2:
            others.append(_fit(scaled[pick], y[pick]))
    return DelayModel(
        version=f"delay-logistic-1+{day}",
        features=FEATURES,
        trained_on=day,
        training_deliveries=len(known),
        currency=known[0].currency,
        centre=centre.tolist(),
        scale=scale.tolist(),
        lowest=x.min(axis=0).tolist(),
        highest=x.max(axis=0).tolist(),
        curve=_fit(scaled, y),
        resampled=others,
    )


def walk_forward(history: Sequence[Delivery]) -> list[dict]:
    """Predicts each order as on its order date. The model is trained again every month."""
    rows, model, month = [], None, None
    described = describe_orders(history)
    for d in sorted(history, key=lambda d: (d.ordered_on, d.delivered_on, d.supplier_id)):
        known = known_on(history, d.ordered_on)
        if len(known) < WARM_UP:
            continue
        if (first := d.ordered_on.replace(day=1)) != month:
            month, model = first, train(history, first, described=described)
        simple = baseline(known, d.supplier_id)
        average = (sum(k.late for k in known) + 1) / (len(known) + 2)
        last = [k.late for k in known if k.supplier_id == d.supplier_id][-10:]
        rows.append(
            {
                "ordered_on": d.ordered_on,
                "late": d.late,
                "average_rate": average,
                "last_ten": sum(last) / len(last) if last else average,
                "baseline": simple.probability,
                "model": score(model, described[d])[0] if model else simple.probability,
            }
        )
    return rows


def _calibration(p: np.ndarray, y: np.ndarray) -> list[dict]:
    edges = (0, 0.15, 0.3, 0.5, 1.01)
    groups = []
    for low, high in zip(edges, edges[1:], strict=False):
        inside = (p >= low) & (p < high)
        if inside.any():
            groups.append(
                {
                    "from": low,
                    "to": min(high, 1),
                    "orders": int(inside.sum()),
                    "predicted": round(float(p[inside].mean()), 3),
                    "observed": round(float(y[inside].mean()), 3),
                }
            )
    return groups


def measure(rows: list[dict], name: str) -> dict:
    p = np.array([r[name] for r in rows], dtype=float)
    y = np.array([r["late"] for r in rows], dtype=float)
    alarm = p >= ALARM
    hits = float((alarm * y).sum())
    precision = hits / alarm.sum() if alarm.any() else None
    recall = hits / y.sum() if y.any() else None
    f1 = 2 * hits / (alarm.sum() + y.sum()) if alarm.any() or y.any() else None
    safe = np.clip(p, 0.001, 0.999)
    return {
        "brier": round(brier(p.tolist(), y.tolist()), 4),
        "log_loss": round(float(-(y * np.log(safe) + (1 - y) * np.log(1 - safe)).mean()), 4),
        "alarms": int(alarm.sum()),
        "precision": None if precision is None else round(float(precision), 3),
        "recall": None if recall is None else round(float(recall), 3),
        "f1": None if f1 is None else round(float(f1), 3),
        "mean_forecast": round(float(p.mean()), 3),
        "calibration": _calibration(p, y),
    }


def judge(rows: list[dict]) -> dict:
    """The acceptance rule. All four checks must pass."""
    late = sum(r["late"] for r in rows)
    result = {"predictions": len(rows), "late": late, "checks": {}, "accepted": False}
    if not rows:
        return result | {"checks": {"enough_predictions": False}}
    y = np.array([r["late"] for r in rows], dtype=float)
    simple = (np.array([r["baseline"] for r in rows]) - y) ** 2
    model = (np.array([r["model"] for r in rows]) - y) ** 2
    pick = np.random.default_rng(11).integers(0, len(rows), (RESAMPLES, len(rows)))
    gains = 1 - model[pick].mean(axis=1) / np.maximum(simple[pick].mean(axis=1), 1e-9)
    gain = 1 - model.mean() / max(simple.mean(), 1e-9)
    low, high = np.quantile(gains, [0.025, 0.975])
    miss = abs(float(np.mean([r["model"] for r in rows]) - y.mean()))
    checks = {
        "enough_predictions": len(rows) >= MIN_PREDICTIONS and late >= MIN_LATE,
        "better_than_baseline": bool(gain >= MIN_IMPROVEMENT),
        "not_by_chance": bool(low > 0),
        "calibrated": miss <= CALIBRATION_LIMIT,
    }
    return result | {
        "improvement": round(float(gain), 3),
        "improvement_95": [round(float(low), 3), round(float(high), 3)],
        "calibration_error": round(miss, 3),
        "checks": checks,
        "accepted": all(checks.values()),
    }


# --- Simulated history. It shows whether the procedure can find a pattern that exists.


def simulate(count: int, seed: int, pattern: bool) -> list[Delivery]:
    """With a pattern, short promises and large orders are late more often. Invented numbers.

    Without one, only the supplier matters, as in the project's own test data.
    """
    rng = random.Random(seed)  # noqa: S311 - reproducible test data, not security
    start, rows = date(2024, 1, 1), []
    for _ in range(count):
        supplier = rng.randrange(6)
        ordered = start + timedelta(days=rng.randrange(1000))
        days, quantity = rng.randint(7, 40), rng.randint(1, 40)
        chance = -1.8 + 0.35 * supplier
        if pattern:
            chance += 1.1 * (22 - days) / 10 + 0.7 * (quantity - 20) / 12
        late = rng.random() < 1 / (1 + math.exp(-chance))
        promised = ordered + timedelta(days=days)
        delivered = promised + timedelta(days=rng.randint(1, 9) if late else -rng.randint(0, 4))
        value = quantity * rng.uniform(100, 900)
        rows.append(
            Delivery(f"SIM-{supplier}", ordered, promised, quantity, value, "USD", delivered)
        )
    return rows


def simulated_check(sizes=(50, 400, 1200), seeds: int = 10) -> list[dict]:
    results = []
    for pattern in (True, False):
        for size in sizes:
            found = [judge(walk_forward(simulate(size, s, pattern))) for s in range(seeds)]
            gains = sorted(f["improvement"] for f in found)
            results.append(
                {
                    "pattern": pattern,
                    "deliveries": size,
                    "histories": seeds,
                    "accepted": sum(f["accepted"] for f in found),
                    "median_improvement": round(float(np.median(gains)), 3),
                    "lowest_improvement": gains[0],
                    "highest_improvement": gains[-1],
                }
            )
    return results


# --- Command line


def describe(history: Sequence[Delivery]) -> dict:
    by_supplier = {}
    for d in history:
        entry = by_supplier.setdefault(d.supplier_id, {"deliveries": 0, "late": 0})
        entry["deliveries"] += 1
        entry["late"] += d.late
    gaps = [(d.quantity <= 0) or (d.value <= 0) or d.promised_on < d.ordered_on for d in history]
    return {
        "deliveries": len(history),
        "late": sum(d.late for d in history),
        "first_order": str(min(d.ordered_on for d in history)),
        "last_order": str(max(d.ordered_on for d in history)),
        "impossible_values": sum(gaps),
        "delivered_before_ordered": sum(d.delivered_on < d.ordered_on for d in history),
        "currencies": sorted({d.currency for d in history}),
        "suppliers": dict(sorted(by_supplier.items())),
    }


async def _histories(settings: Settings, clients: Sequence[str]) -> dict[str, list[Delivery]]:
    db = Databases(settings)
    try:
        return {c: await db.sql_transaction(TenantContext(c), read_history) for c in clients}
    finally:
        await db.close()


def evaluate(history: Sequence[Delivery]) -> dict:
    rows = walk_forward(history)
    names = ("average_rate", "last_ten", "baseline", "model")
    return {
        "data": describe(history),
        "test_period": [str(rows[0]["ordered_on"]), str(rows[-1]["ordered_on"])] if rows else None,
        "decision": judge(rows),
        "measures": {n: measure(rows, n) for n in names} if rows else {},
    }


def decide(settings: AdminSettings, client: str, model: DelayModel | None, why: str, by: str):
    """Written by the administrator, because the application may only read this table."""
    database = settings.database_prefix + TenantContext(client).sql_database
    password = settings.sqlserver_password.get_secret_value()
    connection = sql_connect(settings, database, "sa", password, autocommit=True, timeout=15)
    try:
        connection.cursor().execute(
            "INSERT INTO procurement.prediction_model (model, reason, decided_by) VALUES (?, ?, ?)",
            (model.model_dump_json() if model else None, why, by),
        )
    finally:
        connection.close()


def activate(settings: AdminSettings, client: str, history: Sequence[Delivery], by: str) -> str:
    decision = judge(walk_forward(history))
    if not decision["accepted"]:
        failed = ", ".join(k for k, ok in decision["checks"].items() if not ok)
        raise SystemExit(f"Refused. The model for {client} failed: {failed}. The baseline stays.")
    model = train(history, datetime.now(UTC).date(), ranges=100)
    decide(settings, client, model, f"Accepted: {decision['improvement']:.1%} better.", by)
    return model.version


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--activate", choices=sorted(CLIENTS))
    action.add_argument("--retire", choices=sorted(CLIENTS))
    parser.add_argument("--by", help="The person who decides")
    parser.add_argument("--report", type=Path, default=REPORT)
    options = parser.parse_args()
    if (client := options.activate or options.retire) and not options.by:
        parser.error("--by is needed: a person decides")
    if options.retire:
        decide(AdminSettings(), client, None, "Retired by a person.", options.by)
        print(f"{client}: the baseline answers from now on.")
        return
    histories = asyncio.run(_histories(Settings(), [client] if client else sorted(CLIENTS)))
    if client:
        version = activate(AdminSettings(), client, histories[client], options.by)
        print(f"{client}: {version} is active.")
        return
    report = {
        "measured_on": str(datetime.now(UTC).date()),
        "clients": {c: evaluate(h) for c, h in histories.items()},
        "simulated": simulated_check(),
    }
    options.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
