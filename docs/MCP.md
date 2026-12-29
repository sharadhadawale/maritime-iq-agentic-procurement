# MCP server guide

The server offers eight read-only procurement tools over the
[Model Context Protocol](https://modelcontextprotocol.io), with the official Python
SDK and its Streamable HTTP transport. The assistant uses it like any other client.

| | |
|---|---|
| Address | `http://localhost:8100/mcp` |
| Health | `http://localhost:8100/health/live` |
| Sign-in | A bearer token from `POST /api/v1/mcp-token`, for one user and one client |
| Session | None. Each request is complete in itself |

## Start it

It starts with the other services: `docker compose up -d --build --wait`. To run it
from the source code instead:

```powershell
docker compose stop mcp
cd backend
..\.venv\Scripts\python.exe -m app.mcp_server
```

## Connect a client

Get a token first. It is valid for the time in `ERP_JWT_TTL_MINUTES` and does not
open the ERP API, just as an API token does not open the tools.

```powershell
$api = 'http://localhost:8000/api/v1'
$body = @{ user_id = 'nina.northstar' } | ConvertTo-Json
$user = (Invoke-RestMethod "$api/demo/token" -Method Post -ContentType 'application/json' -Body $body).access_token
$headers = @{ Authorization = "Bearer $user"; 'X-Client-ID' = 'northstar' }
$token = (Invoke-RestMethod "$api/mcp-token" -Method Post -Headers $headers).access_token
```

Most clients accept a configuration of this kind. Keep the token out of files that
you commit.

```json
{
  "mcpServers": {
    "maritime-erp": {
      "type": "http",
      "url": "http://localhost:8100/mcp",
      "headers": { "Authorization": "Bearer PASTE_TOKEN_HERE" }
    }
  }
}
```

From Python, with the SDK's own client:

```python
import asyncio, httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

async def main(token):
    async with (
        httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http,
        Client(streamable_http_client("http://localhost:8100/mcp", http_client=http)) as client,
    ):
        print([tool.name for tool in (await client.list_tools()).tools])
        found = await client.call_tool("supplier_lookup", {"supplier": "SUP-001"})
        print(found.structured_content)
```

The tests use this client. Other MCP clients have not been tried.

## Tools

| Tool | Arguments | Returns |
|---|---|---|
| `supplier_lookup` | `supplier` (ID or name) | Status, eligibility and reasons |
| `eligible_supplier_list` | `vessel_id`? | Eligible and not eligible suppliers, with reasons |
| `supplier_score` | `rfq_id` | The fixed scores, ranks and open checks |
| `quote_lookup` | `rfq_id` | Quotations side by side, with sources |
| `procurement_history` | `supplier_id`?, `vessel_id`?, `item`?, `limit`? | Totals, deliveries and the latest purchases |
| `search_evidence` | `query`, `supplier_ids`?, `kinds`?, `rfq_id`?, `limit`? | Up to 10 passages with document, version and page |
| `fetch_evidence` | `document_id`, `page` | One page of an accepted document |
| `vessel_supplier_assignment_lookup` | `vessel_id` | Assigned suppliers and the vessel's own copy |

`?` means optional. Every tool has a typed input and output schema, which
`tools/list` returns.

## What protects it

- **The client comes from the token.** No tool has a client argument, and an unknown
  argument is refused instead of ignored.
- **Each call is checked again** for role, client and supplier relationship. Only
  client roles have tools. JCDS and supplier users have none.
- **Another client's record looks missing**, as everywhere in the ERP.
- **Fixed result fields.** Bank references, tax numbers and contact details are not
  in any result.
- **No way to write.** There is no tool for SQL, approval, bank details, payments or
  orders.
- **Limits and audit.** 60 calls a minute per user. Each call is recorded with user,
  tool, outcome and time for 7 days, without the arguments' text.
- The server accepts only known host names, against DNS rebinding.
