"""P5: the delivery-delay baseline, the model, and what may never depend on them."""

import json
from datetime import date, timedelta

import pytest

from app.predictions import (
    BASELINE_VERSION,
    FEATURES,
    Curve,
    DelayModel,
    Delivery,
    Order,
    baseline,
    brier,
    drift,
    known_on,
    monitor,
    predict,
)
from training import delay

DAY = date(2026, 1, 1)
ORDER = Order("SUP-001", 20, 5, 1000, "USD")


def delivery(supplier="SUP-001", ordered=0, late=False, **changes) -> Delivery:
    start = DAY + timedelta(days=ordered)
    values = {
        "supplier_id": supplier,
        "ordered_on": start,
        "promised_on": start + timedelta(days=20),
        "quantity": 5,
        "value": 1000,
        "currency": "USD",
        "delivered_on": start + timedelta(days=25 if late else 18),
    }
    return Delivery(**values | changes)


def model(**changes) -> DelayModel:
    values = {
        "version": "test",
        "features": FEATURES,
        "trained_on": DAY,
        "training_deliveries": 300,
        "currency": "USD",
        "centre": [0, 0, 0, 0],
        "scale": [1, 1, 1, 1],
        "lowest": [0, 1, 1, 0],
        "highest": [1, 60, 60, 20],
        "curve": Curve(intercept=2, weights=[0, 0, 0, 0]),
        "resampled": [],
    }
    return DelayModel(**values | changes)


# --- Baseline


def test_few_records_are_pulled_towards_the_average_and_have_a_wide_range():
    others = [delivery("SUP-002", i, late=i % 4 == 0) for i in range(40)]
    one_late = baseline([*others, delivery(late=True)], "SUP-001")
    many_late = baseline([*others, *(delivery(ordered=i, late=True) for i in range(40))], "SUP-001")
    assert 0.25 < one_late.probability < 0.5  # One late delivery is not "always late".
    assert many_late.probability > 0.9
    assert one_late.high - one_late.low > 2 * (many_late.high - many_late.low)
    assert one_late.low <= one_late.probability <= one_late.high


def test_without_any_history_the_answer_is_half_with_a_wide_range():
    result = baseline([], "SUP-001")
    assert result.probability == 0.5
    assert result.high - result.low > 0.5


def test_a_delivery_that_had_not_arrived_yet_is_not_used():
    history = [delivery(ordered=0, late=True), delivery(ordered=10)]
    assert known_on(history, DAY + timedelta(days=25)) == []  # It arrives that day.
    assert known_on(history, DAY + timedelta(days=26)) == history[:1]


def test_the_future_cannot_change_an_earlier_prediction():
    history = delay.simulate(150, seed=1, pattern=True)
    cut = date(2025, 6, 1)
    changed = [
        d
        if d.delivered_on < cut
        else Delivery(**vars(d) | {"delivered_on": d.promised_on + timedelta(days=60)})
        for d in history
    ]
    before, after = (
        [
            {k: v for k, v in r.items() if k != "late"}
            for r in delay.walk_forward(h)
            if r["ordered_on"] < cut
        ]
        for h in (history, changed)
    )
    assert len(before) > 20
    assert before == after


# --- Model


def test_the_plain_python_score_equals_scikit_learn():
    import numpy as np
    from sklearn.linear_model import LogisticRegression

    history = delay.simulate(200, seed=2, pattern=True)
    trained = delay.train(history, date(2027, 6, 1))
    described = delay.describe_orders(history)
    x = (np.array([described[d] for d in history]) - trained.centre) / trained.scale
    y = [d.late for d in history]
    expected = (
        LogisticRegression(alpha=delay.STRENGTH, max_iter=500).fit(x, y).predict_proba(x)[:, 1]
    )
    actual = [delay.score(trained, described[d])[0] for d in history]
    assert actual == pytest.approx(expected.tolist(), abs=1e-9)


def test_a_saved_model_gives_the_same_answer_and_a_range():
    history = delay.simulate(200, seed=2, pattern=True)
    trained = delay.train(history, date(2027, 6, 1), ranges=40)
    loaded = DelayModel.model_validate_json(trained.model_dump_json())
    order = Order("SIM-1", 20, 20, 9000, "USD")
    result = predict(history, order, loaded)
    assert result == predict(history, order, trained)
    assert result.source == "MODEL"
    assert result.range_low < result.late_probability < result.range_high


