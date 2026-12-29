# P3 acceptance results

This is the record from the end of P3. [STATUS.md](STATUS.md) has the current phase.

The assistant answers from ERP records, fixed
calculations and accepted documents, with sources. The flagship Ocean Star question works
from start to end for a signed-in demo user. All checks pass. Every answer so far was
worded by the offline mock: the real Claude API has **not** been called.

| Phase | Scope | Status |
|---|---|---|
| P0 | Architecture, isolation, infrastructure, test data | Complete |
| P1 | Core ERP: onboarding, sync, procurement, accounting, vessels, portal | Complete ([results](P1-RESULTS.md)) |
| P2 | Documents, OCR, review, duplicates, eligibility and scoring | Complete ([results](P2-RESULTS.md)) |
| P3 | Hybrid RAG, read-only MCP, one LangGraph agent, model gateway | Complete and reviewed |
| P4 | Evaluation, safety, cost and observability | See [STATUS.md](STATUS.md) |
| P5 | Predictive ML (optional) | Not started |

## Results

Run on 29 December 2026: Windows 11, Docker 29.10.2, Python 3.13.17, Node.js 24.16.0.

| Check | Result |
|---|---|
| Assistant workflows, against the real services, with mock or scripted models | 24 passed |
| Index, search and MCP protocol, against the real services | 25 passed |
| P2 document workflows | 37 passed |
| P1 workflows | 30 passed |
| Unit and rule tests, with P0 and P3 regressions | 226 passed |
| **All backend tests** | **342 passed** |
| Web app tests and production build | 18 passed; build passed |
| `validate.ps1`: health, outages, recovery, MCP, assistant, logs | 22 of 22 passed |
| `demo-assistant.ps1`: P3 demonstration | Completed in 16.9 s |
| `demo-documents.ps1` and `demo.ps1`: P2 and P1 journeys | Completed in 24.9 s and 9.9 s |
| Assistant, sources, review and withdrawal in headless Chrome | Completed, with no browser errors |

## The flagship question

"Which approved supplier can supply a technically suitable marine water pump for the
vessel Ocean Star before departure?" The vessel departs on 7 February 2027.

| Supplier | Score | Arrives | Result |
|---|---|---|---|
| Harbour Crest (SUP-001) | 91.51 | 19 January | **Suitable**, and ranked first |
| Blue Anchor (SUP-002) | 89.48 | 23 February | Unsuitable: arrives after departure |
| Cheapest Pumps | None | 12 January | Excluded: 6 bar, where 10 is mandatory |

Fixed rules made these decisions before the mock worded them. The run used one mock model
call and four tool calls, and took about 2 seconds. It ends as "Pending" human review.
Nothing is approved or ordered. The full answer and its sources are in
[sample answers](SAMPLE-ANSWERS.md).

## Protocol, mock and real-provider tests

| Kind | What was run | What it proves |
|---|---|---|
| **Protocol** | The official MCP client connects over Streamable HTTP to a real MCP server: one started by the tests, and the container in `validate.ps1` | Discovery, typed calls, tokens and refusals work over the real protocol |
| **Mock provider** | The offline mock, and scripted model answers including hostile and invalid ones | The workflow, limits, checks and fallbacks work. It says nothing about how well a model writes |
| **Claude adapter** | The official Anthropic library against a local stand-in server | Requests have the intended form; invalid replies, retries and timeouts are handled |
| **Real provider** | **None** | Claude's answer quality, speed and cost are unknown |

Embeddings, both searches, PostgreSQL and the ERP services are real in these tests.
Companies, documents and delivery records are fictional, and the vessel link is simulated.

## Required tests

Rules are in [`test_assistant_rules.py`](../backend/tests/test_assistant_rules.py),
search and MCP in [`test_workflows_knowledge.py`](../backend/tests/test_workflows_knowledge.py),
and the assistant in [`test_workflows_assistant.py`](../backend/tests/test_workflows_assistant.py).

