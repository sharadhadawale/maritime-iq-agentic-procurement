# P5: predicting late deliveries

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
