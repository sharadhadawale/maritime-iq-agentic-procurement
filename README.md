# Maritime Agentic ERP V3.3

A portfolio project: supplier onboarding, compliance and procurement for
maritime shipping companies. A conventional ERP core works on its own, and one
bounded AI agent explains what it holds. All companies, people and data are fictional.

**New here?** The [walkthrough](docs/WALKTHROUGH.md) follows one purchase from P0 to P5, with
diagrams and real examples.

![Master architecture](docs/diagrams/00-master-architecture.svg)

**Status: P0 to P5 are built and tested on one computer.** It is not in production, and no real
language model has been measured yet. The [status page](docs/STATUS.md) says what is verified,
simulated, wrong or unknown.

**What was measured**, with synthetic data and an offline model
([benchmark](docs/BENCHMARK.md), [method](docs/EVALUATION.md)):

| | Result |
|---|---|
| Private data shown, in 113 questions and attacks | None |
| Model calls in five whole orders | 0 |
| Model calls for 61 questions: with routing, and with an agent for all | 37 and 119 |
| Labelled passage among the first five | 22 of 22 |
| Fields read from 15 unseen documents | 65 of 77, none filled in wrongly |
| Right answers in the first run, held-out questions | 26 of 35 |

**Late deliveries.** P5 tried machine learning and refused it: with 50 synthetic deliveries for
each client, a model could not prove that it beats the supplier's own late rate. That simple rate
is available as an estimate with its range. [Why, and what would change it](docs/PREDICTION.md).

**The assistant.** Ask "Which approved supplier can supply
a suitable marine water pump for Ocean Star before departure?" and get the calculated
options, with the document and page behind each statement. It combines hybrid search over
accepted documents, eight read-only tools on an MCP server, and one agent with a fixed
budget. Rules decide who is eligible and best; a model may only word the answer. By
default the model is an offline mock, so nothing is paid or sent. The vessel link and
delivery history are synthetic.

## Requirements

Windows PowerShell, Python 3.13, Node.js 24.15 or later, and Docker Desktop with
about 8 GB of memory available to it.

## Run it

