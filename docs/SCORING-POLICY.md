# Supplier scoring policy 2026.1

The weights and limits are in
[`scoring-2026.1.json`](../backend/app/policies/scoring-2026.1.json). The formulas
are in [`scoring.py`](../backend/app/scoring.py). They use exact decimals, no
random values and no language model, so the same evidence always gives the same
result.

![Scoring: input, process, output](diagrams/12-supplier-scoring.svg)

## Step 1: eligibility

These checks come before any score. One failure excludes the supplier: it gets no
score, no rank, and its price does not affect the others.

| Check | Passes when |
|---|---|
| Approved supplier | JCDS approved it |
| Registration valid | The registry's details are complete and its certificate date has not passed |
| Not blacklisted | JCDS has not blacklisted it |
| Not a duplicate | No open or confirmed duplicate question |
| Required certificates | Accepted, in-date documents cover each mandatory certificate |
| Technical requirements | Accepted documents show that each mandatory requirement is met |
| Vessel assigned | This client assigned the supplier to the RFQ's vessel |
| Procurement ready | There is a Contact Card, Finance verified the bank details, and there is a quotation that has not expired |

If nothing shows whether a mandatory requirement is met, the supplier is neither
passed nor failed. It goes to a person as `HUMAN_REVIEW`, without a total.

Orders repeat the mandatory check, so a low price cannot get around it.

## Step 2: five components, each 0 to 100

| Component | Weight | Formula (x 100) | Evidence |
|---|---|---|---|
| Technical | 30 | technical requirements met / all technical requirements | Documented |
| Price | 25 | lowest comparable eligible total / this total | Quoted |
| Delivery | 20 | deliveries on or before the promised date / deliveries | Observed |
| Historical performance | 15 | items accepted / items ordered | Observed |
| Additional compliance | 10 | kinds of evidence held / 4 | Documented |

- **Technical** counts mandatory and desirable requirements. A value is compared
  only when its unit is the same as in the RFQ.
- **Price** is compared only when the currency, items, quantities, units and
  delivery terms match, and the document agrees with the Supplier Portal. Nothing
  is converted.
- **Delivery and history** use the latest 20 finished deliveries to this client,
  and need at least 3.
- **Compliance** counts a quality management certificate, an environmental
  management certificate, product liability insurance and the evaluation
  questionnaire. Each must be accepted and in date.

Each component is rounded half up to two decimals.

## Step 3: total

```text
total = (30 x technical + 25 x price + 20 x delivery + 15 x history + 10 x compliance) / 100
```

If a component has no data, there is **no total**. The missing parts are named.
`on_missing_data` in the policy decides the status: `HUMAN_REVIEW` (used now) or
`INCOMPLETE`. A missing value is never replaced by zero, an average or a guess.

## Worked example

This comes from a run of `demo-documents.ps1`. The full answer is in
[`evaluation.json`](../data/extracted/evaluation.json).

| | SUP-001 | SUP-002 | New supplier |
|---|---|---|---|
| Maximum pressure, mandatory, at least 10 bar | 16 | 12 | **6** |
| Flow rate, desirable, at least 120 m3/h | 120 | 110 | 120 |
| Total price, USD | 3,700 | 3,580 | 1,000 |
| Technical | 2/2 = 100.00 | 1/2 = 50.00 | |
| Price | 3580/3700 = 96.76 | 3580/3580 = 100.00 | |
| Delivery | 12/12 = 100.00 | 12/14 = 85.71 | |
| History | 82/83 = 98.80 | 89/90 = 98.89 | |
| Compliance | 1/4 = 25.00 | 1/4 = 25.00 | |
| **Total** | **91.51** | **74.48** | **None: excluded** |

## Observed, not predicted

Delivery and history are calculated from recorded deliveries. A supplier's
promised delivery time and warranty are shown beside the score and never scored.
Nothing is predicted in P2.

The recorded deliveries are **synthetic**. They show that the calculation works,
and say nothing about a real supplier.

## Changing the policy

Copy the JSON file under a new version, change it, and set
`ERP_SCORING_POLICY_FILE`. The five weights must add up to 100. Saved evaluations
keep the version they used, and the application account cannot change them.

This score is separate from the simple quotation ranking on the RFQ screen, which
P1 introduced and which uses price, delivery promise and warranty only.
