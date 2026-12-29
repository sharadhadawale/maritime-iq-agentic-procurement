# API contract (P0)

The generated OpenAPI schema is at `/docs` and `/openapi.json`. Every endpoint is
read-only except demo sign-in, which stores nothing.

| Method and path | Who | Extra failures |
|---|---|---|
| `GET /health/live` | anyone | |
| `GET /health/ready` | anyone | 503, same body format |
| `GET /api/v1/me` | any signed-in user | |
| `GET /api/v1/client-context` | users of that client | 400, 403 |
| `GET /api/v1/suppliers` | client staff, JCDS verifier | 400, 403 |
| `GET /api/v1/suppliers/{supplier_id}` | client staff, JCDS verifier | 400, 403, 404, 422 |
| `GET /api/v1/registration-requests` | client staff, JCDS verifier | 400, 403 |
| `GET /api/v1/purchase-transactions?limit=20` | client staff | 400, 403, 422 |
| `GET /api/v1/portal/transactions?client_id=&limit=20` | supplier | 403, 422 |
| `GET /api/v1/demo/users` | anyone; local or test only | 404 in production |
| `POST /api/v1/demo/token` | anyone; local or test only | 404, 422 |

- Signed-in endpoints return 401 without a valid token.
- Client endpoints need the `X-Client-ID` header. The portal does not: the
  supplier comes from the token.
- `limit` accepts 1 to 100. `supplier_id` looks like `SUP-001`.
- Send `X-Correlation-ID` (up to 64 letters, digits, `.`, `_` or `-`) to trace a
  request. It is returned on every response.

## Samples

`GET /api/v1/suppliers/SUP-008` as Nina, `X-Client-ID: northstar`

```json
{
  "supplier_id": "SUP-008",
  "legal_name": "Westquay Valves and Fittings",
  "country": "United Kingdom",
  "vessel_ids": ["VSL-N1"],
  "eligibility": { "eligible": false, "reasons": ["FINANCE_UNVERIFIED"] }
}
```

The same supplier as Ben, `X-Client-ID: bluewake`, is eligible, because BlueWake
has verified its bank details.

Nina asking for `X-Client-ID: bluewake` gets 403:

```json
{
  "error": {
    "code": "client_not_authorized",
    "message": "You do not have access to this client.",
    "correlation_id": "demo-123"
  }
}
```

## Try it in PowerShell

```powershell
$api = 'http://localhost:8000/api/v1'
function Get-Token($user) {
    $body = @{ user_id = $user } | ConvertTo-Json
    (Invoke-RestMethod "$api/demo/token" -Method Post -ContentType 'application/json' -Body $body).access_token
}
$nina = @{ Authorization = "Bearer $(Get-Token 'nina.northstar')"; 'X-Client-ID' = 'northstar' }
Invoke-RestMethod "$api/suppliers" -Headers $nina | Format-Table supplier_id, legal_name
Invoke-RestMethod "$api/purchase-transactions?limit=5" -Headers $nina | Format-Table

$sam = @{ Authorization = "Bearer $(Get-Token 'sam.supplier')" }
Invoke-RestMethod "$api/portal/transactions?limit=5" -Headers $sam | Format-Table
```

## Event contract

Published to the `erp.events` exchange. P0 accepts only `foundation.probe`.

```json
{
  "event_id": "7f0f6a52-3c1b-4a57-9d0e-0d6c6f3f5a11",
  "event_type": "foundation.probe",
  "version": 1,
  "client_id": "northstar",
  "occurred_at": "2026-12-29T10:00:00Z",
  "correlation_id": "demo-123",
  "payload": {}
}
```

A malformed message, unknown client or unknown type goes straight to `sync.dead`.
Other failures are retried until the third attempt, then go there too.
