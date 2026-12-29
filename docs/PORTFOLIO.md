# Portfolio summary

**Maritime Agentic ERP V3.3**: supplier onboarding, compliance and procurement for shipping
companies, with one AI agent that can only read. A personal project with fictional data. It runs
on one computer in Docker.

## The problem

A shipping company must know that a supplier is approved, insured and able to deliver before the
ship sails. The facts are spread over a registry, accounting, certificates and quotations.
Several companies share the same suppliers, but must not see each other's prices.

## The solution

- **An ERP core without AI.** Two people approve each supplier, bank account and order. Changes
  reach purchasing, accounting and vessels through a message queue, even after an outage.
- **Documents as evidence.** Certificates and quotations are read, also by OCR. Each value
  shows its page, and a person confirms it.
- **One bounded agent.** It answers questions that combine suppliers, scores and documents.
  Rules make the recommendation, every statement has a source, and no tool can write.

**Built with:** Python, FastAPI, Angular, MongoDB, SQL Server, PostgreSQL with pgvector,
RabbitMQ, LangGraph, Model Context Protocol, OpenTelemetry, Docker.

![Master architecture](diagrams/00-master-architecture.svg)

## Resume bullets

Every number comes from the [benchmark](BENCHMARK.md) or the [status](STATUS.md). All were
measured on one computer, with synthetic data and an offline model.

- Designed and built a multi-tenant procurement ERP with FastAPI, Angular, MongoDB, SQL Server
  and RabbitMQ, giving each client its own databases and accounts; all 22 cross-client search
  attempts in the benchmark returned nothing.
- Built event-driven synchronisation with a transactional outbox, retries and versioned
  updates that recovers without data loss when SQL Server and RabbitMQ are stopped in the
  automated stack validation.
- Limited AI to one read-only LangGraph agent with eight MCP tools and hard budgets of two model
  and four tool calls; complete supplier-to-order workflows ran with zero model calls.
- Designed rule-based routing that made 37 model calls for 61 benchmark questions, against 119
  for an agent-only baseline run on the same questions with an offline model.
- Built permission-aware hybrid retrieval with pgvector and keyword search that placed every
  labelled passage among the first five results for 22 benchmark questions.
- Developed a document pipeline with OCR and page-level evidence that read 65 of 77 fields from
  15 previously unseen synthetic documents, filled in none wrongly and left the rest to a reviewer.
- Created an evaluation of 275 labelled questions with held-out sets fixed before the first
  measurement; it exposed four wrong ERP answers, which were fixed and are now regression tests.
- Added OpenTelemetry tracing across API, agent, MCP server, worker and databases, and used load
  tests to find and fix a fault that hid older RFQs from the assistant.
- Evaluated a scikit-learn model for late deliveries with walk-forward tests against a baseline and
  acceptance limits fixed in advance; rejected it on 100 synthetic deliveries and kept the baseline.

## What not to say

| Do not say | Because |
|---|---|
| "In production", "used by shipping companies" | It has only run on one computer |
| "Cut AI cost by 45%" | Tokens were estimated, and no model was paid for |
| "Claude answers with x% accuracy" | The real model has not been measured |
| "Predicts late deliveries with machine learning" | The model was [refused](PREDICTION.md). A simple rate answers |
| "Handles x users" | A laptop load test compares settings. It is not a capacity |
| "Secure" or "penetration-tested" | The [security assessment](SECURITY.md) is the author's own |

More: [demonstration script](DEMO.md), [interview questions](INTERVIEW.md),
[decision records](DECISIONS.md).
