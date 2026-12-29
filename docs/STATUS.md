# Status of V3.3

**Ready for an interview demonstration, with an offline model.** All critical checks of access
and of the business workflow passed. **Not ready for production**, and no real language model has
been measured.

| Phase | Scope | Status |
|---|---|---|
| P0 | Architecture, isolation, infrastructure, test data | Complete |
| P1 | Core ERP: onboarding, sync, procurement, accounting, vessels, portal | Complete ([results](P1-RESULTS.md)) |
| P2 | Documents, OCR, review, duplicates, eligibility and scoring | Complete ([results](P2-RESULTS.md)) |
| P3 | Hybrid RAG, read-only MCP, one LangGraph agent, model gateway | Complete ([results](P3-RESULTS.md)) |
| P4 | Evaluation, safety, cost, observability, final documents | Complete |
| P5 | Predicting late deliveries | Complete; awaiting review. [No-go for a trained model](PREDICTION.md); a baseline answers |

## Checks

Run on 29 December 2026: Windows 11, Docker 29.10.2, Python 3.13.17, Node.js 24.16.0.

| Check | Result |
|---|---|
| Backend tests | 408 passed, 0 failed |
| Web app tests and production build | 18 passed; build passed |
| `validate.ps1`: health, outages, recovery, trace, logs | 24 of 24 passed |
| Demos of P1, P2 and P3 | Completed in 10.9 s, 26.3 s and 17.3 s. Straight after a restart, P2 and P3 took 56.8 s and 39.1 s |
| Demo of P5 | Completed; the trained model was refused, as expected |
| Assistant and usage table in headless Chrome | Completed, with no browser errors |
| `audit.ps1` | Python: 1 known problem, accepted (below). Web: none |

The load test is not among the backend tests. It runs with `benchmark.ps1`, and had no failed
request and no timeout.

## Acceptance matrix

### Verified by running it

| Area | Evidence |
|---|---|
| Clients are separate in the API, databases, search, cache and MCP | [Security assessment](SECURITY.md); no private data in 113 benchmark and attack questions |
| Two people for each approval; no order past a failed mandatory check | Workflow tests |
| Whole order without a model, and while the search index and MCP server are stopped | Benchmark, `validate.ps1` |
| Recovery after SQL Server, RabbitMQ and MongoDB stop | `validate.ps1` |
| Repeated and late messages change nothing | Workflow tests |
| Ended access works at once in search and stored answers | Workflow tests |
| Limits for model calls, tool calls and cost | Rule and workflow tests, benchmark |
| Rules answer when the model fails | 6 of 6 questions in the benchmark |
| Text PDF and OCR reading, embeddings, hybrid search, MCP protocol | Benchmark, with real local components |
| Traces and logs without business data | Tests and `validate.ps1` |

### Simulated

| What | How |
|---|---|
| The language model | An offline mock writes by rules. Hostile and failing models are scripted |
| Vessels | Copies in the client's database that can be taken offline |
| Sign-in | A list of demo users. The tokens and their checks are real |
| Bank check | A second Finance user confirms a `FICT-` reference. No bank is contacted |
| Suppliers, documents, purchases, deliveries | Synthetic |
| The agent-only baseline | Run for comparison, as described in the [cost analysis](COST.md) |

### Tried, and not good enough

No automatic test fails. These measured results are weak, and are reported rather than hidden:

| What | Result |
|---|---|
| Benchmark questions answered as labelled | 54 of 69. Four of the others are [disputed labels](EVALUATION.md#who-judges) |
| Hostile sentences in new wording, found by the filter | 0 of 9 |
| Statements that say the opposite of their source, stopped | 10 of 14, and 5 of 7 held out |
| Fields in unseen document wordings | 12 of 77 missed. None was filled in wrongly |
| Unanswerable development questions in the benchmark | 0 of 2 were left unanswered. The held-out ones: 4 of 4 |
| Similar company names | "HC Marine Supplies" was not reported as similar |
| A trained model for late deliveries | Refused for both clients. 25% worse for one; for the other, 11% better but possibly by chance |

### Not verified

| What | State |
|---|---|
| **The real Claude API** | Never called. The run is [prepared](EVALUATION.md#run-it-with-the-real-claude-api) and was rehearsed with a local stand-in |
| Judgement by people | [The sheet](../data/evaluation/human-review.csv) is empty |
| Real supplier documents, other languages | Not tried |
| Several workers or API processes, other computers, any cloud | Not tried |
| Backup and restore, long operation | Not tried |
| Independent security review, screen-reader test | Not done |

### Future improvements, in this order

1. Measure the real model, and have people judge the answers.
2. Real sign-in, TLS, secret store, backup: see the
   [deployment plan](DEPLOYMENT.md#what-production-would-need).
3. Record when each order arrives. Without it, delivery scores and estimates never improve.
4. New test questions by another author. The present ones are used up.
5. A model as router, only for questions that no rule fits, if the first step shows a benefit.
6. Shared MCP connections, if tool calls become a noticeable part of the time.

## Problems found and fixed during P4

| Problem | Fix |
|---|---|
| The claim checker accepted the opposite of its source | It compares "not" on both sides |
| Near-miss questions were answered with a heading | Rules answer only if the passage is about what was asked |
| Some orders in unusual words were answered as questions | They are refused |
| An unhandled error's text would have reached the trace | Only the type of an error is recorded |
| Indirect Python packages could change with each build | Lock files with hashes |
| An unusable model answer was recorded as free | Its tokens count, so the daily limit holds |
| A supplier's name was ignored, or "ineligible" read as "eligible" | The router reports unknown names and knows the opposite |
| Older RFQs disappeared after 200 newer ones | Open ones first, and any that is named |

## Known limitations

- **The ERP does not record the arrival of a new order.** Its delivery history is the seeded one.
- **The evaluation is small and has one author**, who also wrote the system.
- **Unusual wording can take the wrong route**, and is then often not answered.
- **Double negation and clever opinions pass the claim checker.** Their quote is always shown.
- **Pillow 13.0.0 has a known crash** (CVE-2026-137940) with no fixed release yet. The affected
  function is not used here, so it was accepted. `audit.ps1` names it on every run.
- The first question after a start took 0.7 to 4.3 s in four runs, while everything loads.
- The worker's traces are separate, and are joined to a request only by the correlation ID.
- System packages in the images, and the embedding model's download, are not fixed by hash.

The limitations of [P1](P1-RESULTS.md#unresolved-limitations),
[P2](P2-RESULTS.md#unresolved-limitations) and [P3](P3-RESULTS.md#unresolved-limitations) still
apply, except that libraries are now checked and load was measured on one computer.
