# Sequence diagrams

GitHub draws these from the text. Every arrow through **Worker** is an event from
a transactional outbox, sent through RabbitMQ.

## 1. Registration and approval

```mermaid
sequenceDiagram
    actor Staff as Client staff
    participant Reg as Client registry (MongoDB)
    participant W as Worker
    participant J as JCDS (MongoDB)
    actor V as JCDS verifier
    actor A as JCDS approver
    Staff->>Reg: Submit request (request + event, one transaction)
    Reg-->>W: registration.submitted
    W->>J: Index the request, look for an exact duplicate
    Note over J: Supplier is PENDING_VERIFICATION
    V->>J: Verify
    Note over J: PENDING_APPROVAL
    A->>J: Approve (must be another person)
    Note over J: APPROVED, client subscribed
    J-->>W: registration.decided
    W->>Reg: Copy the decision and the approved profile
    Note over Reg: No SQL Server record exists yet
```

## 2. Contact Card, MongoDB first

```mermaid
sequenceDiagram
    actor Staff as Client staff
    participant Reg as Client registry (MongoDB)
    participant W as Worker
    participant P as Procurement (SQL)
    participant F as Accounting (SQL)
    participant S as Vessel (simulated)
    Staff->>Reg: Save card, history and event in one transaction
    Reg-->>W: contact_card.saved
    W->>P: Supplier master and vessels, if the version is newer
    W->>Reg: Procurement receipt
    W->>F: Bank account as PENDING, if the version is newer
    alt Accounting fails
        W->>Reg: Record the failure
        Note over W: Retry after 1 s, 5 s and 30 s.<br/>Procurement is skipped: it already has this version
    else Accounting succeeds
        W->>Reg: Accounting receipt
        Reg-->>W: vessel.sync_requested
        W->>W: Both receipts present? Supplier approved now?
        W->>S: Contact details for assigned vessels, no bank details
    end
```

## 3. Bank verification

```mermaid
sequenceDiagram
    actor M as Finance user 1
    participant Reg as Client registry
    participant F as Accounting (SQL)
    actor C as Finance user 2
    M->>Reg: Enter a FICT- reference
    Reg-->>F: Account created as PENDING
    M->>F: Verify
    F-->>M: 403, a different person must verify this
    C->>F: Verify
    F->>F: Account VERIFIED and linked for payment, one transaction
    Note over F: The link's foreign key includes the status,<br/>so a PENDING account cannot be linked
```

## 4. RFQ to acknowledged order

```mermaid
sequenceDiagram
    actor B as Buyer
    actor PA as Order approver
    participant E as Procurement (SQL)
    participant W as Worker
    participant J as Supplier Portal (JCDS)
    actor S as Supplier
    B->>E: Create RFQ (suppliers eligible and assigned)
    E-->>W: rfq.published
    W->>J: Copy without the budget
    S->>J: Submit a quotation
    J-->>W: quotation.submitted
    W->>E: Store it, if the RFQ is open and the revision is newer
    B->>E: Compare, then create an order
    Note over E: PENDING_APPROVAL, RFQ AWARDED
    PA->>E: Approve (eligibility and validity checked again)
    Note over E: ISSUED
    E-->>W: order.issued
    W->>J: Copy the order
    S->>J: Acknowledge
    J-->>W: order.acknowledged
    W->>E: ACKNOWLEDGED
```

## 5. Failed event and replay

```mermaid
sequenceDiagram
    participant O as Outbox
    participant W as Worker
    participant D as sync.dead
    actor Staff as Client staff
    O-->>W: Event
    loop Up to 4 attempts
        W->>W: Handler fails
        W->>O: RETRYING, with the error type
    end
    W->>D: Keep the message
    W->>O: FAILED
    Staff->>O: Replay (recorded in the audit)
    O-->>W: The same event ID again
    W->>O: PROCESSED
```
