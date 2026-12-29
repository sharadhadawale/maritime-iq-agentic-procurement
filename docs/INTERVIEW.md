# Interview questions and answers

Based on what is in this repository. Say "I built and measured this locally with synthetic
data", because that is the case. Numbers are in the [benchmark](BENCHMARK.md) and the
[status](STATUS.md).

## Senior level

**1. Describe the system in one minute.**
It connects shipping companies with approved suppliers. A supplier is registered, verified and
approved by two people, then synchronised to each client's purchasing, accounting and vessels.
Clients send RFQs, compare quotations and issue orders. That core is ordinary code. On top is an
assistant that answers questions from the ERP and from accepted documents, with sources. It can
only read.

**2. Why not let the agent approve suppliers?**
An approval must be repeatable, explainable and made by a responsible person. A model gives
none of these guarantees. So rules check, two people decide, and the agent has no tool that
writes. Even a model that obeys an attacker cannot approve anything.

**3. How do you keep two clients apart?**
At several levels. The signed token lists a user's clients, and the API refuses others. Each
client has its own databases, and each account can open only its own. Search uses one index per
client. Cache keys include the client. Tests try to cross each boundary with the real accounts.

**4. MongoDB is updated but SQL Server is down. What happens?**
The Contact Card and its event are saved in one MongoDB transaction. The worker publishes the
event and repeats it with growing delays. Purchasing and Accounting have separate transactions
and receipts, so only the missing one is repeated. A user sees the delay on the Synchronisation
screen. The stack validation stops SQL Server and RabbitMQ to prove it.

**5. Is that exactly-once delivery?**
No. It is at least once, with an effect that does not repeat. Each target stores the version it
applied and ignores the same or an older one. A list of event IDs would stop repeats, but not an
old event that arrives late.

**6. How does the search work?**
Accepted documents are cut into passages of up to 300 tokens that never cross a page. A question
is searched by meaning, with a local embedding model, and by words. Reciprocal rank fusion joins
both lists, and the words count 1.5 times. Up to five passages go to the answer.

**7. Why hybrid, if keyword search did better in your benchmark?**
On these small sets it did order passages slightly better, because the questions share words
with the documents. Both found every labelled passage among the first five, and all five are
used. Semantic search is there for users who do not know the document's words. With real
questions I would measure it again, and drop it if it did not help.

**8. What if someone loses access to a document?**
The list of permitted documents comes from the live records and is part of each search query. A
withdrawn document is therefore gone at once, even before the index is cleaned. Stored answers
that cite it are deleted.

**9. How do you stop invented answers?**
Every claim must cite a fact or passage. Code checks that the quote is there word for word and
that numbers and names match. A failed claim gets one repair, then it is removed. If nothing is
left, the assistant says that it cannot answer. This does not catch everything: a double
negation still passes.

**10. How is a document read?**
PyMuPDF reads pages with text, and Tesseract those without. Rules fill the fields, each with
its page and line. Unclear values, such as `03/04/2026`, stay empty. A person reviews every
document. On 15 documents with new wording, the rules missed 12 of 77 values and filled in none
wrongly.

**11. What did testing under load show?**
It found a real fault: the assistant only knew the newest 200 RFQs, so older ones disappeared
after many were created. It also showed that questions which search stop gaining at about five
callers, because all services share one processor. It was one laptop, so it says nothing about production.

**12. How do you find the cause of a slow answer?**
One trace runs from the API through each agent step and tool call into the MCP server and the
databases. It holds names, counts and times, never questions or prices. The same correlation ID
is in the logs and the response.

## Principal level

**1. When is an agent the wrong choice?**
Whenever the answer can be calculated or looked up. Here rules route those questions away, and
a whole order uses no model at all. The agent remains for questions that combine
suppliers, documents and dates. Even there, code makes the recommendation, and the model only
words it.

**2. What did selective routing save?**
For the same 61 questions, it made 37 model calls, and an agent for every question made 119. By
estimated tokens that is about 45% less. I ran both, but with an offline model, on my own mix of
questions. So I claim fewer calls on this benchmark, not a saving in money. A real claim needs
real traffic and the provider's invoice.

**3. How far can you trust your evaluation?**
Only so far. I froze the labels in a commit before the first run, and I report that first
run separately. After I fixed what it showed, those questions no longer count as independent.
One person wrote the system and the questions, the sets are small, and all checks are automatic.
Next I would have purchasing staff write questions and judge the saved answers.

**4. Your filter missed every new attack. Why ship it?**
Because nothing depends on it. It removes noise. I measured it so that nobody mistakes it for
protection. What protects the result is that the tools only read, that code decides, and that the
output is checked. I tested the worst case: a model that fully obeys the attacker.

**5. Why three kinds of database?**
Each has a reason: varied registry records, strict purchasing transactions, and vectors. The
price is synchronisation, which is much of this project's code. For a new product with one
team, I would start with PostgreSQL alone and split it when a real need appeared.

**6. How would this reach 500 clients?**
A database per client gives strong separation, but 500 structure changes and connection pools
are a burden. I would keep it for large clients and put small ones into shared databases with
row-level security. Tenant context is already passed explicitly, so most business code would
stay. Routing and creating databases would have to be rebuilt.

**7. What breaks first under load?**
In the local test, the agent's questions: they gained almost nothing beyond five callers, and
took about 7 seconds at 20. Each uses several tools, a search and an embedding, with one API and
one MCP process on a shared processor. I would run several of each first. After that I would look
at the connections: each tool call opens a new one to the MCP server, about 40 ms. I have not
changed it, because the real model's time would be far longer.

**8. How do you control the cost of a model?**
First, by not calling it. Then by fixed limits: two calls for a question, limits on input and
output, a stored answer for an identical context, and a daily amount for each client. I found
that a cut-off answer had been counted as free, so the limit was too generous. Now the
provider's own numbers are recorded before the answer is checked.

**9. What would you do before production?**
Real sign-in first, then TLS, a secret store, and backups with a tested restore. After that a run
with the real model, judged by people, and a load test on the target hardware. The
[deployment plan](DEPLOYMENT.md#what-production-would-need) has the whole list.

**10. What would you do differently?**
Write the held-out questions with somebody else. Mine share my way of thinking. I would also
build tracing in the first phase: it would have shown earlier where the time went.

**11. Why MCP, if you own both sides?**
Partly to have one controlled door for other programs: typed tools, a token for each user, limits
and records. It costs a network call. Simple facts therefore call the same code directly, and
keep working when the MCP server is down.

**12. Would you replace the rules with machine learning?**
I tried it for late deliveries, and refused the model. I committed the limits first: 200
predictions with 50 late, 5% better than the baseline, not by chance, and calibrated. With 50
synthetic deliveries for each client it was 25% worse for one. For the other it looked 11% better,
but the plausible range was from 27% worse to 39% better. The same rule accepted all 20 larger
simulated histories that contained a pattern, so it can also say yes. The supplier's own late rate
now answers, with its range, and changes no decision. The first real step is not a model: the ERP
must record when orders arrive. [Details](PREDICTION.md)

## Questions to expect about limits

| Question | Honest answer |
|---|---|
| Has a real language model been used? | Not yet, only a local stand-in. The run is prepared and has a cost limit |
| Is it in production? | No. It runs locally in Docker |
| Is the vessel link real? | No, it is simulated, including going offline |
| Has anybody else tested it? | No. The security assessment is my own |
