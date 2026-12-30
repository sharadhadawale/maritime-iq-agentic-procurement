# Module by module, with the same pump story

Read the [walkthrough](WALKTHROUGH.md) first. This page opens up each module and then shows
exactly where the **agent**, **MCP** and **RAG** are.

![Modules](diagrams/21-modules.svg)

**The story again:** Northstar's ship Ocean Star needs 2 water pumps. Harbour (SUP-001),
Anchor (SUP-002) and Cheapo (SUP-041, a new supplier) offer them.

| Module | Who uses it | Screen in the web app |
|---|---|---|
| [1. Company Registry, client side](#1-company-registry-client-side) | Northstar staff | Company Registry, Register supplier |
| [2. Company Registry, JCDS side](#2-company-registry-jcds-side) | JCDS verifier and approver | Supplier approval, Duplicate suppliers |
| [3. Contact Card, client side](#3-contact-card-client-side) | Staff and Finance | Contact Card |
| [4. Documents and scoring](#4-documents-and-scoring) | Staff and reviewers | Documents, Document review, Supplier evaluation |
| [5. Procurement](#5-procurement) | Buyer and order approver | RFQs and quotations, Purchase orders |
| [6. Accounting](#6-accounting) | Two Finance users | Accounting |
| [7. Supplier Portal](#7-supplier-portal) | Suppliers | Supplier Portal |
| [8. Vessels and synchronisation](#8-vessels-and-synchronisation) | Staff | Vessels, Synchronisation |
| [Agent](#the-agent-where-it-works), [MCP](#mcp-how-it-is-implemented), [RAG](#rag-how-it-is-implemented) | Client users | Procurement assistant |

**JCDS** is the shared supplier directory that both shipping companies trust.

---

## 1. Company Registry, client side

**Job:** Northstar's own list of the suppliers it works with, and requests for new ones.

```text
Nina fills "Register supplier" for Cheapo -> DRAFT -> Submit -> SUBMITTED -> sent to JCDS
```

| | |
|---|---|
| Code | [registration.py](../backend/app/registration.py), [suppliers.py](../backend/app/suppliers.py) |
| Stored in | MongoDB, Northstar's own registry database |
| Main calls | `POST /registration-requests`, `.../submit`, `GET /suppliers` |
| Rule | BlueWake cannot see Northstar's requests or suppliers |

## 2. Company Registry, JCDS side

**Job:** check that a supplier is real, once, for everybody.

```text
SUBMITTED --Joan verifies--> VERIFIED --Arun approves--> APPROVED, ID SUP-041
                  (Joan cannot also approve)
```

| | |
|---|---|
| Code | [registration.py](../backend/app/registration.py), [duplicates.py](../backend/app/duplicates.py) |
| Stored in | MongoDB `jcds` database, shared, and filtered by client on every query |
| Main calls | `POST /jcds/registration-requests/{id}/decision`, `.../suppliers/{id}/blacklist` |
| Also | Warns when a name looks like an existing supplier. It never merges them |

## 3. Contact Card, client side

**Job:** what *Northstar* knows about Cheapo: who to call, which ships it serves, its bank details.

```text
Nina saves the card (ship) -> Fay enters the bank account -> the card is version 2
                           -> an event tells Procurement, Accounting and the ship
```

| | |
|---|---|
| Code | [contact_cards.py](../backend/app/contact_cards.py) |
| Stored in | MongoDB, Northstar's registry: card, history and event in one transaction |
| Main calls | `PUT /suppliers/{id}/contact-card` (staff), `PUT /suppliers/{id}/finance` (Finance) |
| Rule | Saving an old version is refused (409), so two people cannot overwrite each other |

## 4. Documents and scoring

**Job:** read the three quotation PDFs, throw out the unsafe one, mark the others.

```text
upload -> worker reads it -> DRAFT fields -> Petra ACCEPTS -> eligibility -> scores
Cheapo: "6 bar" (page 2) -> OUT.   Harbour 91.51.   Anchor 89.48.
```

| | |
|---|---|
| Code | [documents.py](../backend/app/documents.py), [parsing.py](../backend/app/parsing.py), [extraction.py](../backend/app/extraction.py), [eligibility.py](../backend/app/eligibility.py), [scoring.py](../backend/app/scoring.py) |
| Stored in | Files and fields in Northstar's MongoDB; saved evaluations in SQL Server |
| Main calls | `POST /documents`, `POST /documents/{id}/review`, `GET /rfqs/{id}/comparison` |

## 5. Procurement

**Job:** ask for prices, record the answers, order.

```text
RFQ-00091: 2 pumps, DAP, budget 5,000, pressure >= 10 bar, flow >= 110 m3/h
  -> 3 suppliers invited -> quotations -> purchase order -> a second person approves
(In this story nothing is ordered yet: a person must decide first.)
```

| | |
|---|---|
| Code | [procurement.py](../backend/app/procurement.py) |
| Stored in | SQL Server, `procurement` tables: `rfq`, `quotation`, `purchase_order`, `supplier_master` |
| Main calls | `POST /rfqs`, `POST /purchase-orders`, `POST /purchase-orders/{id}/decision` |
| Rule | The buyer cannot approve their own order. Eligibility is checked again at approval |

## 6. Accounting

**Job:** make sure money goes to the right bank account.

```text
Fay enters Cheapo's account -> Finn (another person) verifies -> account ending BF0A is linked
```

| | |
|---|---|
| Code | [accounting.py](../backend/app/accounting.py) |
| Stored in | SQL Server, `accounting` tables: `bank_account`, `supplier_payment_account` |
| Main calls | `GET /accounting/accounts`, `POST /accounting/accounts/{id}/decision` |
| Rule | Only Finance sees the accounts. The AI never does. No payment is made |

## 7. Supplier Portal

**Job:** the supplier's own window. It sees only its own requests and orders.

```text
Harbour signs in -> sees Northstar's RFQ (without the 5,000 budget) -> quotes -> later acknowledges
```

| | |
|---|---|
| Code | [portal.py](../backend/app/portal.py) |
| Stored in | MongoDB `jcds`: `portal_rfqs`, `portal_orders`, `portal_transactions` |
| Main calls | `GET /portal/rfqs`, `POST /portal/rfqs/{client}/{rfq}/quotation` |
| Note | In this story the offers were uploaded as PDFs, not typed into the portal |

## 8. Vessels and synchronisation

**Job:** carry the Contact Card to other systems and show what is missing.

```text
card saved -> RabbitMQ -> worker -> Procurement, then Accounting -> then the ship (no bank data)
```

| | |
|---|---|
| Code | [worker.py](../backend/app/worker.py), [projections.py](../backend/app/projections.py), [vessels.py](../backend/app/vessels.py), [synchronisation.py](../backend/app/synchronisation.py) |
| Rule | A failed copy is retried, then shown as failed and can be replayed |
| Honest note | The ship link is simulated |

---

## The agent: where it works

It works in **one place only**: behind the **Procurement assistant** screen. Modules 1 to 8
work without it.

```text
Screen -> POST /assistant/questions -> assistant.py -> routing.py
                                                        |
        refuse / look up / calculate  <-- simple --------+-------- hard --> agent.py (LangGraph)
```

For the pump question, these are the real steps and tool calls of a saved run:

| Step (function in `agent.py`) | What happens for the pump |
|---|---|
| `authorize` | May this user read Northstar's data? |
| `classify_intent` | It is a **recommendation** question |
| `select_tools` | A fixed plan of 4 tools |
| `retrieve_evidence` | 1 `eligible_supplier_list` 2 `supplier_score` 3 `quote_lookup` 4 `search_evidence` |
| `validate_completeness` | Rules decide: Harbour suitable, Anchor too late, Cheapo too weak |
| `generate` | The model (mock) writes the sentences |
| `validate_citations` | Each sentence is compared with its source. One repair is allowed |
| `finish` or `abstain` | Answer, or "not enough evidence" |

Limits, counted in code: **2 model calls, 4 tool calls**, 120 seconds. The agent has no tool
that can write. It is one agent, not several.

---

## MCP: how it is implemented

**In simple words:** MCP is a standard socket, like a USB port, through which an AI helper asks
for information. Here the socket only gives information out.

```text
 agent.py                          mcp_server.py (port 8100)          tools.py
    |  "supplier_score RFQ-00091"       |                               |
    |  + short-lived token of the user  |                               |
    |---------------------------------->| is the token ours and valid?  |
    |                                   | unknown argument? refuse      |
    |                                   |------------------------------>| role? client? limit?
    |                                   |                               | read the modules
    |<----------------------------------|<------------------------------| typed result
```

| Part | How it is built |
|---|---|
| Server | [mcp_server.py](../backend/app/mcp_server.py): official Python MCP SDK, Streamable HTTP at `/mcp`, its own container |
| Client | `mcp_caller()` in [agent.py](../backend/app/agent.py) |
| Tools | [tools.py](../backend/app/tools.py): one list, `TOOLS`, with typed input and output for each |
| Sign-in | A token from `POST /mcp-token`, for one user and one client |

The eight tools, and which module each one reads:

| Tool | Reads |
|---|---|
| `supplier_lookup` | Registry |
| `eligible_supplier_list` | Registry, documents, accounting status (not account numbers) |
| `supplier_score` | Documents and scoring |
| `quote_lookup` | Procurement and documents |
| `procurement_history` | Procurement |
| `search_evidence` | RAG index |
| `fetch_evidence` | One accepted page |
| `vessel_supplier_assignment_lookup` | Vessels |

**Why it is safe:** there is no `client` argument (the token decides), no tool takes SQL, none
writes, and no result has a field for bank, tax or contact details.
Try it from another program with the [MCP guide](MCP.md).

---

## RAG: how it is implemented

**In simple words:** before answering, the helper looks in the library and reads the right page,
instead of answering from memory. RAG means "retrieval-augmented generation".

### Part A: filling the library (once for each accepted document)

```text
pump manual accepted -> event -> worker
   1 remove bank and contact lines
   2 cut into passages (up to 300 tokens, never across a page, 50 overlap)
   3 turn each passage into 384 numbers  (model bge-small, on this computer)
   4 save in PostgreSQL with pgvector: one database for each client
```

| Code | [indexing.py](../backend/app/indexing.py), [chunking.py](../backend/app/chunking.py), [embeddings.py](../backend/app/embeddings.py) |
|---|---|

Only **accepted** documents go in. A withdrawn one is never searched.

### Part B: finding the right page (for each question)

```text
question
  -> which documents may this user read now?   (21 for the pump question)
  -> search by MEANING (vectors)   top 10
  -> search by WORDS  (keywords)   top 10
  -> join the two lists
  -> drop weak (similarity below 0.55), repeats, and too much text
  -> at most 5 passages, each with document and page
```

Joining uses **reciprocal rank fusion**: only the position in each list counts, and word
matches count 1.5 times.

```text
score = 1 / (60 + position by meaning)  +  1.5 / (60 + position by words)

Example: 1st by meaning and 2nd by words = 1/61 + 1.5/62 = 0.0406
```

In the saved pump run, 438 tokens of passages reached the answer. An example of what comes
back: *"Flow rate: 115 m3/h"* from `bap-115-manual.pdf`, page 1.

| Code | [retrieval.py](../backend/app/retrieval.py) |
|---|---|
| Why both searches | Meaning finds "how often to change the seal"; words find exact codes such as `FICT-MTA-7120` |
| Why no reranker | Tried: nothing more was found, and it was 0.8 s slower |

**RAG does not choose the supplier.** It brings proof. The rules of module 4 choose.

---

## How one question touches everything

```text
Dana asks -> Router -> Agent -> MCP tools --+--> Registry        (approved?)
                                            +--> Documents/score (6 bar? 91.51?)
                                            +--> Procurement     (prices, days)
                                            +--> RAG             (page proof)
          -> rules decide -> model words it -> checked -> answer -> a PERSON orders
```
