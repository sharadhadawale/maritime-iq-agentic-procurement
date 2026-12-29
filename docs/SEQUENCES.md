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

## 6. Document reading and review

```mermaid
sequenceDiagram
    actor Staff as Client staff
    participant A as API
    participant Reg as Client registry
    participant W as Worker
    participant P as Reader (separate process)
    participant M as Model (optional)
    actor R as Reviewer
    Staff->>A: File, owner, kind
    A->>A: Check access, type, size and hash
    A->>Reg: File, record and event, one transaction
    Reg-->>W: document.received
    W->>Reg: Is the owner still available to this client?
    alt This client's cache has the result
        Reg->>W: Stored pages and fields
    else
        W->>P: File, without any passwords
        P->>W: Pages, with bank lines removed
        W->>W: Find fields by rule
        opt Provider is claude, and a permitted field is missing
            W->>M: Page text and the wanted fields
            M->>W: Exact words and page
            W->>W: Drop anything not on that page
        end
    end
    W->>Reg: NEEDS_REVIEW, or FAILED with a reason
    R->>A: Accept, correct or reject
    A->>Reg: Evidence and audit. The supplier record is not touched
```

## 7. Duplicate question

```mermaid
sequenceDiagram
    participant W as Worker
    participant J as JCDS
    actor V as JCDS verifier
    W->>J: New registration: compare with every supplier
    J->>J: Record a question for each match
    V->>J: Verify the registration
    J-->>V: 409, answer the duplicate question first
    alt Different companies
        V->>J: Answer with a reason
        V->>J: Verify: continues as usual
    else Same company
        V->>J: Answer with a reason
        Note over J: The later supplier stays blocked. Nothing is merged
    end
```

## 8. Evaluation

```mermaid
sequenceDiagram
    actor B as Buyer
    participant E as Evaluation
    participant Reg as Registry and JCDS
    participant S as Procurement (SQL)
    B->>E: Calculate scores for an RFQ
    E->>S: Requirements, quotations, delivery records
    E->>Reg: Supplier status and accepted documents
    E->>E: Mandatory checks: exclude failures
    E->>E: Five components for the rest
    E->>S: Save result, evidence and policy version (cannot be changed)
    E->>B: COMPLETE, HUMAN_REVIEW or EXCLUDED, with reasons
```

## 9. Search index

```mermaid
sequenceDiagram
    actor R as Reviewer
    participant A as API
    participant Reg as Client registry
    participant W as Worker
    participant K as PostgreSQL (this client)
    R->>A: Accept or withdraw a document
    A->>Reg: New status and event, one transaction
    Note over A,K: From now on no search returns a withdrawn document,<br/>because each search asks the registry first
    Reg-->>W: document.evidence_changed
    W->>Reg: Which documents count as evidence now?
    W->>K: Which are indexed, and with which hash?
    W->>K: Add new, replace changed, remove the rest
    W->>K: Delete stored answers that used a removed document
    loop Every 30 seconds
        W->>K: The same comparison, for changes without an event
    end
```

## 10. The question about Ocean Star

```mermaid
sequenceDiagram
    actor B as Buyer
    participant A as Assistant (API)
    participant G as Agent workflow
    participant T as MCP server
    participant M as Model gateway
    B->>A: Which approved supplier can supply a suitable pump?
    A->>A: Router: a complex question, so the agent
    A->>G: Question, user, client, budget of 2 model and 4 tool calls
    G->>T: eligible_supplier_list, supplier_score, quote_lookup
    T->>T: Check token, role, client and arguments
    T->>G: Facts from the ERP services
    G->>T: search_evidence for the bidders
    T->>G: Passages with document and page
    G->>G: Mandatory checks, arrival before departure, rank. The result is final
    G->>M: Question, facts and passages
    M->>G: Claims with citations
    G->>G: Compare each quote, number and company with its source
    opt A claim fails and a model call is left
        G->>M: The problems, once
    end
    G->>A: Checked claims, or an answer by rules, or an abstention
    A->>B: Options, scores, sources, uncertainties, review needed
    B->>A: Confirm or reject. Nothing is ordered
```
