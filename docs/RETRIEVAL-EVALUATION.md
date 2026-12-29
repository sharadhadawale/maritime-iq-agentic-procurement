# Retrieval evaluation

**Update from P4:** [more questions](#more-questions-in-p4) confirm the choices below. The
rest of this page is the record of P3. The [evaluation](EVALUATION.md) covers whole answers.

Measured on 29 December 2026 with the application's own code, the real local embedding
model and a real PostgreSQL database. Repeat it with:

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_retrieval.py            # add --rerank to try reranking
```

**Read this first.** The test set is small: 30 questions about 18 synthetic files, all
written for this project. One question more or less is noise. The results are good enough
to choose starting values and to find mistakes. They do not predict results on real
supplier documents.

## Method

- 24 questions have one correct passage. "Found" means that a passage from the right
  document with the expected words is in the results.
- MRR (mean reciprocal rank) also counts the position: 1.0 means always first.
- 6 questions have no answer in the documents, to test refusal.
- The two pump manuals have almost the same sentences with different numbers. This is
  the hard case: the wrong manual gives a wrong number.

## Choices

| Setting | Tried | Chosen | Why |
|---|---|---|---|
| Passage size and overlap, in tokens | 600/100, 300/50, 200/40, 120/20 | **300/50** | Best order (MRR 0.89), and 24 of 24 found. 600/100, the suggested start, also finds 24, but the embedding model reads at most 512 tokens at once |
| Method | Semantic, keyword, hybrid | **Hybrid** | MRR 0.89, against 0.80 and 0.85 |
| Candidates per method | 3, 5, 10, 20 | **10** | 5, 10 and 20 give the same result; 10 leaves room for more documents |
| Passages given to the answer | 1, 3, 5 | **5** | 20, 23 and 24 of 24 found |
| Minimum similarity | 0.50 to 0.65 | **0.55** | Keeps all 24 answerable questions and refuses 5 of the 6 others |
| Reranking | Cross-encoder `ms-marco-MiniLM-L-6-v2` | **Not added** | See below |

**Reranking** put the right passage first more often (23 of 24, against 20). All five
passages go to the answer, though, and there the result was the same: 24 of 24. It adds
about 0.55 s to each search and another model to run.

## More questions in P4

`evaluate_retrieval.py --rerank` now uses the 30 questions and 24 new ones. With
`--held-out` it uses 26 others, which were written before measuring and changed nothing.
No supplier filter is set for the new questions, so they are harder.

| Among the first five, order (MRR) | 42 development | 20 held-out |
|---|---|---|
| Semantic | 41 found, 0.74 | 19 found, 0.75 |
| Keyword | 42 found, **0.90** | 20 found, **0.93** |
| **Hybrid (used)** | **42 found**, 0.87 | **20 found**, 0.84 |
| Hybrid with reranking | 42 found, **0.98** | 20 found, **0.93** |

- **Hybrid stays.** All five passages are used, and it finds all of them. Keyword search
  alone now has the better order. These questions often use the words of the documents,
  which favours it. Semantic search is kept for questions that do not.
- **Reranking stays out.** It improves the order, but finds nothing more, and adds 0.8 s to
  an answer that takes 0.2 to 0.3 s. A real language model could profit from the order.
- **The similarity limit is not enough.** Near-miss questions, such as "How heavy is the
  BAP-115?", are as similar as real ones: it refuses 5 of 12 and 0 of 6. A later check of
  the passage's words now refuses 12 of 12 and 5 of 6.
- **Words count more.** In the fusion, the keyword list now has a weight of 1.5. It was
  chosen with the development questions:

  | Weight of keywords | First place, 42 development | MRR | First place, 20 held-out | MRR |
  |---|---|---|---|---|
  | 1 | 32 | 0.87 | 15 | 0.84 |
  | **1.5** | **35** | **0.91** | **16** | **0.87** |

  All passages are among the first five in both cases, so only the order improves. The tables
  above were measured with weight 1.
- **Smaller passages** (120/20) had a better order on the held-out questions (0.98), but not
  on the development ones (0.87 for both). They are worth another look with real documents.

## What the measurements changed

- **Product names.** A page of a manual seldom repeats its product. The name is now part
  of the keyword index. Inside the vectors it made all pages of a manual look alike, and
  semantic search fell from 23 to 21, so it was taken out there.
- **Other products are left out** when a question names one, such as CWP-120.
- **Equal scores** were ordered by document number, which is random. The more similar
  passage now comes first.
- **An exact document number**, such as `FICT-MTA-7120`, puts its passage first.

## Limits

- The sixth unanswerable question passes the similarity limit. The next steps must catch
  it: the model may say that the passages do not answer, and claims need a quote. The
  offline mock cannot judge this, and may quote a passage that is only related.
- English only. Synonyms in another language are not found.
- Every allowed passage is compared (no approximate index). This is exact, and fast at
  this size. It would need measuring again with many thousands of documents.

## Full output

```text
Chunk size (hybrid, 10 candidates per method)
   600/100   25 chunks, top 3: {'found': '23/24', 'mrr': 0.84, 'tokens': 369}
   600/100   25 chunks, top 5: {'found': '24/24', 'mrr': 0.849, 'tokens': 590}
   300/50    27 chunks, top 3: {'found': '23/24', 'mrr': 0.882, 'tokens': 346}
   300/50    27 chunks, top 5: {'found': '24/24', 'mrr': 0.89, 'tokens': 520}
   200/40    29 chunks, top 3: {'found': '23/24', 'mrr': 0.882, 'tokens': 287}
   200/40    29 chunks, top 5: {'found': '23/24', 'mrr': 0.882, 'tokens': 459}
   120/20    35 chunks, top 3: {'found': '24/24', 'mrr': 0.882, 'tokens': 224}
   120/20    35 chunks, top 5: {'found': '24/24', 'mrr': 0.882, 'tokens': 355}
Method (300/50, 10 candidates per method, top 5)
  semantic {'found': '23/24', 'mrr': 0.803, 'tokens': 482}
  keyword  {'found': '24/24', 'mrr': 0.851, 'tokens': 509}
  hybrid   {'found': '24/24', 'mrr': 0.89, 'tokens': 520}
Candidates per method (hybrid)
   3: top 1 {'found': '19/24', 'mrr': 0.792, 'tokens': 133}, top 3 {'found': '23/24', 'mrr': 0.861, 'tokens': 341}, top 5 {'found': '24/24', 'mrr': 0.869, 'tokens': 469}
   5: top 1 {'found': '20/24', 'mrr': 0.833, 'tokens': 135}, top 3 {'found': '23/24', 'mrr': 0.882, 'tokens': 343}, top 5 {'found': '24/24', 'mrr': 0.89, 'tokens': 513}
  10: top 1 {'found': '20/24', 'mrr': 0.833, 'tokens': 135}, top 3 {'found': '23/24', 'mrr': 0.882, 'tokens': 346}, top 5 {'found': '24/24', 'mrr': 0.89, 'tokens': 520}
  20: top 1 {'found': '20/24', 'mrr': 0.833, 'tokens': 135}, top 3 {'found': '23/24', 'mrr': 0.882, 'tokens': 346}, top 5 {'found': '24/24', 'mrr': 0.89, 'tokens': 526}
Best similarity per question
  answerable: 0.573 to 0.785
  no answer: 0.321 to 0.591
  minimum 0.5: keeps 24/24 answerable, refuses 4/6 others
  minimum 0.55: keeps 24/24 answerable, refuses 5/6 others
  minimum 0.58: keeps 22/24 answerable, refuses 5/6 others
  minimum 0.6: keeps 22/24 answerable, refuses 6/6 others
  minimum 0.65: keeps 17/24 answerable, refuses 6/6 others
Database time per search: 2.2 ms
Reranking (hybrid candidates, then a cross-encoder)
  top 1: without {'found': '20/24', 'mrr': 0.833, 'tokens': 135}
         with    {'found': '23/24', 'mrr': 0.958, 'tokens': 156}
  top 3: without {'found': '23/24', 'mrr': 0.882, 'tokens': 346}
         with    {'found': '24/24', 'mrr': 0.979, 'tokens': 386}
  top 5: without {'found': '24/24', 'mrr': 0.89, 'tokens': 520}
         with    {'found': '24/24', 'mrr': 0.979, 'tokens': 548}
  extra time per search: 549 ms
```

"Database time" is the search query alone. The time of a whole question is shown in the
assistant's diagnostics.
