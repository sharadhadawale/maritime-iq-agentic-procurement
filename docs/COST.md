# Cost analysis

**No model has been paid for yet.** Calls are counted from real runs with the offline model.
Tokens and dollars are estimates. The current numbers are in the
[benchmark](BENCHMARK.md#cost).

## How it was compared

All three runs used the same 61 questions, computer, documents and offline model:

| Run | What it does |
|---|---|
| Selective routing | The design: rules choose the cheapest reliable route |
| The same questions again | Asked a second time, so stored answers can be used |
| Agent for every question | A simulated baseline: the router is replaced, and each question goes through the whole agent |

The baseline was really run, with the same limits, stored answers and tools. It is called
simulated because nobody would build exactly this. It is the design that V3.2 pointed to.

## What it shows

- **Routing is the largest saving.** The baseline needs about three times as many model
  calls. The estimated cost is about half as large with routing, not a third, because the
  questions that remain are the long ones.
- **A stored answer costs nothing.** All but one of the model calls disappear when nothing
  has changed. How often real users ask the same question is unknown.
- **Business transactions use no model.** Five whole orders, from registration to
  acknowledgement, made no call.
- **Reading the same file twice is avoided.** It is refused for the same supplier, and the
  earlier result is used for another one. Reading uses rules and OCR here, so this saves time,
  not model cost.

## How a call is estimated

Text length divided by four gives the tokens. They are multiplied by the listed prices of
Claude Opus 5.6: 4 USD for a million tokens in, and 20 USD out.

This leaves out:

- **Thinking**, which is billed as output. The real cost will be higher.
- **Real answers**, which may be longer or shorter than the mock's.
- **Everything else**: servers, databases, and the time of people who review.

## Limits that hold whatever the estimate

| Limit | Value |
|---|---|
| Model calls for one question | 2, or 1 for a document question |
| Text in and out for one question | 16,000 and 8,000 tokens |
| Cost for each client and day | 2 USD. After that, rules answer |

With the real API, the daily limit uses the token counts that the provider reports. A call
that times out reports none, so it is missing.

## What must not be claimed

"Selective routing halves the cost" is **not** shown. What is shown: on 61 questions of my own,
with an offline model, it made about a third of the model calls of an agent-only design. A
percentage in dollars needs the real model, real questions and an invoice.
