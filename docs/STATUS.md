# P0 readiness and implementation status

**Assessment: P0 is ready for review.** Every check that was run passes. The
unverified items below do not block P1 development, but they do block any shared
or production use.

## Phases

| Phase | Scope | Status |
|---|---|---|
| P0 | Architecture, isolation, infrastructure, test data | Complete; awaiting review |
| P1 | Core ERP: onboarding, sync, procurement, accounting, vessels, portal | Not started |
| P2 | Document reading, OCR and review | Not started |
| P3 | Hybrid RAG, read-only MCP, one LangGraph agent, Claude | Not started |
| P4 | Evaluation, safety, cost and observability | Not started |
| P5 | Predictive ML (optional) | Not started |

## Passed checks

Run on 29 December 2026: Windows 11, Docker 29.10.2, Python 3.13.17, Node.js 24.16.0.

| Check | Result |
|---|---|
| Backend tests without services | 66 passed |
| Backend tests against the real services | 18 passed |
| Frontend tests and production build | 7 passed; build passed |
| `validate.ps1`: health, outage, recovery, persistence, secrets | 12 of 12 passed |
| Web app in headless Chrome against the containers | Worked, no page exceptions |
| V3.1 baseline, run separately | 7 passed; see the [assessment](P0-ASSESSMENT.md) |

### Infrastructure validation

| Service | Verified natively |
|---|---|
| ERP API | Runs as a non-root container; signs in to every store; recovers after an outage without a restart |
| JCDS (logical) | Its own MongoDB database and account; every read filtered by client or supplier |
| Client Company Registry | One MongoDB database and account per client |
| MongoDB 8.0 replica set | Accounts required; a transaction rolls back; data survives a restart |
| SQL Server 2022 | One database and login per client; foreign keys enforced; data survives a restart |
| RabbitMQ 4 | Durable queues; confirmed publishing; recovers after an outage |
| Sync worker | Retry, dead queue and duplicate handling; reconnects by itself |
| PostgreSQL 17 with pgvector | Starts with the `ai` profile and the extension is present; off by default |

### Isolation

| Attempt | Result |
|---|---|
| Client staff ask the API for the other client's data | 403 |
| Client staff open a supplier only the other client uses | 404, the same as one that does not exist |
| A supplier asks for a client it does not serve | 403 |
| Tenant headers without a token (the V3.1 weakness) | 401 |
| Northstar's MongoDB account reads BlueWake or JCDS | Refused by MongoDB |
| Northstar's SQL login opens or queries BlueWake's database | Refused by SQL Server |
| An event names an unknown client | Moved to the dead queue |

## Failed checks

None at the time of writing. One was found and fixed: on Windows, connecting to
SQL Server as `localhost` timed out after 6 seconds, so the default is now
`127.0.0.1`.

## Unverified checks

| Item | Why |
|---|---|
| Any deployment other than this Windows computer | Not attempted |
| Real sign-in, TLS certificate checks and secret storage | Not built; local settings only |
| Backup and restore | Only container restarts were tested |
| Load and performance | Not measured |
| Vulnerability scans of images and packages | Not run |
| Claude API | Not built until P3; no paid call has been made |

## Mocked, simulated or limited

- Sign-in is passwordless, for fictional users, and does not exist when the
  environment is `production`.
- The language model is a mock.
- The worker handles only a test event. Supplier and finance projections are P1.
- The seed job fills MongoDB and SQL Server directly. The real path, from contact
  card to SQL Server, is P1.
- There are no write endpoints, vessel stores or accounting tables yet.
- The RabbitMQ library writes plain-text log lines during an outage. The
  application's own logs are JSON.

## Synthetic data

| Data | Count |
|---|---|
| Shipping companies / vessels | 2 / 4 |
| Suppliers / client subscriptions | 10 / 13 |
| Registration requests | 11 |
| Purchase transactions | 100, 50 per client |
| Documents | 30 PDFs, 3 of them image-only for OCR |

| Case | Supplier |
|---|---|
| Eligible | SUP-001, SUP-002, SUP-003 |
| Certificate expired | SUP-004 |
| Blacklisted | SUP-005 |
| Possible duplicate of SUP-001 | SUP-006 |
| Missing information | SUP-007 |
| Finance unverified for Northstar only | SUP-008 |
| Awaiting approval | SUP-009 |
| Certificate missing | SUP-010 |

The files are in [`data`](../data). `python -m app.seed ..\data`, run from
`backend`, recreates them, and a test checks that they match.
