# Architecture

## High-level design (target)

Only the parts marked P0 exist today.

```mermaid
flowchart LR
  UI["Angular web app (P0)"] --> API["FastAPI (P0)"]
  API --> JCDS[("MongoDB: JCDS (P1)")]
  API --> REG[("MongoDB: one registry database per client (P1)")]
  REG --> OUT["Outbox publisher (P2)"]
  OUT --> MQ["RabbitMQ (P2)"]
  MQ --> SQL[("SQL Server: Procurement and Accounting (P2)")]
  SQL --> VES["Simulated vessel stores (P3)"]
  SQL --> POR["Supplier Portal (P3)"]
  API --> AG["One LangGraph agent (P5)"]
  AG --> GW["Model gateway (P0: mock)"]
  AG --> MCP["Read-only MCP tools (P5)"]
  AG --> RAG[("PostgreSQL and pgvector (P4)")]
```

## P0 input, process, output

```mermaid
flowchart LR
  I["Input: token and X-Client-ID"] --> V{"Token valid?"}
  V -- no --> E1["401"]
  V -- yes --> C{"Client in token?"}
  C -- no --> E2["403"]
  C -- yes --> T["TenantContext"]
  T --> O["Output: confirmed client"]
```

## Low-level design (P0)

| File in `backend/app` | Responsibility |
|---|---|
| `main.py` | Builds the app and defines the routes |
| `config.py` | Validated settings from `.env` |
| `security.py` | Tokens, the signed-in user and `TenantContext` |
| `health.py` | Dependency checks, run at the same time with a timeout |
| `observability.py` | JSON logs, correlation IDs and request spans |
| `errors.py` | One error format for every failure |
| `model_gateway.py` | The only route to a language model |
| `demo_data.py` | Fictional clients and users, until JCDS exists |

The frontend is one component (`app.ts`) and one API service (`api.ts`).

## Decisions

1. **The dropdown is not security.** The server checks the chosen client against
   the signed token on every request. Unknown and forbidden clients get the same
   answer, so client names cannot be discovered by guessing.
2. **Tenant names come from one place.** `TenantContext` builds the registry
   database name and cache keys. Later phases must use it for all tenant data.
3. **One backend, not microservices.** Modules in one application are easier to
   run and test. Separate worker processes arrive with messaging in P2.
4. **Outbox for synchronisation (P2).** The contact card and its outgoing message
   will be saved in one MongoDB transaction, so a broker or SQL Server outage
   cannot lose an update. MongoDB runs as a replica set because transactions
   need one.
5. **AI cannot act.** The agent will get read-only tools. Approvals, bank
   changes, payments and purchase orders stay with authorised people.
6. **Safe defaults.** The environment defaults to `production`, where demo
   sign-in does not exist. The API refuses to start without a token secret of at
   least 32 characters.
