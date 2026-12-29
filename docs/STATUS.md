# Implementation status

## Phases

| Phase | Scope | Status |
|---|---|---|
| P0 | Foundation | Built; container checks outstanding |
| P1 | JCDS supplier registration and approval | Not started |
| P2 | Contact card, outbox, sync to SQL Server | Not started |
| P3 | Vessels, RFQs, purchase orders, Supplier Portal | Not started |
| P4 | Document reading, OCR and hybrid RAG | Not started |
| P5 | Read-only MCP tools and one LangGraph agent | Not started |
| P6 | Observability, security checks, demo polish | Not started |
| P7 | Predictive ML (optional) | Not started |

## P0 evidence

Run on 29 December 2026 on Windows 11 with Python 3.13.17 and Node.js 24.16.0.

| Check | Result |
|---|---|
| Backend tests | 33 passed |
| Backend lint and format | Passed |
| Frontend tests | 6 passed |
| Frontend production build | Passed |
| `setup.ps1`, `start-api.ps1`, `start-web.ps1`, `test.ps1` | Ran successfully |
| Sign-in and client choice in headless Chrome against the running API | Worked, no page exceptions |
| Another company's client requested through the running API | Refused with 403 |
| Readiness with no services running | 503, all four reported as unavailable |

## Real, mocked or not verified

| Part | State |
|---|---|
| Token and client checks, logging, request spans | Real and tested |
| Sign-in | Demo only: passwordless, fictional users, absent in production |
| Language model | Mocked; there is no Claude integration yet |
| Docker Compose services | **Not verified.** Docker was not installed; only the file's structure was checked |
| MongoDB check | A real ping, but not yet run against a live server |
| SQL Server, RabbitMQ and PostgreSQL checks | Only test that the port opens; they do not sign in |

## Known limitations

- Tenant database names and cache keys are defined and tested, but nothing
  stores tenant data yet.
- Traces can be printed to the console only. There is no trace collector.
- The Compose file is for local development. MongoDB has no password and is
  reachable only from this computer.
- The API and web app run directly on Windows, not in containers.
- The test client prints a deprecation warning about `httpx`. It does not affect
  the results.

## To finish P0

1. Install Docker Desktop and run `docker compose up -d --wait`.
2. Confirm that <http://localhost:8000/health/ready> returns `ready`.
3. Record the result here.
