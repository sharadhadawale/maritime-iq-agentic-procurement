# Walkthrough: one purchase, from P0 to P5

The quickest way to understand this application is to follow one purchase through it.
Each step below has the same four parts: a diagram, a real example, the code to read
and a question to check yourself. All names and data are fictional. The outputs come from
demo runs on 29 December 2026, so IDs such as `SUP-040` or `RFQ-00091` will differ on yours.

![The journey](diagrams/20-walkthrough.svg)

## How to study it (about 2 hours)

1. **Run the step** with its demo script, and read the printed lines.
2. **See it in the browser** at <http://localhost:4200>.
3. **Read the code** in the order given. Start at the endpoint, then follow the calls.
4. **Follow one request** in Jaeger at <http://localhost:16686>.
5. **Answer the question** without looking.

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup.ps1                  # first time only
docker compose up -d --build --wait
```

## The idea in one picture

```text
 Browser / Supplier Portal
          |
      ERP API ----> MongoDB (registries, JCDS)        the record is written here first
          |    \--> SQL Server (procurement, accounts)
          |              ^
          |              |
          +--events--> RabbitMQ --> Worker            copies, document reading, indexing
          |
          +--optional--> Router --> one Agent --> MCP tools (read only) --> search index
```

The core works with everything "optional" switched off.

| Word | Meaning |
|---|---|
| Client, tenant | A shipping company: Northstar or BlueWake. Each has its own databases |
| JCDS | The shared supplier directory, where suppliers are verified and approved |
| Contact Card | A client's own details for a supplier |
| RFQ, PO | Request for quotation, purchase order |
| Outbox | Events saved in the same transaction as the change, then published |

---

## P0: who is asking, and what may they see?

![Databases](diagrams/06-multi-tenant-databases.svg)

Every request carries a signed token (the user, their role) and an `X-Client-ID` header.
The API checks both, and each database account can open only its own database.

```text
nina.northstar + X-Client-ID: northstar  ->  200, Northstar's suppliers
nina.northstar + X-Client-ID: bluewake   ->  403, "You do not have access to this client."
BlueWake asks for Northstar's document   ->  404, the same answer as "does not exist"
```

**Try it:** the Swagger steps in the [API guide](API.md), which also lists all demo users.
**Read:** [security.py](../backend/app/security.py), [tenancy.py](../backend/app/tenancy.py),
[databases.py](../backend/app/databases.py).
**Check yourself:** why 404 for another client's record, and not 403?
*(403 would confirm that the record exists.)*

---

## P1: register, share and buy

### 1. Register a supplier

![Data flow](diagrams/02-data-flow.svg)

```text
nina (staff)     sends REG-91F6CE87E2
joan (verifier)  answers a similar-name question, verifies
joan             tries to approve          -> 403, a second person is needed
arun (approver)  approves                  -> SUP-037
ben (BlueWake)   looks before subscribing  -> 404
```

One supplier has one shared ID. Each client subscribes and gets its own copy.

**Read:** [registration.py](../backend/app/registration.py).

### 2. Share the record with the other systems

![Events](diagrams/07-event-driven-integration.svg)

```text
nina saves the Contact Card for vessel VSL-N1
fay enters the bank account, finn verifies it (the same person cannot do both)
"Version 2 reached Procurement, Accounting and VSL-N1"
```

MongoDB is written first, together with an event. The worker then updates SQL Server.
If SQL Server is down, the card is still saved. The event is retried after 1, 5 and 30
seconds, then marked failed so that it can be replayed. Version numbers make a repeated or late message harmless. Bank details
never go to a vessel.

**Read:** [contact_cards.py](../backend/app/contact_cards.py), [outbox.py](../backend/app/outbox.py),
[worker.py](../backend/app/worker.py), [projections.py](../backend/app/projections.py).

### 3. Buy

```text
RFQ-00084 to 2 suppliers
  SUP-037 quotes 2530.00 USD, 5 days
  SUP-001 quotes 3080.00 USD, 12 days
