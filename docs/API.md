# API guide (P1)

The full contract, with every field, is generated from the code at
<http://localhost:8000/docs> (Swagger) and `/openapi.json`. This page covers who
may do what, and how to try it.

## Swagger walkthrough

1. Open <http://localhost:8000/docs>.
2. Under **demo**, run `POST /api/v1/demo/token` with
   `{"user_id": "nina.northstar"}` and copy `access_token`.
3. Choose **Authorize** and paste the token.
4. Run `GET /api/v1/suppliers` with `x-client-id` set to `northstar`. It returns
   Northstar's suppliers.
5. Run it again with `bluewake`. It returns 403, because Nina works for Northstar.
6. Run `GET /api/v1/sync/reconciliation` with `northstar` to compare each Contact
   Card with SQL Server.

## Demo users

| User | Role | Client |
|---|---|---|
| `nina.northstar`, `ben.bluewake` | `client_staff`, `buyer` | Their own |
| `petra.northstar`, `paul.bluewake` | `po_approver` | Their own |
| `fay.northstar`, `finn.northstar` | `finance` | Northstar |
| `gia.bluewake`, `gus.bluewake` | `finance` | BlueWake |
| `joan.jcds` | `jcds_verifier` | Both |
| `arun.jcds` | `jcds_approver` | Both |
| `sam.supplier`, `bea.supplier` | `supplier` | SUP-001, SUP-002 |
| `portal.sup-011` and later | `supplier` | Created when a new supplier is approved |

## Endpoints

All paths start with `/api/v1`. "Client users" means any client role.

| Method and path | Who |
|---|---|
| **Registration** | |
| `GET /directory` | client users |
| `GET /registration-requests` | client users |
| `POST /registration-requests`, `PUT /registration-requests/{id}` | `client_staff` |
| `POST /registration-requests/{id}/submit`, `/withdraw` | `client_staff` |
| `GET /jcds/registration-requests`, `GET /jcds/suppliers` | JCDS roles |
| `POST /jcds/registration-requests/{id}/decision` | verifier, then approver |
| `POST /jcds/suppliers/{id}/blacklist`, `/reinstate` | `jcds_approver` |
| **Suppliers and Contact Card** | |
| `GET /suppliers`, `GET /suppliers/{id}` | client users, JCDS roles |
| `GET /suppliers/{id}/contact-card`, `/contact-card/history` | client users |
| `PUT /suppliers/{id}/contact-card` | `client_staff` |
| `PUT /suppliers/{id}/finance` | `finance` |
| **Accounting** | |
| `GET /accounting/banks` | client users |
| `GET /accounting/accounts`, `GET /accounting/audit` | `finance` |
| `POST /accounting/accounts/{id}/decision` | `finance`, not the person who entered it |
| **Procurement** | |
| `GET /rfqs`, `/rfqs/{id}`, `/purchase-orders`, `/purchase-orders/{id}`, `/purchase-transactions` | client users |
| `POST /rfqs`, `POST /purchase-orders` | `buyer` |
| `POST /purchase-orders/{id}/decision` | `po_approver`, not the creator |
| **Supplier Portal** | |
| `GET /portal/clients`, `/portal/rfqs`, `/portal/orders`, `/portal/transactions` | `supplier` |
| `POST /portal/rfqs/{client}/{rfq}/quotation` | invited `supplier` |
| `POST /portal/orders/{client}/{po}/acknowledge` | the order's `supplier` |
| **Vessels (simulated)** | |
| `GET /vessels`, `/vessels/{id}/suppliers`, `/vessel-deliveries` | client users |
| `POST /vessels/{id}/connectivity` | `client_staff` |
| **Synchronisation** | |
| `GET /sync/events`, `/sync/receipts`, `/sync/reconciliation` | client users |
| `POST /sync/events/{source}/{id}/replay`, `POST /sync/reconciliation` | `client_staff` |

Also: `GET /health/live`, `GET /health/ready`, `GET /api/v1/me`,
`GET /api/v1/client-context`, and the `demo` routes, which do not exist in
production.

## Rules

