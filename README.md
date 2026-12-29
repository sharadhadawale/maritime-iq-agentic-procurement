# Maritime Agentic ERP

A portfolio project: supplier onboarding, compliance and procurement for
maritime shipping companies. It combines conventional enterprise software with
one bounded AI agent. All companies, people and data are fictional.

**Current phase: P0, foundation.** There are no supplier features or AI features
yet. See [implementation status](docs/STATUS.md) for what has been verified.

## What P0 does

- FastAPI backend with signed tokens and server-side client (tenant) checks
- Angular screen with a dropdown that lists only authorised clients
- Health checks, JSON logs, correlation IDs and OpenTelemetry request spans
- A model gateway with an offline mock provider, so no paid API calls
- Docker Compose for MongoDB, SQL Server, RabbitMQ and PostgreSQL with pgvector

## Requirements

Windows PowerShell, Python 3.13 and Node.js 24.15 or later. Docker Desktop is
needed only for the databases and message broker.

## Run it

From the project folder:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup.ps1
docker compose up -d --wait   # optional in P0; needs Docker Desktop
.\scripts\start-api.ps1
```

In a second PowerShell window:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\start-web.ps1
```

Open <http://localhost:4200>. API documentation is at <http://localhost:8000/docs>.
Without Docker the app still runs, and the services show as unavailable.

## Try it

| Sign in as | Clients you should see |
|---|---|
| Nina North | Northstar Shipping |
| Ben Blue | BlueWake Maritime |
| Joan Verifier | Both |

## Test and package

```powershell
.\scripts\test.ps1       # lint, backend tests, frontend tests, production build
.\scripts\package.ps1    # creates dist\maritime-erp-P0.zip from committed files
```

## Documents

- [Architecture: HLD, LLD and data flow](docs/ARCHITECTURE.md)
- [API contract with sample inputs and outputs](docs/API.md)
- [Implementation status and limitations](docs/STATUS.md)