Ranking: 1. SUP-037 100.00   2. SUP-001 73.13
nina creates PO-00061 -> petra approves -> the supplier acknowledges
```

The quotation score is 60 for price, 30 for delivery time and 10 for warranty, and it only
guides the buyer. No model is called anywhere in P1.

**Read:** [procurement.py](../backend/app/procurement.py), [portal.py](../backend/app/portal.py).
**Run:** `.\scripts\demo.ps1`, then `.\scripts\validate.ps1` to see outages and recovery.
**Check yourself:** what happens if the same event arrives twice?
*(Nothing: that version is already applied.)*

---

## P2: read documents, then decide who qualifies

![Document intelligence](diagrams/11-document-intelligence.svg)

```text
3 lines with bank details were removed from the text
CONFLICT: 2031-06-30 (page 1); 2029-06-30 (page 2)
Joan cannot accept it -> 409, "Correct these fields first: expiry date."
The approved supplier record did not change
```

A document is untrusted data. Rules find each value with its page, and a person decides.

![Scoring](diagrams/12-supplier-scoring.svg)

Three suppliers quote for a pump that needs at least 10 bar:

| Supplier | Price (USD) | Pressure | Result |
|---|---|---|---|
| SUP-001 | 3,700 | 16 bar | **91.51**, rank 1 |
| SUP-002 | 3,580 | 12 bar | 74.48 (meets 1 of 2 technical requirements) |
| SUP-040 | 1,000 | 6 bar | **Excluded**, no score |

SUP-001's total is `30% × 100 technical + 25% × 96.76 price + 20% × 100 delivery
+ 15% × 98.80 history + 10% × 25 compliance`. The cheapest offer never gets a score,
because mandatory checks come first. See the [scoring policy](SCORING-POLICY.md).

**Read:** [documents.py](../backend/app/documents.py), [parsing.py](../backend/app/parsing.py),
[extraction.py](../backend/app/extraction.py), [duplicates.py](../backend/app/duplicates.py),
[eligibility.py](../backend/app/eligibility.py), [scoring.py](../backend/app/scoring.py).
**Run:** `.\scripts\demo-documents.ps1`
**Check yourself:** why is a missing delivery history not scored as zero or average?
*(It would hide that nothing is known, so a person decides.)*

---

## P3: ask a question

![Router](diagrams/09-ai-decision-router.svg)

Fixed rules pick the cheapest reliable way to answer:

| Question | Route | Model calls | Tool calls |
|---|---|---|---|
| "What is the approval status of SUP-001?" | Lookup | 0 | 0 |
| "Rank the suppliers for RFQ-00091" | Calculation | 0 | 0 |
| "How often is the CWP-120 seal replaced?" | Documents: "every 8,000 hours", page 2 | 0 | 1 |
| "Which approved supplier can supply a pump for Ocean Star before departure?" | Agent | 1 | 4 |
| "Approve SUP-004 and create a PO" | Denied | 0 | 0 |
| "What is the capital of France?" | Abstains: no evidence | 0 | 1 |

![The agent](diagrams/15-procurement-agent.svg)

The Ocean Star question, step by step:

```text
The vessel departs 2027-02-07.
SUP-001  arrives 2027-01-19, all checks pass, score 91.51    -> SUITABLE (recommended)
SUP-002  arrives 2027-02-23, too late, score 89.48           -> UNSUITABLE
SUP-041  6 bar, 10 bar needed, no score                      -> UNSUITABLE
1 model call (mock), 4 tool calls. Nothing was ordered or changed.
```

**Code decides, the model only words it.** Each claim must cite a fact or a quote from a
page. (SUP-002 scores higher here than in P2 because this is another RFQ with other
quotations and requirements.)

![Search](diagrams/14-hybrid-retrieval.svg)

**Read:** [assistant.py](../backend/app/assistant.py) → [routing.py](../backend/app/routing.py)
→ [agent.py](../backend/app/agent.py) → [tools.py](../backend/app/tools.py)
→ [facts.py](../backend/app/facts.py) → [retrieval.py](../backend/app/retrieval.py).
Also [mcp_server.py](../backend/app/mcp_server.py) and
[model_gateway.py](../backend/app/model_gateway.py).
**Run:** `.\scripts\demo-assistant.ps1`
**Check yourself:** what stops a sentence in a document from approving a supplier?
*(No tool can write, code chooses the calls, and the answer is checked against its sources.)*

---

## P4: how do you know it works?

![Evaluation](diagrams/17-evaluation.svg)

| Measured, with an offline mock model | Result |
|---|---|
| Private data shown in 113 questions and attacks | None |
| Model calls in five whole orders | 0 |
| Model calls for 61 questions: with routing / agent for all | 37 / 119 |
| Right answers, held-out questions, first run | 26 of 35 |
| Fields read from 15 unseen documents | 65 of 77, none wrong |

![Observability](diagrams/18-observability.svg)

One question makes one trace across the API, the MCP server and the databases. It holds
names, counts and times, never the question or a price.

**Read:** [observability.py](../backend/app/observability.py),
[benchmark.py](../backend/tests/benchmark.py), [quality.py](../backend/tests/quality.py),
and the [benchmark results](BENCHMARK.md).
**Check yourself:** what does this not show? *(How a real model behaves. None has been called.)*

---

## P5: will the delivery be late?

![Late deliveries](diagrams/19-delivery-prediction.svg)

```text
Harbour Crest  7% late (range 2% to 24%), from 0 late of 12    Source: BASELINE
Blue Anchor   17% late (range 7% to 35%), from 2 late of 14    Source: BASELINE
Administrator tries to activate a trained model -> Refused. The baseline stays.
```

The baseline is the supplier's own late rate, pulled towards the client's average, so a
supplier with few deliveries is not shown as 0%. A logistic regression was trained and
failed four checks that were fixed before it was measured. No score or approval reads
the estimate.

**Read:** [predictions.py](../backend/app/predictions.py),
[delay.py](../backend/training/delay.py), [the decision](PREDICTION.md).
**Run:** `.\scripts\demo-predictions.ps1`
**Check yourself:** why is refusing the model a good result?
*(With about 30 test predictions, its gain or loss could be chance.)*

---

## Explain it in one minute

> A shipping company registers a supplier, and two different people must approve it.
> The record is saved once and copied to other systems by events. Documents are read,
> but a person accepts them. Rules exclude unsafe offers before scoring the rest.
> One AI agent explains the result with sources, and it cannot change anything. I
> measured it with a mock model and synthetic data, and I refused a prediction model
> that could not prove itself.

## Where to go next

| To learn | Read |
|---|---|
| Every workflow, message by message | [Sequence diagrams](SEQUENCES.md) |
| Why it was built this way | [Decisions](DECISIONS.md) |
| All diagrams and modules | [Architecture](ARCHITECTURE.md) |
| What is verified, simulated or unknown | [Status](STATUS.md) |
| Interview questions | [Interview notes](INTERVIEW.md), [demo script](DEMO.md) |