- Client endpoints need the `X-Client-ID` header. The portal does not: the
  supplier comes from the token.
- Money and quantities are decimal strings, such as `"105.03"`. Currencies are
  USD, EUR, GBP and SGD. Units are EA, SET, KG, L and M.
- Changes to requests and cards send `expected_version`. An old version gets 409.
- Bank references must start with `FICT-`. Responses show only the last four
  characters.
- Send `X-Correlation-ID` to follow one action through the API, events and audit.

| Status | Meaning |
|---|---|
| 400 | `X-Client-ID` is missing |
| 401 | No valid token |
| 403 | Wrong role or client, or a second person is needed |
| 404 | Not found, or not yours |
| 409 | Not allowed in the current state, or the version is old |
| 422 | A value is missing or invalid |

Every error has the same shape:

```json
{
  "error": {
    "code": "second_person_required",
    "message": "A different person must verify this.",
    "correlation_id": "demo-123"
  }
}
```

## Try it in PowerShell

```powershell
$api = 'http://localhost:8000/api/v1'
function Connect-Demo($user, $client) {
    $body = @{ user_id = $user } | ConvertTo-Json
    $token = (Invoke-RestMethod "$api/demo/token" -Method Post -ContentType 'application/json' -Body $body).access_token
    $headers = @{ Authorization = "Bearer $token" }
    if ($client) { $headers['X-Client-ID'] = $client }
    $headers
}
$nina = Connect-Demo 'nina.northstar' 'northstar'
Invoke-RestMethod "$api/suppliers" -Headers $nina | Format-Table supplier_id, legal_name, state
Invoke-RestMethod "$api/sync/reconciliation" -Headers $nina | Format-Table

# Send an RFQ. Quantities and money are strings, so nothing is rounded.
$rfq = @{
    title = 'Pump seals'; vessel_id = 'VSL-N1'; currency = 'USD'
    quote_due = (Get-Date).AddDays(7).ToString('yyyy-MM-dd')
    required_by = (Get-Date).AddDays(30).ToString('yyyy-MM-dd')
    lines = @(@{ item = 'Pump seal kit'; quantity = '4'; unit = 'SET' })
    supplier_ids = @('SUP-001')
} | ConvertTo-Json -Depth 4
Invoke-RestMethod "$api/rfqs" -Method Post -Headers $nina -ContentType 'application/json' -Body $rfq

# A moment later, the supplier sees it.
$sam = Connect-Demo 'sam.supplier'
Invoke-RestMethod "$api/portal/rfqs" -Headers $sam | Format-Table client_id, rfq_id, title, status
```

## Events

Events are published to the `erp.events` exchange. They hold IDs and versions
only.

```json
{
  "event_id": "7f0f6a52-3c1b-4a57-9d0e-0d6c6f3f5a11",
  "event_type": "contact_card.saved",
  "version": 1,
  "client_id": "northstar",
  "source": "registry",
  "aggregate_id": "SUP-011",
  "aggregate_version": 2,
  "occurred_at": "2026-12-29T10:00:00Z",
  "correlation_id": "demo-123",
  "payload": {}
}
```

| Event | Source | Effect |
|---|---|---|
| `registration.submitted` | registry | JCDS indexes the request |
| `registration.decided` | jcds | The client gets the decision and approved profile |
| `supplier.profile_changed` | jcds | Subscribed clients get the new profile or status |
| `contact_card.saved` | registry | Procurement and Accounting are updated |
| `vessel.sync_requested` | registry | Deliveries are planned for assigned vessels |
| `rfq.published` | erp | The portal shows or closes the RFQ |
| `quotation.submitted` | jcds | Procurement stores the quotation |
| `order.issued` | erp | The portal shows the order |
| `order.acknowledged` | jcds | Procurement marks the order acknowledged |
| `foundation.probe` | registry | Health probe used by `validate.ps1` |

Status goes from `PENDING` to `PUBLISHED` to `PROCESSED`. Failures are
`RETRYING`, after 1, 5 and 30 seconds, and then `FAILED`. A malformed message,
unknown client or unknown type is never retried.
