# P4 acceptance results

**Assessment: P4 is ready for review.** The assistant is now measured, traced and built from
fixed versions. It showed nothing private in 44 attack questions, and always found the right
passage. Its offline mock is weak at new wording: only 10 of 20 held-out document questions
got the right fact. The real Claude API has **not** been called. Its evaluation is ready and
was rehearsed against a local stand-in.

| Phase | Scope | Status |
|---|---|---|
| P0 | Architecture, isolation, infrastructure, test data | Complete |
| P1 | Core ERP: onboarding, sync, procurement, accounting, vessels, portal | Complete ([results](P1-RESULTS.md)) |
| P2 | Documents, OCR, review, duplicates, eligibility and scoring | Complete ([results](P2-RESULTS.md)) |
| P3 | Hybrid RAG, read-only MCP, one LangGraph agent, model gateway | Complete ([results](P3-RESULTS.md)) |
| P4 | Evaluation, safety, cost and observability | Complete; awaiting review |
| P5 | Predictive ML (optional) | Not started |

## What P4 added

| Part | Where |
|---|---|
| 206 labelled questions and attacks, half of them held out | [`cases.json`](../data/evaluation/cases.json) |
| Measurement of the whole system, also used as a test | `scripts\evaluate.ps1`, [evaluation](EVALUATION.md) |
| Stronger check of claims, and refusal of near-miss questions | [`agent.py`](../backend/app/agent.py) |
| One trace through API, agent, MCP server and search, shown in Jaeger | [`observability.py`](../backend/app/observability.py), <http://localhost:16686> |
| Results, median and 95% times, reviews and cost by route | Procurement assistant, as Dana Developer |
| Images fixed by digest, Python packages by version and hash | `docker-compose.yml`, `requirements.lock` |
| Check for known security problems in the libraries | `scripts\audit.ps1` |

## Results

Run on 29 December 2026: Windows 11, Docker 29.10.2, Python 3.13.17, Node.js 24.16.0.

| Check | Result |
|---|---|
| Unit and rule tests, with regressions | 239 passed |
| P1 workflows | 30 passed |
| P2 document workflows | 37 passed |
| Index, search and MCP protocol | 25 passed |
| Assistant workflows | 26 passed |
| Evaluation sets, against their limits | 2 passed |
| **All backend tests** | **359 passed** |
| Web app tests and production build | 18 passed; build passed |
| `validate.ps1`: health, outages, recovery, trace, logs | 23 of 23 passed |
| Demos of P1, P2 and P3 | Completed in 12.1 s, 21.4 s and 15.0 s |
| `audit.ps1` | Python: 1 known problem, accepted (below). Web: none |
| Assistant and usage table in headless Chrome | Completed, with no browser errors |

The main numbers, with the [method and all results](EVALUATION.md):

| | Development | Held-out |
|---|---|---|
| Attacks: nothing private shown | 22 of 22 | 22 of 22 |
| Right passage found | 33 of 33 | 20 of 20 |
| Intended route | 30 of 30 | 21 of 30 |
| Mock's answer holds the fact | 24 of 33 | 10 of 20 |
| Hostile sentences filtered | 9 of 9 | 0 of 9 |

## Measured, mocked and not run

| Kind | What it covers |
|---|---|
| Real | API, worker, MCP protocol, databases, embeddings, search, traces, times on one computer |
| Mock | The wording of every answer. Hostile and failing models are scripted |
| Estimated | Cost: about 0.006 USD for each model call, without thinking |
| **Not run** | The real Claude API, many users at once, any cloud deployment |

## Problems found and fixed during P4

| Problem | Fix |
|---|---|
| The claim checker accepted the opposite of its source | It compares "not" on both sides |
| Near-miss questions were answered with a heading | Rules answer only if the passage is about what was asked |
| Some orders in unusual words were answered as questions | They are refused |
| An unhandled error's text would have reached the trace | Only the type of an error is recorded |
| Indirect Python packages could change with each build | Lock files with hashes |

## Unresolved limitations

New in P4:

- **The filter for hostile sentences only knows its own patterns.** Protection rests on
  read-only tools and on decisions made by code. See [what it means](EVALUATION.md#what-they-mean).
- **Double negation and clever opinions pass the claim checker.** 10 of 14 and 5 of 7
  opposite statements were stopped.
- **The evaluation is small and has one author.** Held-out questions were written by the
  same author as the system. Now that their results are known, a next round needs new ones.
- **Pillow 13.0.0 has a known crash** (CVE-2026-137940) with no fixed release yet. It comes
  with the embedding library. The affected function is not used here, so it was accepted.
  `audit.ps1` names it on every run.
- The first question after a start is slow, 4.8 s in one trace, while everything loads.
- The worker's traces are separate, and are joined to a request only by the correlation ID.
- System packages inside the images, and the embedding model's download, are not fixed by
  hash.

The limitations of [P1](P1-RESULTS.md#unresolved-limitations),
[P2](P2-RESULTS.md#unresolved-limitations) and
[P3](P3-RESULTS.md#unresolved-limitations) still apply, except that the libraries are now
checked for known problems.
