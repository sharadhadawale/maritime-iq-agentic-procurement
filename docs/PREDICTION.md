# P5: predicting late deliveries

**Decision: no-go for a trained model. Go for the simple baseline.** The model was refused for
both clients. For Northstar it was 25% worse than the baseline. For BlueWake it looked 11%
better, but with 5 late deliveries in the test the true difference could be anywhere from 27%
worse to 39% better.

This is a **learning demonstration with synthetic data**, not a commercially validated prediction.

![Prediction](diagrams/19-delivery-prediction.svg)

## 1. The data

Measured on 29 December 2026 in the clients' own SQL Server databases.

| | Northstar | BlueWake |
|---|---|---|
| Finished deliveries | 50 | 50 |
| Late | 12 | 10 |
| Orders between | Feb 2024 and Oct 2026 | Jan 2024 and Jun 2026 |
| Suppliers | 4 | 3 |
| Missing or impossible values | None | None |

It is complete and consistent, but does not suit the purpose:

- **Synthetic.** `backend/app/seed.py` decides each late delivery by a random draw with a fixed
  chance for each supplier. Promise, quantity, price and season have no influence. So nothing
  beyond the supplier's own rate *can* be learned, and no model can prove its worth here.
- **Too small.** 50 for each client, and the clients' records must not be pooled: one client
  would profit from the other's confidential experience.
- **No new facts arrive.** The workflow ends when the supplier acknowledges the order. The ERP
  has no step that records when an order arrived, so the history does not grow.
- **The target is clean only because it is invented.** Real records would need a rule for partial
  deliveries, for changed promises and for delays that the buyer caused.

## 2. Which prediction

| Priority | Use case | Data | Decision |
|---|---|---|---|
| 1 | Late delivery | 100 finished deliveries | **Tried**, with baseline and model |
| 2 | Lead time in days | The same 100. The promise misses by 2.75 days on average (root mean square 3.5) | Not trained: same records, same limits |
| 3 | Abnormal price | 5 to 14 prices for each item and client, all within 12% of the median. No price is labelled as abnormal | Not trained: precision and recall could not be measured. If it is needed, start with a fixed distance from the median |
| 4 | Price forecast | The same prices, typically 3 weeks to 5 months apart | Not trained: too few, and the data contains no trend |

## The rule, fixed before the first measurement

This section was committed before any model saw the project's delivery history.

**Question.** When an order is placed, how likely is it to arrive after the promised day?

**Baseline.** The supplier's own late rate, from deliveries finished before the order date. It is
pulled towards the client's average with the weight of 5 deliveries, because "1 of 1 late" does
not mean "always late". Two simpler rules are shown for comparison: the client's average, and the
supplier's last ten deliveries.

**Model.** One logistic regression for each client with four inputs, all known on the order date:

| Input | Meaning |
|---|---|
| `supplier_late_rate` | The baseline above, as it was on the order date |
| `promised_days` | Days between order and promise |
| `quantity` | Ordered quantity |
| `log_value` | Logarithm of the order's value |

Random forests and gradient boosting are tried only if this simple model passes. They need more
data, not less, and are harder to explain.

**Test.** Walk forward: each order is predicted as on its own order date, and the model is trained
again every month on deliveries finished before that month. The first 20 deliveries only warm up.
A random split would let the model learn from the future.

**The model is accepted only if all four checks pass, for each client separately:**

| Check | Limit | Why |
|---|---|---|
| Enough predictions | 200, with 50 late | With fewer, the result is mostly chance |
| Better than the baseline | Brier score at least 5% lower | A smaller gain does not pay for a model |
| Not by chance | 95% bootstrap range of the gain above 0 | One lucky period is not evidence |
| Calibrated | Mean forecast within 5 points of the observed rate | "30%" must mean 30% |

The Brier score is the mean squared error of a probability; lower is better. Precision, recall and
F1 are reported for an alarm at 30%, but do not decide. Settings are not tuned.

## 3. Results

Lower Brier scores are better. The alarm is a forecast of 30% or more.

**Northstar**: 30 predictions, December 2024 to October 2026, 6 late.

| | Brier | Log loss | Alarms | Precision | Recall | F1 | Mean forecast (observed 20%) |
|---|---|---|---|---|---|---|---|
| Client's average | 0.169 | 0.524 | 7 | 0 | 0 | 0 | 28% |
| Supplier's last ten | 0.167 | 0.633 | 3 | 0.33 | 0.17 | 0.22 | 16% |
| **Baseline** | **0.159** | **0.491** | 3 | 0.33 | 0.17 | 0.22 | 22% |
| Model | 0.199 | 0.622 | 17 | 0.18 | 0.50 | 0.26 | 30% |

**BlueWake**: 29 predictions, October 2024 to June 2026, 5 late.

| | Brier | Log loss | Alarms | Precision | Recall | F1 | Mean forecast (observed 17%) |
|---|---|---|---|---|---|---|---|
| Client's average | 0.149 | 0.479 | 0 | none | 0 | 0 | 23% |
| Supplier's last ten | 0.144 | 0.444 | 8 | 0.38 | 0.60 | 0.46 | 21% |
| **Baseline** | 0.137 | 0.434 | 8 | 0.38 | 0.60 | 0.46 | 21% |
| Model | **0.122** | **0.388** | 5 | 0.40 | 0.40 | 0.40 | 19% |

