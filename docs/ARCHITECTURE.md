# Architecture reference: V3.3

Diagrams are SVG files in [`docs/diagrams`](diagrams), drawn by
`python docs/diagrams/generate.py`. Start with the
[master architecture](diagrams/00-master-architecture.svg). The
[sequence diagrams](SEQUENCES.md) show each workflow step by step.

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
| [Document intelligence](diagrams/11-document-intelligence.svg) | Input, process and output of an uploaded file |
| [Supplier scoring](diagrams/12-supplier-scoring.svg) | Input, process and output of an evaluation |
| [Duplicate detection](diagrams/13-duplicate-detection.svg) | Input, process and output of a comparison |

## Three layers

| Layer | Phases | Rule |
|---|---|---|
| Deterministic ERP core | P0 to P2 | Works fully with the other layers switched off |
| Optional AI extension | P2 (one optional step), P3, P4 | Reads and explains. It cannot approve, pay, change bank details or create orders |
| Future ML | P5 | Only if there is enough real history. The 100 synthetic purchases are not enough |

V3.2 planned two agents. V3.3 has one **Maritime Procurement Intelligence Agent**
with both as modes, because they needed the same tools, permissions and limits.
Risk scoring, duplicate matching, certificate expiry, bank verification and
synchronisation are rules or services, not agents.

## Where each record lives

| Record | Source of truth | Copies |
|---|---|---|
| Supplier profile and status | JCDS (MongoDB) | Each subscribed client's registry |
| Registration request | Client registry until sent, then JCDS decides | Each side keeps its own index entry |
| Contact Card, bank entry, vessel assignment | Client registry (MongoDB) | SQL Server; vessels, without bank details |
| Bank verification, payment link | Accounting schema (SQL Server) | None |
| RFQ, order | Procurement schema (SQL Server) | Supplier Portal, without the budget |
| Quotation, acknowledgement | Supplier Portal (JCDS) | Procurement schema |
| Uploaded file, its text and draft fields | Client registry (MongoDB) | None |
| Duplicate questions and answers | JCDS | None |
| Delivery records, saved evaluations | Procurement schema (SQL Server) | None |

`supplier_master.jcds_supplier_id` is the unique link to MongoDB, and
`supplier_key` is the SQL key that other SQL tables use. No foreign key crosses
databases. `source_version` and `profile_version` say which card and profile a
SQL row was built from.

## State machines

Registration request:

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> SUBMITTED
    DRAFT --> WITHDRAWN
    SUBMITTED --> VERIFIED: verifier
    SUBMITTED --> RETURNED: verifier
    SUBMITTED --> REJECTED: verifier
    VERIFIED --> APPROVED: approver
    VERIFIED --> RETURNED: approver
    VERIFIED --> REJECTED: approver
    RETURNED --> SUBMITTED
    RETURNED --> WITHDRAWN
```

Supplier eligibility:

```mermaid
stateDiagram-v2
    [*] --> PENDING_VERIFICATION
    PENDING_VERIFICATION --> PENDING_APPROVAL
    PENDING_VERIFICATION --> REJECTED
    PENDING_APPROVAL --> APPROVED
    PENDING_APPROVAL --> REJECTED
    PENDING_APPROVAL --> PENDING_VERIFICATION: returned
    REJECTED --> PENDING_VERIFICATION: new request
    APPROVED --> EXPIRED: certificate date passes
    EXPIRED --> APPROVED: renewal approved
    APPROVED --> BLACKLISTED
    BLACKLISTED --> APPROVED: reinstated
```

The two are separate. A renewal is a request, so sending or rejecting one leaves
the approved profile alone, and approving one cannot lift a blacklisting. EXPIRED
is worked out from the date and never stored, so it cannot be out of date.

A supplier can receive an RFQ or order only when it is approved, unexpired, not
blacklisted or flagged as a duplicate, complete, financially verified by that
client, and assigned to that vessel. This is checked against JCDS when the RFQ is
created, when the order is created and again when it is approved.

Document:

```mermaid
stateDiagram-v2
    [*] --> RECEIVED
    RECEIVED --> PROCESSING: worker
    PROCESSING --> NEEDS_REVIEW
    PROCESSING --> FAILED: unreadable
    FAILED --> RECEIVED: read again
    NEEDS_REVIEW --> RECEIVED: read again
    NEEDS_REVIEW --> ACCEPTED: reviewer
    NEEDS_REVIEW --> REJECTED: reviewer
