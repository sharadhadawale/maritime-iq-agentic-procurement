# Architecture decision records

The ten decisions that shaped V3.3. Each names what was given up. Smaller choices are listed in
the [architecture](ARCHITECTURE.md#decisions). All ten are in force.

## ADR-01: The ERP core works without AI

**Context.** V3.2 put agents at the centre of onboarding. Approvals, payments and orders need
the same result every time, and must continue when a model provider is down.

**Decision.** Every business transaction is ordinary code with rules and two-person approval.
AI is a separate layer that reads and explains.

**Consequences.** A whole order makes no model call, and runs while the AI services are
stopped. The rules must be written and maintained by people.

**Rejected.** An agent that carries out workflow steps: hard to audit, costly, and able to
approve by mistake.

## ADR-02: One database per client

**Context.** Two competing shipping companies must never see each other's data.

**Decision.** Each client has its own MongoDB registry, SQL Server database and PostgreSQL
index, each with its own account. The API also checks the client in the signed token.

**Consequences.** A forgotten filter cannot leak data, because the account cannot open the
other database. Each schema change runs once per client, and many small clients would cost more.

**Rejected.** One database with a tenant column: cheaper, but one missing condition exposes
everything. Row-level security would be the next choice for hundreds of clients.

## ADR-03: Three kinds of database

**Context.** Supplier profiles vary in shape. Money and orders need strict transactions.
Search needs vectors.

**Decision.** MongoDB holds registry and documents, SQL Server holds procurement and
accounting, and PostgreSQL with pgvector holds the search index. Every record has one source of
truth.

**Consequences.** Each part suits its data, at the price of three systems to run and of
synchronisation between them. For a small product, one PostgreSQL database would do.

## ADR-04: Outbox and versions instead of distributed transactions

**Context.** A Contact Card is saved in MongoDB and must reach SQL Server and vessels.

**Decision.** The event is saved in the same transaction as the record. The worker publishes it
to RabbitMQ and repeats failures. Each target keeps the version it has applied, so repeated and
late events change nothing.

**Consequences.** Data arrives a moment later, and the Synchronisation screen shows what is
missing. Delivery is at least once. The result is the same as once.

**Rejected.** A two-phase commit across three products, and calling the targets directly
from the API, which would lose data in an outage.

## ADR-05: One agent with a fixed path

**Context.** V3.2 planned two agents. They needed the same tools, rights and limits.

**Decision.** One Maritime Procurement Intelligence Agent in LangGraph. Its path is fixed, with
one repair at most, two model calls and four tool calls. Limits are counted in code.

**Consequences.** Cost, time and behaviour have an upper bound, and the graph can be tested.
It cannot explore a question that needs many steps.

**Rejected.** Agents that call each other, and an open loop in which the model decides when to
stop.

## ADR-06: Rules choose the cheapest reliable route

**Context.** Most questions, such as a supplier's status, have an exact answer in a database.

**Decision.** Ordered rules send a question to a refusal, a lookup, a calculation, one search or
the agent.

**Consequences.** Simple questions are exact, fast and free. Unusual wording can take the wrong
route; the [benchmark](BENCHMARK.md) measures how often. Sending every question to the agent
needs about three times as many model calls.

**Rejected.** A model as router: it understands more wording, but adds cost, time and an
uncertain step to every question. Worth testing for questions that no rule fits.

## ADR-07: Code decides, the model words

**Context.** A language model can be wrong, or be misled by text inside a document.

**Decision.** Rules check eligibility, calculate scores and choose the recommendation before a
model is asked. The answer may only explain it. Each claim needs a source, and its quotes,
numbers and names are compared with that source.

**Consequences.** A model that obeys an attacker cannot change the result. Good sentences are
sometimes removed because the check is a plain comparison.

## ADR-08: Hybrid search, with the live records as permission

**Context.** Questions contain exact codes such as `FICT-MTA-7120` as well as free wording.

**Decision.** Search by meaning and by words, joined by reciprocal rank fusion. The words count
1.5 times, because that ordered passages better in the tests. Which documents may be read comes
from the live records in every search, not from the index.

**Consequences.** Withdrawn access works at once. Keyword search alone orders these small test
sets a little better, but relies on the user knowing the document's words.

**Rejected.** Reranking with a cross-encoder: better order, nothing more found, 0.8 s slower.

## ADR-09: MCP server with eight read-only tools

**Context.** The agent needs ERP data, and so may other programs.

**Decision.** Eight narrow, typed tools, with a short-lived token of the person who asks. There
is no general SQL tool and none that writes.

**Consequences.** One place checks, limits and records access. Opening a connection for each
call costs about 40 ms. That is accepted, because the calls of one question are few.

## ADR-10: The offline model is the default

**Context.** The project must run anywhere without a key, cost or data leaving the computer.

**Decision.** The default is a mock that writes answers by rules. The same rules answer if
Claude fails or the daily limit is reached.

**Consequences.** Every test can be repeated for free. The quality of a real model's answers is
**not known** until the [prepared run](EVALUATION.md#run-it-with-the-real-claude-api) is done.

## ADR-11: No trained model for late deliveries

**Context.** P5 asked for machine learning, if the data supports it. Each client has 50 synthetic
deliveries, about 11 of them late.

**Decision.** The limits for accepting a model were committed before it was measured. It failed for
both clients, so the supplier's own late rate answers, with its range.

**Consequences.** Nothing has to be retrained or supervised. The training code stays and refuses by
itself until there is enough history. The ERP must first record when orders arrive.

**Rejected.** Pooling both clients' records: 100 instead of 50, but it breaks their separation.
