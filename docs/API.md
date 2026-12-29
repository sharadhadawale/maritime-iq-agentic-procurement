# API contract (P0)

The generated OpenAPI schema is at `/docs` and `/openapi.json`.

| Method and path | Needs | Success | Failures |
|---|---|---|---|
| `GET /health/live` | nothing | 200 | none |
| `GET /health/ready` | nothing | 200 | 503 with the same body format |
| `GET /api/v1/me` | token | 200 | 401 |
| `GET /api/v1/client-context` | token, `X-Client-ID` | 200 | 400, 401, 403 |
| `GET /api/v1/demo/users` | local or test only | 200 | 404 in production |
| `POST /api/v1/demo/token` | local or test only | 200 | 404, 422 |

Send `X-Correlation-ID` (up to 64 letters, digits, `.`, `_` or `-`) to trace a
request. Otherwise one is generated. It is returned on every response.

## Samples

Sign in: `POST /api/v1/demo/token`

```json
{ "user_id": "nina.northstar" }
```

```json
{ "access_token": "<signed token>", "token_type": "bearer" }
```

Choose a permitted client: `X-Client-ID: northstar`

```json
{ "id": "northstar", "name": "Northstar Shipping (fictional)" }
```

Choose another company's client: `X-Client-ID: bluewake` returns 403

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
$body = @{ user_id = 'nina.northstar' } | ConvertTo-Json
$token = (Invoke-RestMethod "$api/demo/token" -Method Post -ContentType 'application/json' -Body $body).access_token
Invoke-RestMethod "$api/client-context" -Headers @{ Authorization = "Bearer $token"; 'X-Client-ID' = 'northstar' }
```