```

A new version replaces the old one only when it is accepted.

## P2: documents, duplicates and scoring

These are services with rules, not agents.

**Upload.** Client staff upload for a supplier or registration request of their
own client. The API checks the real file type, extension and size while it
receives the file, and refuses a file that is already there. It stores the file,
its SHA-256 and an event in one transaction.

**Reading.** The worker reads each file in a separate process that has a time
limit and no passwords. Pages with text are read directly, and pages without it
use OCR. Page numbers, headings, tables and the method are kept.

**Bank details.** Lines with bank details are removed before anything is stored
as text, shown or sent to a model. After that, only Finance and the person who
uploaded the file can download the original. The same limit applies to a file
that could not be read, because nobody knows what is in it.

**Extraction.** Rules look for labelled values and tables. Each value keeps its
document, page and line. An unclear value stays empty: `03/04/2026` is reported as
ambiguous.

**Model.** The default is a mock that fills nothing. With `claude`, the worker
asks only for required fields that the rules did not find, and never for
commercial documents. An answer is dropped unless the same words are on that page.
If the model fails, the draft continues without it, and a person still reviews it.
Text in a document cannot trigger anything, because the model has no tools and its
answer can only fill the named fields.

**Review.** JCDS verifiers review compliance documents. Purchase approvers review
quotations, and JCDS never sees them. Nobody reviews their own upload. Missing,
invalid, unclear and conflicting fields must be corrected first. Other warnings,
such as an expired date, need a reason. The registry is never changed.

**Cache.** The key is made of the client, content hash, source version,
extraction schema version and processing settings (parser, OCR resolution, kind
of document and model). It is stored in the client's own database, and access is
checked again before a stored result is used. Expiry and registry checks are never
taken from the cache. The same records keep the pages, headings, tables and
versions for P3.

**Duplicates.** The same registration or tax number is an exact match. A similar
name is a potential duplicate, with the limits in `ERP_DUPLICATE_NAME_THRESHOLD`
(85) and `ERP_DUPLICATE_OTHER_COUNTRY_THRESHOLD` (93). Approval waits for a
verifier's answer.

**Scoring.** See the [scoring policy](SCORING-POLICY.md).

## Low-level design

| File in `backend/app` | Input | Process | Output |
|---|---|---|---|
| `registration.py` | Request form, JCDS decision | Check completeness, find exact duplicates, move both state machines | Approved supplier, event |
| `contact_cards.py` | Contact, vessels, bank entry | Check version and ownership, save card, history and event together | New card version |
| `projections.py` | `contact_card.saved` | Update Procurement, then Accounting, in separate transactions | SQL records and receipts |
| `accounting.py` | Pending account | Require a second finance user | Verified account linked for payment |
| `vessels.py` | Both receipts | Work out what each vessel should hold; retry while offline | Vessel copy (simulated) |
| `procurement.py` | RFQ, quotations, decision | Check eligibility, rank, enforce two people | RFQ, order, events |
| `portal.py` | Supplier token | Limit to that supplier and its clients | Quotations, acknowledgements |
| `synchronisation.py` | Card and target versions | Compare; replay or resend on request | Status, repaired records |
| `worker.py` | Outbox events | Publish, retry with growing delays, dead-letter | One lasting effect per version |
| `eligibility.py` | Supplier, finance status, date | Rules | Status and reasons |
| `documents.py` | File, owner, reviewer's decision | Check, store, use the cache, control access | Draft, then accepted evidence |
| `parsing.py` | File bytes | PyMuPDF text and tables, Tesseract OCR, remove bank lines | Pages, or a clear failure |
| `extraction.py` | Pages, kind of document | Rules, optional model, validation | Fields with evidence, issues |
| `duplicates.py`, `names.py` | Supplier names and identifiers | Normalise, compare, record the answer | Question for a verifier |
| `evaluation.py` | RFQ, accepted documents, delivery records | Eligibility, comparison, save | Report, table, evaluation |
| `scoring.py` | Evidence and policy | Five formulas | Component scores and total |

Shared parts: `security.py`, `tenancy.py`, `databases.py`, `outbox.py`,
`messaging.py`, `errors.py`, `observability.py`, `health.py`. `bootstrap.py`,
`seed.py` and `sql/` create the databases. `model_gateway.py` is the only route to
a language model.

## Quotation score

Each part is measured against the best offer, with exact decimals:

```text
score = 60 x lowest total / total
      + 30 x (shortest delivery + 1) / (delivery + 1)
      + 10 x warranty / longest warranty
```

Ties go to the lower price, then the lower quotation number. All quotations for
an RFQ use its currency. Line totals round half up to two decimals. The score is
a guide, and the buyer may choose any valid quotation.

## Decisions

1. **Isolation is enforced twice.** The API checks the signed token, and MongoDB
   and SQL Server refuse the wrong account.
2. **The dropdown grants nothing.** It only names a client the token must list.
3. **A hidden record looks missing.** Another client's supplier returns the same
   404 as one that does not exist.
4. **Separate databases, not a tenant column.** A forgotten filter cannot leak
   data. The cost is running each schema change once per client.
5. **JCDS is shared, so it is filtered.** Every query for client or supplier data
   includes the client or the supplier.
6. **Finance status belongs to the client.** SUP-008 is eligible for BlueWake but
   not for Northstar, which has not verified its bank details.
7. **The database backs up the important rules.** It refuses an unassigned
   vessel, a payment link to an unverified account, one person in both approval
   roles, a second live order for an RFQ, and a non-synthetic bank reference.
8. **At-least-once delivery, made safe by versions.** P0 planned an inbox of event
   IDs. P1 uses versions instead, because an inbox stops repeats but not old
   events arriving late. There is no claim of exactly-once messaging.
9. **Events carry IDs and versions, never values.** Bank details and prices do not
   enter RabbitMQ or the logs. The worker reads the current record, so a late
   event still applies the newest data.
10. **Each target has its own transaction and receipt.** If Accounting is down,
    Procurement keeps its result and only Accounting is retried.
11. **Vessels need both receipts and a current approval.** The approval is read
    when the delivery is planned, not taken from the event.
12. **An issued order stands if a certificate later expires.** Only new orders are
    blocked. Blacklisting also blocks acknowledgement.
13. **One backend image, three jobs.** Only bootstrap has administrator passwords.
14. **Seed data loads once.** Starting the stack again never overwrites changes.
15. **Files are read by the worker, not the API.** OCR is slow and uses much
    memory, and a damaged file must not stop the web app.
16. **Mandatory checks are not part of the score.** They come first and are
    repeated when an order is created and approved.
17. **No data means no total.** A new supplier has no delivery history, so a person
    decides. A default value would hide that.
18. **PyMuPDF reads files.** It is licensed under AGPL 3.0 or a commercial licence.
    Closed-source use of this project would need the commercial one.
