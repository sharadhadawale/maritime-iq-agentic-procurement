# P1 backlog: core ERP, no AI

In build order. "Done when" is the test that must pass.

| # | Item | Done when |
|---|---|---|
| 1 | Registration request: draft, submit, withdraw | A client can change only its own drafts |
| 2 | Duplicate matching with RapidFuzz and exact tax or registration numbers | SUP-006 is flagged against SUP-001; a person decides |
| 3 | JCDS verification: approve, reject, return, with an audit record | Client staff cannot approve; the requester cannot approve their own request |
| 4 | Outbox and publisher in MongoDB | Stopping RabbitMQ loses no event |
| 5 | Approved profile copied to the requesting client | The other client receives nothing |
| 6 | Contact card with vessel assignment | No event exists until the card is saved |
| 7 | Procurement projection to SQL Server | Repeated and out-of-order events leave one correct row |
| 8 | Accounting: bank master, bank accounts, two-person verification | One person cannot both enter and verify; full numbers never reach logs, events or the portal |
| 9 | Simulated vessel sync after both receipts | Only assigned vessels receive a supplier |
| 10 | RFQ, quotation and scoring (from V3.1) | An ineligible supplier cannot be invited |
| 11 | Purchase order by authorised staff | Eligibility is checked again when the order is issued |
| 12 | Supplier Portal: view, quote, acknowledge | A supplier can act only on its own requests |
| 13 | Angular screens for each step | Main journeys pass in a browser test |
| 14 | Separate RabbitMQ accounts, dead-message review, web container, CI | Gaps 14, 16, 18 and 20 are closed |

## Decisions needed before starting

1. May the person who submits a request also verify it? Proposed: no.
2. Which roles verify bank details? Proposed: two different finance users.
3. Does a certificate that expires after ordering block an open order? Proposed:
   it warns, and blocks only new orders.