| Check | Northstar | BlueWake |
|---|---|---|
| Enough predictions (200, with 50 late) | **No**: 30 and 6 | **No**: 29 and 5 |
| At least 5% better than the baseline | **No**: 24.7% worse | Yes: 10.7% better |
| Not by chance (95% range of the gain) | **No**: -78% to +6% | **No**: -27% to +39% |
| Calibrated within 5 points | **No**: 10 points off | Yes: 2 points off |
| **Accepted** | **No** | **No** |

Mean Absolute Error and Root Mean Squared Error fit predictions in days, so they do not apply to
this yes-or-no question. The Brier score is its squared error. Calibration by forecast group is in
[the report](../data/evaluation/delivery-model.json); with groups of 1 to 20 orders it only hints.

The baseline is modest too. It beats the plain average by 6% and 9%, and at this size that is
not proven either. Its value is that it is honest about its range, and costs nothing to keep.

### Can the rule say yes?

A rule that always refuses proves nothing. So it was run on simulated histories, 10 for each row:

| Deliveries | Pattern in the data | Accepted | Median gain |
|---|---|---|---|
| 50 | Yes | 0 of 10 | +22% |
| 400 | Yes | 10 of 10 | +18% |
| 1,200 | Yes | 10 of 10 | +20% |
| 50 | None | 0 of 10 | -13% |
| 400 | None | 0 of 10 | -4% |
| 1,200 | None | 0 of 10 | -2% |

It finds a pattern when there is one and enough history, and was not fooled when there is none.
The simulated pattern is strong and its numbers are invented, so 400 is **not** a promise for real
data. With 50 deliveries and no pattern, single gains went up to 8%, which is why BlueWake's 11%
means little.

## 4. In the ERP

| Request | Who | Answer |
|---|---|---|
| `GET /api/v1/rfqs/{rfq_id}/delivery-risk` | Client users, own client only | For each quotation: chance of being late, 90% range, source, version, records behind it, and why no model answered |
| `GET /api/v1/predictions/delivery-risk/monitoring` | The same | Which source answers and why, the error on recent deliveries, drift, reasons to train again |

An example, shortened:

```json
{
  "rfq_id": "RFQ-00082",
  "synthetic_history": true,
  "notice": "An estimate from earlier deliveries, not a fact. It does not change eligibility, scores, recommendations or approvals.",
  "quotations": [{
    "supplier_id": "SUP-002", "promised_days": 15,
    "late_probability": 0.171, "range_low": 0.073, "range_high": 0.351,
    "source": "BASELINE", "version": "late-rate-1",
    "why_baseline": "No model has been accepted.",
    "supplier_deliveries": 14, "supplier_late": 2
  }]
}
```

Unknown or foreign RFQ: 404. Supplier, or another client's user: 403.

**What was deliberately left out:**

- **Scores and recommendations do not use it.** The delivery score already uses the observed
  record. Adding an estimate made from the same record would count it twice.
- **No MCP tool and no change to the agent.** `procurement_history` already gives the agent the
  observed deliveries. A tool is worth adding once a model knows more than that. There is no
  second agent.
- **No screen.** An estimate without proven value should not take a buyer's attention.

**What protects the ERP:**

- No module that decides anything reads a prediction. A test checks this, and another shows that
  a model expecting every delivery late changes no score or rank.
- A model is saved as plain numbers in the client's own database. Nothing is unpickled, and
  scikit-learn is not in the production image. A test compares both calculations.
- The application's account can only read that table. An administrator activates a model with
  `train.ps1 --activate`, which repeats all four checks and refuses if one fails.

## 5. Monitoring

| What | How | Then |
|---|---|---|
| Error | Each recent delivery is judged by what was known when it was ordered | Shown beside the plain average |
| Model against baseline | On orders placed after the training, from 50 on | If the model is not better, the baseline answers **at once** |
| Inputs outside the training range, other currency, other features | At every prediction | The baseline answers, with the reason |
| Drift | Population stability index of promise, quantity and value | Above 0.2: listed as a reason to train again |
| Training again | Model did worse, 200 new deliveries, or drift | A person starts it. Nothing trains itself |

The index needs 100 deliveries on each side. With 25 against 25, chance alone passed 0.2 in 41% of
2,000 simulated comparisons, and with 100 in 2%.
So today it is empty instead of alarming.

**Assumptions.** Late means at least one day after the promise. A quotation's lead time counts from
today. The lines of an RFQ are added up to one quantity, although units may differ.

**Prediction date and versions.** Every answer has `predicted_on` and `version`. A model's version
ends with its training date. All activations and retirements stay in `procurement.prediction_model`.

## 6. Go or no-go

| Part | Decision | Reason |
|---|---|---|
| Trained model | **No-go** | It failed the rule for both clients. Keeping it would cost retraining and supervision for no proven gain |
| Baseline and its API | **Go**, as information only | No training, explainable in one sentence, says how sure it is |
| Training code and rule | Keep, unused | It refuses by itself until the data suffices |

**Look again when** a client has at least 250 real finished deliveries, 50 of them late.

**First step towards it:** record the arrival of each order in the ERP: date, accepted quantity,
and the reason for a delay. This is worth doing even if no model ever follows, because the
delivery score also depends on it.

## Run it

```powershell
.\scripts\train.ps1               # measures; writes data\evaluation\delivery-model.json
.\scripts\demo-predictions.ps1    # estimates, access, monitoring and the refusal
```

Both runs are reproducible: every random draw has a fixed seed.