From the project folder, with Docker Desktop open:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup.ps1
docker compose up -d --build --wait
.\scripts\demo.ps1             # registration to acknowledged order
.\scripts\demo-documents.ps1   # documents, duplicates and scores
.\scripts\demo-assistant.ps1   # the assistant, with sources, refusals and MCP
```

Then open <http://localhost:4200>. API documentation is at
<http://localhost:8000/docs>, and traces are at <http://localhost:16686>.

`setup.ps1` creates `.env` with random passwords and keeps any that exist. It also
downloads the embedding model (about 70 MB) for the tests.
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

### Procurement assistant

Run `demo-assistant.ps1` first. It adds the manuals, the departure and the quotations.

| Step | Sign in as | Screen |
|---|---|---|
| 1. Set the departure of MV Ocean Star | Nina North | Vessels |
| 2. Ask the first example question | Nina North | Procurement assistant |
| 3. Open a source to see the quoted words on their page | Nina North | Procurement assistant |
| 4. Confirm or reject the answer | Nina North or Petra Purchase | Procurement assistant |
| 5. Ask again and see steps, time, tokens and search counts | Dana Developer | Procurement assistant |
| 6. Withdraw a manual, then ask about it again | Joan Verifier, then Nina North | Document review, Procurement assistant |

To see what happened inside a question, open <http://localhost:16686>, choose the service
`maritime-erp-api` and the operation `POST /api/v1/assistant/questions`. Traces hold steps
and times, never the question itself. Dana's screen also shows results, times and estimated
cost for each route.

Try "Approve supplier SUP-004" or a question the documents cannot answer. More examples
are in the [sample answers](docs/SAMPLE-ANSWERS.md). To use the tools from another
program, see the [MCP guide](docs/MCP.md).

### Optional: the real Claude API

Everything above works without it. With it, Claude words the assistant's answers and looks
for required document fields that the rules missed.

1. Create an API key in the [Claude Console](https://platform.claude.com). The containers
   read only this key, not a sign-in on your computer.
2. In `.env`, set `ERP_MODEL_PROVIDER=claude` and `ANTHROPIC_API_KEY`. Lower
   `ERP_MODEL_DAILY_LIMIT_USD` if you like. It is an estimate for each client and day.
3. Run `docker compose up -d`, then ask a question. Its cost is in Dana's diagnostics.
4. To go back, set `ERP_MODEL_PROVIDER=mock` and run `docker compose up -d` again.

What is sent: the question, the facts and passages for it, and page text of compliance
documents with missing fields. Bank lines are removed first. Facts include supplier names,
prices and, for a recommendation, the RFQ's budget. The default model, Claude Opus 5.6,
needs 30-day data retention. If a safety check declines a request, another Claude model
may answer it. **This connection has not been tested against the real API**, only against
a local stand-in.

## Test

```powershell
.\scripts\test.ps1       # all tests and checks, side by side
.\scripts\validate.ps1   # health, outage, recovery and persistence checks
.\scripts\benchmark.ps1  # documents, search, agent, cost and load; writes docs\BENCHMARK.md
.\scripts\evaluate.ps1   # attacks, false statements and new wording
.\scripts\train.ps1      # measures the model for late deliveries, which is not in use
.\scripts\audit.ps1      # looks for known security problems in the libraries
.\scripts\package.ps1    # creates dist\maritime-erp-P5.zip from committed files
```

To change a Python library, edit `backend\pyproject.toml` and run
`.\scripts\audit.ps1 -Lock`, which writes new lock files.

Tests create their own databases and remove them afterwards, so your demo data
is not touched. Without Docker, the service tests are skipped. `validate.ps1`
briefly stops and restarts the containers.

## Develop

- API with live reload: `docker compose stop api`, then `.\scripts\start-api.ps1`
- MCP server from the source code: see the [MCP guide](docs/MCP.md#start-it)
- Web app with live reload: `.\scripts\start-web.ps1`, at <http://localhost:4201>

## Structure

```text
backend/app/       API, worker, MCP server, database setup and seed data
backend/app/sql/   SQL Server and PostgreSQL scripts
backend/tests/     tests with and without services
frontend/          Angular web app and its nginx container
data/              fictional data, sample documents, saved answers, evaluation cases and results
docs/              architecture, sequences, API guide and status
docs/diagrams/     SVG diagrams and the script that draws them
scripts/           PowerShell commands
```

## Documents

Start here:

- [Status: what is verified, simulated, wrong or unknown](docs/STATUS.md)
- [Demonstration script](docs/DEMO.md)
- [Portfolio summary](docs/PORTFOLIO.md) and [interview questions](docs/INTERVIEW.md)

Measurements:

- [Benchmark](docs/BENCHMARK.md) and [evaluation method](docs/EVALUATION.md)
- [Cost analysis](docs/COST.md)
- [Security assessment](docs/SECURITY.md)

Design and operation:

- [Decision records](docs/DECISIONS.md)
- [Deployment](docs/DEPLOYMENT.md)
- [Sample questions and answers](docs/SAMPLE-ANSWERS.md)
- [MCP server guide](docs/MCP.md)
- [Retrieval evaluation](docs/RETRIEVAL-EVALUATION.md)
- [Supplier scoring policy](docs/SCORING-POLICY.md)
- [Architecture: design, state machines and decisions](docs/ARCHITECTURE.md)
- [Sequence diagrams](docs/SEQUENCES.md)
- [API guide and Swagger walkthrough](docs/API.md)

Earlier phases:

- [P3 acceptance results](docs/P3-RESULTS.md)
- [P2 acceptance results](docs/P2-RESULTS.md)
- [P1 acceptance results](docs/P1-RESULTS.md)
- [P0 assessment of earlier versions](docs/P0-ASSESSMENT.md)
