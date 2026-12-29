# Maritime Agentic ERP V3.3

A portfolio project: supplier onboarding, compliance and procurement for
maritime shipping companies. A conventional ERP core works on its own, and one
bounded AI agent is added later. All companies, people and data are fictional.

![Master architecture](docs/diagrams/00-master-architecture.svg)

**Current phase: P0, foundation.** Two isolated clients, test data and a verified
local stack. There are no onboarding screens and no AI features yet.

## Requirements

Windows PowerShell, Python 3.13, Node.js 24.15 or later, and Docker Desktop with
about 6 GB of memory available to it.

## Run it

From the project folder, with Docker Desktop open:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup.ps1
docker compose up -d --build --wait
.\scripts\start-web.ps1
```

Open <http://localhost:4200>. API documentation is at <http://localhost:8000/docs>.
`setup.ps1` creates `.env` with random passwords and keeps any that exist.

Stop with `docker compose stop`. Your data stays in Docker volumes.

To change API code with automatic reload, run `docker compose stop api` and then
`.\scripts\start-api.ps1`.

## Try it

| Sign in as | Can use |
|---|---|
| Nina North | Northstar Shipping |
| Ben Blue | BlueWake Maritime |
| Joan Verifier | Both clients, but not their purchases |
| Sam Supplier | Own portal transactions for both clients (API only) |
| Bea Supplier | Own portal transactions for Northstar (API only) |

The [API guide](docs/API.md) has PowerShell examples.

## Test

```powershell
.\scripts\test.ps1       # all tests; service tests are skipped if Docker is off
.\scripts\validate.ps1   # health, outage, recovery and persistence checks
.\scripts\package.ps1    # creates dist\maritime-erp-P0.zip from committed files
```

`validate.ps1` briefly stops and restarts the containers.

## Structure

```text
backend/app/       API, worker, database setup and seed data
backend/tests/     tests with and without services
frontend/          Angular web app
data/              fictional data set and 30 sample documents
docs/              architecture, assessment, status and backlog
docs/diagrams/     SVG diagrams and the script that draws them
infra/             PostgreSQL set-up, used from P3
scripts/           PowerShell commands
```

## Documents

- [P0 readiness and status](docs/STATUS.md)
- [Architecture reference: HLD, LLD and decisions](docs/ARCHITECTURE.md)
- [Assessment of earlier versions and gap analysis](docs/P0-ASSESSMENT.md)
- [API contract](docs/API.md)
- [P1 backlog](docs/P1-BACKLOG.md)
