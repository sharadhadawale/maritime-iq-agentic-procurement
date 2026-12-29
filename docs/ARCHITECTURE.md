# Architecture reference: V3.3

Diagrams are SVG files in [`docs/diagrams`](diagrams), drawn by
`python docs/diagrams/generate.py`. Start with the
[master architecture](diagrams/00-master-architecture.svg).

| Diagram | Shows |
|---|---|
| [System context](diagrams/01-system-context.svg) | People and outside systems |
| [Data flow](diagrams/02-data-flow.svg) | One supplier, from request to Supplier Portal |
| [High-level design](diagrams/03-high-level-design.svg) | Core, AI extension and ML as separate layers |
| [Low-level design](diagrams/04-low-level-design.svg) | The modules that exist today |
| [Deployment](diagrams/05-deployment.svg) | Containers, volumes and ports |
| [Multi-tenant databases](diagrams/06-multi-tenant-databases.svg) | Databases and their accounts |
| [Events](diagrams/07-event-driven-integration.svg) | Outbox, retry, dead-letter, duplicates |
| [Supplier identity](diagrams/08-supplier-identity-mapping.svg) | Shared ID and local keys |
| [AI decision router](diagrams/09-ai-decision-router.svg) | Design only; built in P3 |
| [Roadmap](diagrams/10-roadmap.svg) | P0 to P5 |

## Three layers

| Layer | Phases | Rule |
|---|---|---|
| Deterministic ERP core | P0, P1 | Works fully with the other layers switched off |
| Optional AI extension | P2 to P4 | Reads and explains. It cannot approve, pay, change bank details or create orders |
| Future ML | P5 | Only if there is enough real history. The 100 synthetic purchases are not enough |

## One agent instead of two

V3.2 had a *Procurement Copilot* (answers questions) and a *Procurement
Intelligence* agent (analyses exceptions). V3.3 has one **Maritime Procurement
Intelligence Agent** with both as modes, chosen by the decision router. They
needed the same tools, permissions, evidence and limits, so two agents would add
cost and a second place to get access control wrong. Risk scoring, duplicate
matching, certificate expiry, bank verification and synchronisation are rules or
services, not agents.

## Low-level design

| File in `backend/app` | Responsibility |
|---|---|
| `main.py` | Builds the app; health, identity and demo sign-in routes |
| `security.py` | Token, role, client and supplier-ownership checks |
| `tenancy.py` | The only source of tenant database names, accounts and cache keys |
| `databases.py` | One connection account per database |
| `suppliers.py` | Read-only, tenant-scoped views |
| `eligibility.py` | Supplier eligibility rules |
| `messaging.py` | Event envelope, queues and confirmed publishing |
| `worker.py` | Validation, duplicates, retries and dead-lettering |
| `bootstrap.py`, `seed.py`, `sql/` | Databases, accounts, tables and fictional data |
| `health.py` | Signs in to each store as the application does |
| `observability.py`, `errors.py` | JSON logs, spans, correlation IDs, one error format |
| `model_gateway.py` | The only route to a language model; mock only |

Input, process, output for a tenant request:

| Input | Process | Output |
|---|---|---|
| Token and `X-Client-ID` | Check signature, role, then client. Open that client's database with its own account | Only that client's records |
| Token of a supplier user | Take the supplier from the token, find its subscriptions | Only its own transactions |
| Event | Check the format, client and type. Record its ID | One effect, a retry, or the dead queue |

## Decisions

1. **Isolation is enforced twice.** The API checks the signed token, and MongoDB
   and SQL Server refuse the wrong account. A mistake in one layer does not
   expose another client.
2. **The dropdown grants nothing.** It only names a client the token must list.
3. **A hidden record looks missing.** Another client's supplier returns the same
   404 as one that does not exist.
4. **Separate databases, not a tenant column.** A forgotten filter cannot leak
   data. The cost is running each schema change once per client.
5. **JCDS is shared, so it is filtered.** Every query includes the client or the
   supplier. The portal copy leaves out price, vessel and contact details.
6. **Finance status belongs to the client.** SUP-008 is eligible for BlueWake
   but not for Northstar, which has not verified its bank details.
7. **The database enforces vessel assignment.** A composite foreign key refuses
   a purchase for a vessel the supplier is not assigned to.
8. **At-least-once delivery with an inbox.** Messages may arrive twice but count
   once. In P1 the inbox entry and the SQL change must share one transaction, so
   the inbox moves to SQL Server for SQL projections.
9. **One backend image, three jobs.** API, worker and bootstrap share code. Only
   bootstrap receives administrator passwords.
10. **PostgreSQL is optional.** It serves RAG only, so it stays off until P3.
