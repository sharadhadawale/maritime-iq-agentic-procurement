# Implementation status

## Phases

| Phase | Scope | Status |
|---|---|---|
| P0 | Foundation | Built and verified; awaiting owner review |
| P1 | JCDS supplier registration, duplicate matching and approval | Not started |
| P2 | Contact card, bank verification, sync to SQL Server | Not started |
| P3 | Vessels, RFQs, quotations, purchase orders, Supplier Portal | Not started |
| P4 | Document reading, OCR and hybrid RAG | Not started |
| P5 | Read-only MCP tools and one LangGraph agent with Claude | Not started |
| P6 | Observability, security checks, demo polish | Not started |
| P7 | Predictive ML (optional) | Not started |

## P0 acceptance criteria

| Criterion | Met |
|---|---|
| The API and web app start from the documented PowerShell scripts | Yes |
| A user can act only for clients listed in their signed token | Yes |
| All four local services start and pass their health checks | Yes |
| Readiness reports an outage and the recovery | Yes, tested with MongoDB |
| Tests run without paid API calls | Yes |
| No secret is committed or packaged | Yes |
| Architecture, API contract, samples and limitations are documented | Yes |
| Owner has reviewed P0 and its limitations | **Pending** |

## P0 evidence

Run on 29 December 2026 on Windows 11 with Python 3.13.17, Node.js 24.16.0 and
Docker 29.10.2.

| Check | Result |
|---|---|
| Backend tests, lint and format | 33 passed; lint and format passed |
| Frontend tests and production build | 6 passed; build passed |
| Sign-in and client choice in headless Chrome against the running API | Worked, no page exceptions |
| Another company's client requested through the running API | Refused with 403 |
| MongoDB 8.0.40 | Transaction across two collections committed; a second one rolled back |
| SQL Server 2022 (16.0.4335.5) | Signed in, wrote to and read from a temporary table |
| PostgreSQL 17 with pgvector 1.0.0 | Vector distance and full-text queries worked |
| RabbitMQ 4.4.2 | Signed in; message published to a durable queue and received |
| Readiness | 200 with all services up, 503 with MongoDB stopped, 200 after restart |

The four service operations were run by hand against the containers. They are not
yet automated tests, and the application itself does not perform them yet.

## Real, mocked or limited

| Part | State |
|---|---|
| Token and client checks, logging, request spans | Real and tested |
| Local services | Real containers, verified as above |
| Application use of the services | MongoDB is pinged. The others get a port check only, without signing in |
| Sign-in | Demo only: passwordless, fictional users, absent in production |
| Language model | Mocked; there is no Claude integration yet |

## Where each part of the brief is delivered

| Requirement | Phase |
|---|---|
| Authorised client context; the dropdown | P0 done |
| Shared model gateway with a mock provider | P0 done; Claude in P5 |
| JCDS, supplier libraries and registration requests | P1 |
| Isolated registry database per client | Naming in P0; databases in P1 |
| Verification, approval and sync back to the client | P1 |
| Duplicate supplier matching (RapidFuzz) | P1 |
| Contact card saved to client MongoDB first, then synchronised | P2 |
| Procurement supplier master; bank master and bank accounts | P2 |
| Authorised financial verification workflow | P2 |
| RFQs, quotations and purchase orders | P3 |
| Sync to authorised vessels (simulated stores) | P3 |
| Supplier Portal | P3 |
| Document parsing and OCR, certificate expiry rules | P4 |
| Hybrid RAG, isolated per client | P4 |
| Read-only MCP tools, one LangGraph agent, Claude | P5 |
| AI cannot approve, pay, change bank details or create orders | Enforced and tested in P5 |
| Tenant isolation in databases and caching | Tested in each phase that adds them |
| Trace collector and wider security checks | P6 |
| Predictive ML, only with enough historical data | P7 |

## Known limitations

- The API and web app run directly on Windows. Docker Compose covers only the
  databases and message broker.
- Tenant database names and cache keys are defined and tested, but nothing
  stores tenant data yet.
- Traces can be printed to the console only. There is no trace collector.
- The Compose file is for local development. MongoDB has no password and is
  reachable only from this computer.
- RabbitMQ 4.4 refuses non-durable shared queues by default. P2 must use durable
  queues.
- Direct Python packages are pinned; the packages they depend on are not.
- The test client prints a deprecation warning about `httpx`. It does not affect
  the results.
