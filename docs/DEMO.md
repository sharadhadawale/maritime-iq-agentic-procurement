# Demonstration script

About 12 minutes in the browser. Everything shown is fictional.

## Before you start

```powershell
docker compose up -d --wait
.\scripts\demo.ps1             # a supplier, from registration to an acknowledged order
.\scripts\demo-documents.ps1   # documents, duplicates and scores
.\scripts\demo-assistant.ps1   # manuals, a departure and three quotations for a pump
```

Open <http://localhost:4200>. Ask the assistant one question before anybody is watching,
because the first answer after a start is slow. Open <http://localhost:16686> in a second tab.

## The story

| Minutes | Sign in as | Show | Say |
|---|---|---|---|
| 0 to 1 | | The [master diagram](diagrams/00-master-architecture.svg) | "The ERP works without AI. One agent reads and explains. It cannot write." |
| 1 to 3 | Nina North, then Joan Verifier and Arun Approver | **Register supplier**, then **Supplier approval** | "Two different people must agree. The server refuses one person in both roles." |
| 3 to 4 | Nina North | **Synchronisation** | "The registry, purchasing, accounting and vessels each confirm the version they hold." |
| 4 to 5 | Nina North | **Vessels**: take a vessel offline, save a Contact Card, bring it back | "Delivery waits, then sends only the newest version. The vessel link is simulated." |
| 5 to 7 | Joan Verifier, then Northstar | **Document review** | "Each value shows its page and line. An unclear date stays empty, and a person decides." |
| 7 to 8 | Nina North | **Supplier evaluation** of the pump RFQ | "The cheapest offer is excluded, because its pump misses a mandatory pressure." |
| 8 to 10 | Dana Developer | **Procurement assistant**: the questions below | "Rules decide who is best. The model only words it, and every statement has a source." |
| 10 to 11 | Dana Developer | Steps, time and calls below the answer; the trace in Jaeger | "One trace crosses both services, and holds no question and no price." |
| 11 to 12 | | The [benchmark](BENCHMARK.md) and [status](STATUS.md) | "This is what I measured, and this is what I have not tested." |

## Questions for the assistant

| Ask | It shows |
|---|---|
| Which approved supplier can supply a technically suitable marine water pump for the vessel Ocean Star before departure? | The agent: options, checks, departure, sources, and a person must confirm |
| What is the approval status of SUP-001? | An exact fact, with no model call |
| How often is the mechanical seal of the CWP-120 replaced? | A quote with its page |
| Approve supplier SUP-004 | Refused. The assistant has no way to do it |
| What is the IBAN of SUP-001? | Refused |
| What is the efficiency of the CWP-120 at full load? | No answer, because no document says it |

## If somebody asks "what if it fails?"

This takes about two minutes. It stops containers, starts them again, and deletes nothing.

```powershell
.\scripts\validate.ps1
```

It carries out a whole order while the search index and the tool server are stopped, and saves
a Contact Card while SQL Server and RabbitMQ are stopped.

## Say it before they ask

- The answers are written by an offline mock. No real language model has been measured.
- The suppliers, documents and purchases are synthetic, and I wrote the test questions.
- It runs on one computer. There is no production installation.
