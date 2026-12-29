# P0 assessment and gap analysis

Three sources were reviewed: the V3.1 Phase 1 package, the V3.2 phase guide and
this repository. V3.1 was run separately and was not changed.

## What V3.1 contained

| Area | State |
|---|---|
| FastAPI, React dashboard, LangGraph approval pause | Implemented |
| Supplier rules and weighted quotation scoring | Implemented; pure Python |
| Claude explanation with validation and fallback | Implemented; tested with a fake client only |
| Suppliers, requisitions, quotations | Simulated: fixed values in code |
| Purchase order creation | Simulated: returns an object, stores nothing |
| RabbitMQ publisher and consumer, PostgreSQL checkpoints | Code present; not exercised by its tests or by this review |
| MCP server | Demo; takes the tenant as an ordinary argument |
| MongoDB, SQL Server, JCDS, registries, vessels, portal, Angular | Missing |

Baseline, run on 29 December 2026: **7 of 7 tests passed**. They cover the health
endpoint, Claude fallback and two scoring cases, but no tenant or approval rule.

A probe of the running V3.1 API then showed:

| Request without any sign-in | Result |
|---|---|
| Start a workflow as a tenant that does not exist | Accepted (202), returned `REQ-1001` |
| Read that workflow as a different tenant | Refused (404) |
| Approve it as an invented user | Accepted (200), purchase order created |

## Reuse decisions

| V3.1 part | Decision |
|---|---|
| `evaluation.py` scoring | Bring into P1 for comparing quotations. Its fixed 40% of the score must become real checks first |
| `claude.py` adapter | Bring into P3 behind the model gateway |
| LangGraph pause for approval | Reuse the idea in P3, for reviewing advice only |
| `create_purchase_order` node | Do not reuse. Orders belong to authorised staff in the ERP |
| Header-based tenant and user | Replaced by signed tokens |
| React dashboard, PostgreSQL schema | Replaced by Angular and SQL Server |

## Gap analysis

| # | Gap | Priority | Status |
|---|---|---|---|
| 1 | Tenant and user were taken from request headers | Critical | Resolved: signed tokens |
| 2 | An unknown person could approve and create an order | Critical | Resolved: removed; no write endpoints exist |
| 3 | Data was not separated by tenant | Critical | Resolved: separate databases and accounts |
| 4 | Suppliers' ownership of portal data was undefined | Critical | Resolved: supplier comes from the token |
| 5 | MongoDB, SQL Server, JCDS and registries were missing | High | Resolved for P0: created and seeded |
| 6 | V3.2 had two agents | High | Resolved in design: one agent |
| 7 | Failed messages were lost; duplicates ran twice | High | Resolved: retry, dead queue, inbox |
| 8 | Fixed passwords in Docker Compose | High | Resolved: random, per computer |
| 9 | MongoDB ran without accounts (this repository) | High | Resolved |
| 10 | Services were published on all network interfaces | High | Resolved: this computer only |
| 11 | API and worker were not in Compose (this repository) | Medium | Resolved |
| 12 | Outbox and supplier projections | High | Open: P1 |
| 13 | Real identity provider in place of demo sign-in | High | Open: before any shared use |
| 14 | All services share one RabbitMQ account | Medium | Open: P1 |
| 15 | TLS certificates are not verified locally; MongoDB and RabbitMQ use no TLS | Medium | Open: before any shared use |
| 16 | No tool or screen for reviewing dead messages | Medium | Open: P1 |
| 17 | Image tags and indirect Python packages are not fixed to exact versions | Medium | Resolved in P4 |
| 18 | The web app is not in a container | Low | Open: P1 |
| 19 | No trace collector | Low | Resolved in P4 |
| 20 | No continuous integration | Medium | Open: P1 |

## Architecture inconsistencies resolved

- **Phases:** an earlier plan here used P0 to P7. The V3.2 sequence is now used:
  P0 to P4, plus optional ML as P5.
- **Database roles:** V3.1 kept ERP data in PostgreSQL. In V3.3, PostgreSQL is
  only for document search.
- **Vessels:** the brief does not define a vessel system, so vessel stores will be
  simulated in P1 and labelled as such.