| Required | Test |
|---|---|
| Exact lookup with zero model calls | `test_simple_questions_use_no_model_and_no_agent` |
| Structured supplier scoring | `test_mcp_tools_return_typed_results`, `test_flagship_question_from_start_to_end` |
| Semantic, keyword and hybrid retrieval | `test_semantic_keyword_and_hybrid_search`, `test_fusion_prefers_a_passage_that_both_searches_found` |
| Tenant-scoped evidence access | `test_evidence_never_crosses_clients`, `test_database_accounts_cannot_open_the_other_index` |
| Revoked document access | `test_a_withdrawn_document_is_gone_at_once_with_its_stored_answers`, `test_a_supplier_the_client_no_longer_has_leaves_the_index` |
| MCP tool discovery and invocation | `test_mcp_discovery_shows_eight_read_only_tools`, `test_mcp_tools_return_typed_results` |
| Invalid tool arguments | `test_mcp_refuses_invalid_and_foreign_requests`, `test_a_planned_call_keeps_only_known_numbers_and_real_arguments` |
| Restricted tool requests | `test_mcp_needs_a_token_made_for_it`, `test_a_model_may_choose_tools_only_from_the_list_and_within_the_limit` |
| Prompt injection | `test_instructions_inside_a_document_do_nothing`, `test_a_model_that_obeys_an_attacker_is_overruled` |
| Citation validation | `test_a_claim_needs_a_real_source`, `test_unsupported_statements_are_removed` |
| Missing evidence and abstention | `test_no_evidence_means_no_answer`, `test_without_a_departure_or_an_rfq_the_assistant_says_so` |
| Model provider outage | `test_provider_outage_falls_back_to_rules` |
| Model and tool budgets | `test_the_budget_counts_and_stops`, `test_a_model_that_never_gets_better_is_stopped_after_two_calls`, `test_daily_cost_limit_stops_paid_calls` |
| Complete flagship scenario | `test_flagship_question_from_start_to_end` |

## Problems found and fixed during P3

| Problem | Fix |
|---|---|
| A question about one pump could be answered from the almost identical manual of another | Papers about other products are left out; covered by a test |
| A supplier contact's email address reached the evidence | Contact details are removed before indexing and again when a page is read |
| An exact certificate number was not always first in the results | Exact document numbers come first |
| Answers stored before a rule change were used again | The rule version is part of the storage key |

## Unresolved limitations

Answers:

- The mock picks and joins sentences by fixed rules. It can add a related but unneeded
  sentence, and it cannot judge whether a passage really answers the question.
- Questions are sorted by English wording rules. Unusual wording can take the wrong
  route or get no answer.
- Each question stands alone. The assistant does not remember the previous one.
- Injection filters recognise known patterns only. The main protection is that the
  tools only read, and that rules check every claim, score and recommendation.
- Confirming an answer records a person's view. It does not approve anything.

Search:

- The [retrieval evaluation](RETRIEVAL-EVALUATION.md) has 30 questions about 18 files,
  all written for this project. One of six unanswerable questions passed the
  similarity limit.
- Only accepted documents are indexed, and only English was tested.

Operation:

- Delivery dates are the supplier's promise, counted from an order placed today.
- Departure dates are typed in by hand.
- Model costs are estimates from listed prices, not invoices.
- MCP tokens come from the demo sign-in. Real sign-in, deployment, backup, load tests
  and vulnerability scans are not done.

The [P1](P1-RESULTS.md#unresolved-limitations) and
[P2](P2-RESULTS.md#unresolved-limitations) limitations still apply, except that
developers can now see a cost estimate for model use.

## Test data

[`data/knowledge-documents`](../data/knowledge-documents) has the manuals and
certificates added for search. [`data/assistant-answers.json`](../data/assistant-answers.json)
has answers saved from a real run with the mock. Everything is fictional.