@pytest.mark.parametrize(
    ("changes", "order", "words"),
    [
        (None, ORDER, "No model"),
        ({}, Order("SUP-001", 90, 5, 1000, "USD"), "promised days"),
        ({}, Order("SUP-001", 20, 5, 1000, "EUR"), "USD"),
        ({"features": ("other",)}, ORDER, "other inputs"),
    ],
)
def test_the_baseline_answers_where_the_model_must_not(changes, order, words):
    active = None if changes is None else model(**changes)
    result = predict([delivery(ordered=i) for i in range(10)], order, active)
    assert (result.source, result.version) == ("BASELINE", BASELINE_VERSION)
    assert words in result.why_baseline
    assert result.late_probability == result.baseline_probability


# --- The acceptance rule


def test_the_rule_accepts_a_real_pattern_when_there_is_enough_history():
    decision = delay.judge(delay.walk_forward(delay.simulate(1200, seed=0, pattern=True)))
    assert decision["accepted"], decision


@pytest.mark.parametrize(("size", "pattern"), [(50, True), (1200, False)])
def test_the_rule_refuses_little_history_and_no_pattern(size, pattern):
    decision = delay.judge(delay.walk_forward(delay.simulate(size, seed=0, pattern=pattern)))
    assert not decision["accepted"], decision


def test_a_refused_model_cannot_be_activated(monkeypatch):
    monkeypatch.setattr(delay, "decide", lambda *_: pytest.fail("must not be saved"))
    with pytest.raises(SystemExit, match="enough_predictions"):
        delay.activate(None, "northstar", delay.simulate(50, 0, True), "tester")


# --- Monitoring


def test_brier_and_drift():
    assert brier([1, 0], [True, False]) == 0
    assert brier([0.5], [True]) == 0.25
    assert brier([], []) is None
    same = [float(i % 10) for i in range(200)]
    assert drift(same[:100], same[100:]) < 0.05
    assert drift(same[:100], [v + 8 for v in same[100:]]) > 0.2
    assert drift(same[:99], same[100:]) is None  # Too few to judge.


def test_a_model_that_does_worse_than_the_baseline_is_switched_off():
    history = [delivery(ordered=-90 + i) for i in range(60)]
    history += [delivery(ordered=i) for i in range(60)]
    wrong = model()  # Always says 88% late, while everything arrives on time.
    state = monitor(history, wrong)
    assert (state.serving, state.version) == ("BASELINE", BASELINE_VERSION)
    assert state.since_training.brier_model > state.since_training.brier_baseline
    assert state.retrain == [state.reason]


def test_a_new_model_is_not_judged_on_a_few_deliveries():
    history = [delivery(ordered=-90 + i) for i in range(60)]
    history += [delivery(ordered=i) for i in range(5)]
    state = monitor(history, model())
    assert state.serving == "MODEL"
    assert "not judged yet" in state.reason


def test_monitoring_works_without_any_delivery():
    state = monitor([], None)
    assert (state.serving, state.recent.deliveries, state.last_delivery_on) == ("BASELINE", 0, None)
    assert state.retrain == []


# --- What may never depend on a prediction


def test_no_decision_reads_a_prediction():
    from app.config import REPO_ROOT

    for path in (REPO_ROOT / "backend" / "app").glob("*.py"):
        if path.name not in ("predictions.py", "main.py", "bootstrap.py"):
            text = path.read_text(encoding="utf-8")
            assert "prediction" not in text.lower(), path.name
    production = (REPO_ROOT / "backend" / "requirements.lock").read_text(encoding="utf-8")
    assert "scikit-learn" not in production


def test_the_saved_report_matches_the_decision_rule():
    from app.config import REPO_ROOT

    path = REPO_ROOT / "data" / "evaluation" / "delivery-model.json"
    if not path.exists():
        pytest.skip("not measured yet")
    for client in json.loads(path.read_text(encoding="utf-8"))["clients"].values():
        decision = client["decision"]
        assert decision["accepted"] == all(decision["checks"].values())
