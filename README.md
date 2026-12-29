# Maritime Agentic ERP V3.3

A portfolio project: supplier onboarding, compliance and procurement for
maritime shipping companies. A conventional ERP core works on its own, and one
bounded AI agent is added later. All companies, people and data are fictional.

![Master architecture](docs/diagrams/00-master-architecture.svg)

**Current phase: P2, supplier documents and scoring.** On top of the P1 core, from
registration to an acknowledged purchase order, the ERP now reads supplier
documents, asks a person to check them, finds possible duplicate suppliers and
scores eligible quotations by fixed rules. No language model is needed. The vessel
link and delivery history are synthetic, and no payments are made.

## Requirements

Windows PowerShell, Python 3.13, Node.js 24.15 or later, and Docker Desktop with
about 6 GB of memory available to it.

## Run it

From the project folder, with Docker Desktop open:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup.ps1
docker compose up -d --build --wait
.\scripts\demo.ps1             # registration to acknowledged order
.\scripts\demo-documents.ps1   # documents, duplicates and scores
```

Then open <http://localhost:4200>. API documentation is at
<http://localhost:8000/docs>.

`setup.ps1` creates `.env` with random passwords and keeps any that exist.
Each demo prints its steps. You can run them again: each run registers a new
fictional company.

Stop with `docker compose stop`. Your data stays in Docker volumes.

## Walk through it in the browser

Choose a user, then a client. Each user sees only the screens for their job.

| Step | Sign in as | Screen |
|---|---|---|
| 1. Send a registration | Nina North | Register supplier |
| 2. Verify it | Joan Verifier | Supplier approval |
| 3. Approve it | Arun Approver | Supplier approval |
| 4. Save contact details and vessels | Nina North | Contact Card |
| 5. Enter a `FICT-` bank reference | Fay Finance | Contact Card |
| 6. Verify it | Finn Finance | Accounting |
| 7. Send an RFQ | Nina North | RFQs and quotations |
| 8. Send a quote | The new supplier, "(portal)" | Supplier Portal |
| 9. Compare and create an order | Nina North | RFQs and quotations |
| 10. Approve it | Petra Purchase | Purchase orders |
| 11. Acknowledge it | The new supplier, "(portal)" | Supplier Portal |

Nina's **Synchronisation** screen shows each step reaching the other systems.
On **Vessels**, take a vessel offline to watch deliveries wait and then arrive.
Ben, Paul, Gia and Gus do the same jobs for BlueWake.

### Documents and scoring

Run `demo-documents.ps1` first, so there is something to look at. Sample files to
upload are in [`data/supplier-documents`](data/supplier-documents).

| Step | Sign in as | Screen |
|---|---|---|
| 1. Upload `13-incomplete-certificate.pdf` for SUP-002 | Nina North | Documents |
| 2. See the evidence, correct the gaps, accept or reject | Joan Verifier, then choose Northstar | Document review |
| 3. Compare SUP-001 with SUP-006 | Joan Verifier | Duplicate suppliers |
| 4. Send an RFQ with a mandatory requirement | Nina North | RFQs and quotations |
| 5. Upload a quotation for it, then accept it | Nina North, then Petra Purchase | Documents |
| 6. Compare the offers and calculate scores | Nina North | Supplier evaluation |

In the demo's "Cooling water pumps" RFQ, the cheapest supplier is excluded because
its pump misses the mandatory pressure. The
[scoring policy](docs/SCORING-POLICY.md) explains every number.

### Optional: Claude for missing fields

The default model is a mock that fills nothing. To let Claude look for required
fields that the rules missed, set `ERP_MODEL_PROVIDER=claude` and
`ANTHROPIC_API_KEY` in `.env`, then run `docker compose up -d`. Page text of
compliance documents then goes to the Claude API, without bank lines, and costs
money. The default model, Claude Opus 5.6, needs 30-day data retention. If a safety
check declines a request, another Claude model may answer it. This connection has
not been tested against the real API.

## Test

```powershell
.\scripts\test.ps1       # all tests and checks, side by side
.\scripts\validate.ps1   # health, outage, recovery and persistence checks
.\scripts\package.ps1    # creates dist\maritime-erp-P2.zip from committed files
```

Tests create their own databases and remove them afterwards, so your demo data
is not touched. Without Docker, the service tests are skipped. `validate.ps1`
briefly stops and restarts the containers.

## Develop

- API with live reload: `docker compose stop api`, then `.\scripts\start-api.ps1`
- Web app with live reload: `.\scripts\start-web.ps1`, at <http://localhost:4201>

## Structure

```text
backend/app/       API, worker, database setup and seed data
backend/app/sql/   SQL Server scripts
backend/tests/     tests with and without services
frontend/          Angular web app and its nginx container
data/              fictional data, sample documents and extracted JSON
docs/              architecture, sequences, API guide and status
docs/diagrams/     SVG diagrams and the script that draws them
infra/             PostgreSQL set-up, used from P3
scripts/           PowerShell commands
```

## Documents

- [P2 acceptance results and limitations](docs/STATUS.md)
- [Supplier scoring policy](docs/SCORING-POLICY.md)
- [Architecture: design, state machines and decisions](docs/ARCHITECTURE.md)
- [Sequence diagrams](docs/SEQUENCES.md)
- [API guide and Swagger walkthrough](docs/API.md)
- [P1 acceptance results](docs/P1-RESULTS.md)
- [P0 assessment of earlier versions](docs/P0-ASSESSMENT.md)
