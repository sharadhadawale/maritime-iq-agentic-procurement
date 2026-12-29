# P1 acceptance results

This is the record from the end of P1. [STATUS.md](STATUS.md) has the current phase.

**Assessment: P1 is ready for review.** The journey from registration to an
acknowledged purchase order works for two isolated clients, without AI. Every
check that was run passes. The limitations below do not affect the demo, but
several block shared or production use.

| Phase | Scope | Status |
|---|---|---|
| P0 | Architecture, isolation, infrastructure, test data | Complete |
| P1 | Core ERP: onboarding, sync, procurement, accounting, vessels, portal | Complete; awaiting review |
| P2 | Document reading, OCR and review | Not started |
| P3 | Hybrid RAG, read-only MCP, one LangGraph agent, Claude | Not started |
| P4 | Evaluation, safety, cost and observability | Not started |
| P5 | Predictive ML (optional) | Not started |

## Results

Run on 29 December 2026: Windows 11, Docker 29.10.2, Python 3.13.17, Node.js 24.16.0.

| Check | Result |
|---|---|
| P1 workflow tests, against the real services | 30 passed |
| P0 regression tests, adapted to the P1 schema | 84 passed (18 of them against the real services) |
| Web app tests and production build | 13 passed; build passed |
| `validate.ps1`: health, outage, recovery, persistence, logs | 16 of 16 passed |
| `demo.ps1`: two-client journey through the API | Completed in 9.5 s |
| The same journey for Northstar through the web app, in headless Chrome | Completed, no browser errors |
| Upgrade from P0 data, then a repeated start | Worked; the repeat overwrote nothing |

## Required tests

All are in [`test_workflows.py`](../backend/tests/test_workflows.py).

| Required | Test |
|---|---|
| Successful registration and approval | `test_registration_is_approved_by_two_people_and_reaches_the_client` |
| Rejected registration | `test_rejected_registration_creates_no_supplier_for_the_client` |
| Renewal keeps the approved profile | `test_renewal_keeps_the_approved_profile_until_it_is_approved` |
| MongoDB-first Contact Card | `test_card_is_saved_in_mongodb_before_sql_has_a_supplier` |
| SQL supplier mapping | `test_each_client_has_its_own_card_and_sql_key_for_one_supplier` |
| Unverified financial data | `test_unverified_bank_details_never_become_a_payment_destination` |
| Cross-client denial | `test_another_clients_records_cannot_be_reached` |
| Duplicate events | `test_duplicate_events_have_one_effect` |
| Out-of-order events | `test_late_events_do_not_bring_back_old_data` |
| Accounting failure and retry | `test_accounting_failure_is_retried_without_repeating_procurement`, `test_lasting_accounting_failure_is_visible_and_can_be_replayed` |
| Worker interruption | `test_card_is_saved_in_mongodb_before_sql_has_a_supplier` stops the worker |
| Offline vessel delivery | `test_offline_vessel_gets_the_newest_card_when_it_returns` |
| Portal isolation | `test_portal_shows_a_supplier_only_its_own_business` |
| Full RFQ-to-order workflow | `test_full_rfq_to_order_workflow` |
| Expired and blacklisted suppliers | `test_expired_supplier_is_blocked_until_renewed`, `test_blacklisting_stops_every_later_step` |

## Real, simulated and mocked

| Part | Status |
|---|---|
| MongoDB, SQL Server, RabbitMQ, API, worker, web app | Real, in local containers |
| Retry, dead queue, replay, reconciliation, outage recovery | Real, tested against those services |
| Accounting failures in the tests | Injected into the handler; the SQL Server outage in `validate.ps1` is real |
| Expired certificates and quotations in the tests | Dates changed in the database to imitate time passing |
| Vessel link and the database on board | **Simulated** inside MongoDB, with an online switch |
| Banks, bank references, companies, people | Fictional |
| Payments | Not built. An approved account is only a record |
| Sign-in | Passwordless demo users; does not exist in `production` |
| Language model | Mock, and unused by the ERP |

## Problems found and fixed during P1

| Problem | Fix |
|---|---|
| Reconciliation said "in sync" before vessel deliveries were planned | Planning now has its own receipt |
| An abandoned registration blocked its company from registering again | Unused pending suppliers can be claimed by a new request |
| A renewed company name did not reach SQL Server | The profile version is tracked as well as the card version |
| MongoDB's slow-write log contained whole documents, including tax references | Slow-write logging is off, and `validate.ps1` checks the logs |
| The security policy blocked the web container's stylesheet | The Angular setting that needed inline code is off |
| Order numbers skipped about 50 after a SQL Server restart | Number caching is off |

## Unresolved limitations

Business rules:

- Verifiers see the typed details only. Supplier documents arrive in P2.
- SUP-006 stays blocked as a possible duplicate: there is no screen to clear it.
  Similar names on new requests are advice for the verifier.
- Orders cannot be cancelled, changed or part-delivered. A blacklisted supplier's
  issued order therefore stays issued.
- There are no taxes, invoices, currency conversion or budget limits.
- Dates such as quote deadlines use UTC.
- All approved suppliers' names, countries and categories are visible to every
  client in the subscription directory.

Technical:

- Delivery is at least once, not exactly once.
- Eligibility is read from MongoDB just before the SQL Server transaction. A
  blacklisting in that short gap would not stop that one step.
- A quotation that arrives after its RFQ is awarded shows as a failed event. It
  can be replayed if the order is later rejected.
- Reconciliation compares versions, not every field.
- Replaying an event does not remove its old copy from the `sync.dead` queue.
- The MongoDB audit records are protected by the application only. In SQL Server
  the application account cannot change or delete audit rows.
- Only one worker has been run at a time.
- With slow-write logging off, MongoDB performance problems need other tools.

Not done or not checked:

| Item | State |
|---|---|
| Real sign-in, trusted TLS certificates, secret storage | Not built |
| Deployment beyond this Windows computer | Not attempted |
| Continuous integration, separate RabbitMQ accounts | Not built |
| Backup and restore | Only container restarts were tested |
| Load, performance, vulnerability scans, screen-reader testing | Not run |

## Isolation checks kept from P0

| Attempt | Result |
|---|---|
| Client staff ask the API for the other client's data | 403 |
| Client staff open a supplier only the other client uses | 404, the same as one that does not exist |
| A supplier asks for a client it does not serve | 403 |
| Tenant headers without a token | 401 |
| Northstar's MongoDB account reads BlueWake or JCDS | Refused by MongoDB |
| Northstar's SQL login opens or queries BlueWake's database | Refused by SQL Server |
| An event names an unknown client | Moved to the dead queue |

## Test data

Two shipping companies, 4 vessels, 10 suppliers, 13 subscriptions, 11 requests,
100 earlier purchases and 30 PDF documents, 3 of them image-only.

| Case | Supplier |
|---|---|
| Eligible | SUP-001, SUP-002, SUP-003 |
| Certificate expired | SUP-004 |
| Blacklisted | SUP-005 |
| Possible duplicate of SUP-001 | SUP-006 |
| Missing information | SUP-007 |
| Finance unverified for Northstar only | SUP-008 |
| Awaiting verification | SUP-009 |
| Certificate missing | SUP-010 |

The files are in [`data`](../data). `python -m app.seed ..\data`, run from
`backend`, recreates them, and a test checks that they match.

To start again with only this data, run `docker compose down -v` and then
`docker compose up -d --wait`. This deletes everything you entered.
