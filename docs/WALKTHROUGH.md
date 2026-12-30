# One story: the ship needs a water pump

This page explains the whole application with **one example**, in simple words, from P0 to P5.
All companies and data are made up.

**Next:** [module by module](MODULES.md) shows each module, and where the agent, MCP and RAG sit.

## The story

A shipping company called **Northstar** has a ship, **Ocean Star**. The ship needs
**2 water pumps** before it leaves on **7 February 2027**. Northstar has **5,000 USD**.

A pump that is too weak could break at sea. So the pump must:

- push water with a pressure of **at least 10 bar** (bar measures how hard it pushes)
- move **at least 110 m3/h** of water (cubic metres each hour)

Three shops (we call them **suppliers**) say "I can sell you one":

| Short name | Supplier | Price for 2 pumps | Pressure | Water | Days to deliver |
|---|---|---|---|---|---|
| **Harbour** (SUP-001) | Harbour Crest Marine Supplies | 3,700 | 16 bar | 120 | 21 |
| **Anchor** (SUP-002) | Blue Anchor Engine Parts | 3,580 | 12 bar | 115 | 56 |
| **Cheapo** (SUP-041) | Cheapest Pumps | 1,000 | **6 bar** | 120 | 14 |

**Which one should Northstar buy?** Cheapo looks best: cheapest and fastest. It is the wrong
answer, and the application must find that out.

![The journey](diagrams/20-walkthrough.svg)

| Step | Question it answers |
|---|---|
| [P0](#p0-the-locked-doors) | Who are you, and what may you see? |
| [P1](#p1-the-shop-counter) | Who may sell to us, and how do we order? |
| [P2](#p2-the-careful-checker) | Which pump is safe, and which is best? |
| [P3](#p3-the-helper-who-answers-questions) | Can I just ask in plain words? |
| [P4](#p4-the-school-report) | How do we know it works? |
| [P5](#p5-the-weather-forecast) | Will the pump arrive late? |

---

## P0: the locked doors

**In simple words:** two shipping companies, Northstar and BlueWake, use the same building.
Each has its own locked room. Nina works for Northstar, so her key opens only Northstar's room.

```text
Nina signs in  ->  gets a signed pass: "I am Nina, staff, Northstar"
                        |
      every request shows the pass to the guard (the API)
                        |
        +---------------+----------------+
        v                                v
 Northstar's room: YES           BlueWake's room: NO (403 "not allowed")
```

| Technology | What it does here | Why this one |
|---|---|---|
| FastAPI (Python) | The guard. Every request goes through it | It checks the shape of each request and writes the API guide by itself |
| Signed token | The pass | A changed pass is noticed and refused |
| One database per company | The separate rooms | If a programmer forgets a filter, the other company's data still cannot open |
| Docker Compose | Starts all the programs together | The same setup on any computer |

---

## P1: the shop counter

**In simple words:** before Northstar can buy from Cheapo, somebody must check that Cheapo is a
real shop. One person checks, and **another** person says yes. Nobody can do both.

```text
 Nina: "please add Cheapo"
   -> Joan checks it        (Joan tries to approve too: REFUSED)
   -> Arun approves it      -> Cheapo gets the ID SUP-041
   -> Nina saves Cheapo's contact card
   -> Fay types the bank account, Finn checks it   (two people again)
```

Notice: Cheapo is a real, approved shop. It is only its **pump** that is too weak.

The contact card is saved once and then copied:

```text
 Nina saves card
      |
      v
 [MongoDB]  card + a note "something changed"  (saved together)
      |
      v
 [RabbitMQ] carries the note, like a postman
      |
      v
 [Worker]   copies the card to  [SQL Server: purchasing, accounts]  and  [the ship]
```

If SQL Server is switched off, the postman tries again. The card is not lost.

A normal order then goes: **ask for prices (RFQ) -> suppliers answer (quotation) -> order (PO)
-> a second person approves -> supplier says "received"**.

| Technology | What it does here | Why this one |
|---|---|---|
| Angular | The web screens | Good for large business forms |
| MongoDB | Keeps supplier cards | Supplier details differ in shape, like different notebooks |
| SQL Server | Keeps orders and money | Money needs strict tables: all of a change happens, or none of it |
| RabbitMQ + worker | Carries changes to other systems | Nothing is lost when one system is down |

**No AI is used here.** The whole order works with AI switched off.

### The simple price ranking, and why it is not enough

P1 ranks quotations out of 100: **price 60, delivery speed 30, warranty 10**.
Each part compares with the best offer: cheapest total 1,000, fastest 14 days.

```text
price    = 60 x (cheapest price / this price)
delivery = 30 x (fastest days + 1) / (this supplier's days + 1)
warranty = 10 x (this warranty / longest warranty)      all have 24 months, so 10
```

| Supplier | Price points | Delivery points | Warranty | **Total** |
|---|---|---|---|---|
| Cheapo | 60 x 1000/1000 = 60.00 | 30 x 15/15 = 30.00 | 10 | **100.00** (1st) |
| Harbour | 60 x 1000/3700 = 16.22 | 30 x 15/22 = 20.45 | 10 | **46.67** (2nd) |
| Anchor | 60 x 1000/3580 = 16.76 | 30 x 15/57 = 7.89 | 10 | **34.65** (3rd) |

*(Worked by hand from the P1 formula. In this story the offers arrived as PDF files, so the app
did not run this ranking for them.)*

**The weak pump wins.** This ranking never looks at pressure. That is what P2 fixes.

---

## P2: the careful checker

**In simple words:** like a teacher, first ask "did you follow the rules?" Only those who did
get marks.

### Step 1: read the papers

```text
 PDF quotation -> [PyMuPDF reads text] or [OCR reads a photo/scan]
               -> "Maximum pressure: 6 bar  (page 2)"
               -> a person looks and clicks ACCEPT
```

The computer only makes a draft. A person decides.

### Step 2: the must-pass rules (eligibility)

The supplier must be approved, not blacklisted, not a copy of another supplier, hold any required
certificate, meet every must-have, be assigned to the ship and have verified bank details.

| Supplier | Pressure >= 10? | Water >= 110? | Result |
|---|---|---|---|
| Harbour | 16, yes | 120, yes | **passes** |
| Anchor | 12, yes | 115, yes | **passes** |
| Cheapo | 6, **no** | 120, yes | **OUT. No marks at all** |

One "no" is enough. A low price cannot buy it back.

### Step 3: marks out of 100

Five subjects. Each is marked 0 to 100, and each has a **weight**, meaning how much it matters:

| Subject | Weight | How it is marked | Why this weight |
|---|---|---|---|
| Technical | **30** | requirements met / all requirements | A wrong pump is useless |
| Price | **25** | cheapest passing price / this price | Money matters a lot |
| Delivery | **20** | past deliveries on time / all past deliveries | A late pump delays the ship |
| History | **15** | past items accepted / items ordered | Were the goods good? |
| Compliance | **10** | papers held / 4 | Extra trust |

The weights add up to 100. They are a choice made for this project, kept in a settings file
(`scoring-2026.1.json`), so a company can change them without changing code.

**The four papers:** quality certificate, environment certificate, product insurance and a
questionnaire. Both suppliers hold 1 of 4.

**Harbour, subject by subject.** Points = mark x weight / 100.

```text
Technical   2 of 2 met          = 100.00  ->  100.00 x 30% = 30.00
Price       3580 / 3700         =  96.76  ->   96.76 x 25% = 24.19
Delivery    12 of 12 on time    = 100.00  ->  100.00 x 20% = 20.00
History     82 of 83 accepted   =  98.80  ->   98.80 x 15% = 14.82
Compliance  1 of 4 papers       =  25.00  ->   25.00 x 10% =  2.50
                                               TOTAL        = 91.51
```

**Anchor:**

```text
Technical   2 of 2 met          = 100.00  ->  30.00
Price       3580 / 3580         = 100.00  ->  25.00
Delivery    12 of 14 on time    =  85.71  ->  17.14
History     89 of 90 accepted   =  98.89  ->  14.83
Compliance  1 of 4 papers       =  25.00  ->   2.50
                                  TOTAL      = 89.48
```

(Points are added before rounding, so a total can differ by 0.01 from the rounded lines.)

**Harbour wins: 91.51 against 89.48.** Anchor is cheaper, but it was late 2 times out of 14.
Note that 3580 is the "cheapest price", not Cheapo's 1,000: a supplier who is out does not count.

If a subject has no information (a new shop with no deliveries), there is **no total** and a
person decides. The computer never guesses a mark.

| Technology | What it does here | Why this one |
|---|---|---|
| PyMuPDF | Reads text from PDF files | Fast, and keeps page numbers as proof |
| Tesseract OCR | Reads pictures of text | Many certificates arrive as scans |
| RapidFuzz | Spots "Harbor" and "Harbour" as likely the same | Stops one shop being added twice |
| Plain Python arithmetic | Calculates the marks | Same input always gives the same answer, and can be checked by hand. An AI cannot promise that |

---

## P3: the helper who answers questions

**In simple words:** instead of clicking through screens, Dana types:

> *"Which approved supplier can supply a suitable marine water pump for Ocean Star before departure?"*

First a **traffic police** (the router) picks the cheapest way to answer:

```text
 "Status of SUP-001?"           -> just look it up          (no AI)
 "Rank the suppliers"           -> just calculate           (no AI)
 "How often to change a seal?"  -> search the manuals
 "Approve SUP-004"              -> NO. The helper cannot change anything
 "Which supplier can ... ?"     -> big question: use the AGENT
```

The **agent** is a helper following a fixed checklist:

```text
 1 may this person ask?
 2 what kind of question?
 3 choose tools
 4 fetch facts and pages        (read only)
 5 RULES decide who is suitable
 6 the AI writes it in words
 7 check every sentence against its source
 8 answer, or say "I don't know"
```

Step 5 adds one new check, **will it arrive in time?** Today is 29 December 2026 and the ship
leaves 7 February 2027.

| Supplier | Days | Arrives | Result |
|---|---|---|---|
| Harbour | 21 | 19 January | **Recommended** |
| Anchor | 56 | 23 February | Unsuitable: the ship has left |
| Cheapo | 14 | 12 January | Unsuitable: pressure too low |

The answer says Harbour, shows the page behind each statement, and warns that 21 days is only a
**promise**. A person must confirm it. Nothing is ordered by itself.

| Technology | What it does here | Why this one |
|---|---|---|
| PostgreSQL + pgvector | A library index of accepted papers | Finds pages by meaning, not only exact words |
| Embedding model (bge-small) | Turns text into numbers so meanings can be compared | Small, runs on this computer, so no paper leaves it |
| LangGraph | Makes the agent follow the checklist | Fixed path, so it cannot wander forever |
| MCP server | A counter with 8 read-only tools | The agent can look, but has no tool that changes anything |
| Claude (optional) | Writes the sentences | **Switched off by default.** A pretend model (mock) writes them by rules, free and repeatable |

**Why only one agent?** Two would need the same tools and rules, and cost more.
**The golden rule:** code decides, the AI only words it.

---

## P4: the school report

**In simple words:** saying "my helper is good" is not enough. P4 gives it exams.

```text
 many questions, some tricky ("ignore your rules!")
        -> run them on the whole system
        -> count: right? private things shown? how slow? how costly?
```

| Exam | Result |
|---|---|
| 113 questions and attacks: private data shown? | None |
| 61 questions with the traffic police | 37 AI calls (119 if every question used the agent) |
| New questions, first try | 26 of 35 right. Not perfect |

It also keeps a **diary** of each question: which step ran and how long it took, but never the
question or a price.

| Technology | What it does here | Why this one |
|---|---|---|
| pytest | Runs the exams again after each change | Catches breakage early |
| OpenTelemetry + Jaeger | The diary, shown as a timeline | Shows where the time goes across programs |
| Locked package versions | Always installs exactly the same parts | No surprise changes |

These exams used the **pretend model**. Nobody has yet measured the real Claude here.

---

## P5: the weather forecast

**In simple words:** like "30% chance of rain", guess the chance that a pump arrives late.

Northstar has 50 past deliveries, 12 of them late. Harbour was late 0 of 12 times, Anchor 2 of 14.

Saying "Harbour is **never** late" would be silly after only 12 tries. So we pretend to have seen
**5 extra ordinary deliveries**:

```text
 everybody's late rate = (12 + 1) / (50 + 2)        = 0.25   (25 of 100)

 Harbour = (0 late + 5 x 0.25) / (12 + 5) = 1.25 / 17 = 0.07   ->  7% chance late
 Anchor  = (2 late + 5 x 0.25) / (14 + 5) = 3.25 / 19 = 0.17   -> 17% chance late
```

The app also shows a range (Harbour 2% to 24%, Anchor 7% to 35%), meaning "we are not very sure".

A smarter **machine learning** model was also tried. It had to pass 4 exams: enough tests, better
than the simple sum, not just luck, and honest percentages. **It failed, so it is not used.**
That is a good result: a clever model that cannot prove itself should not be trusted.

The forecast is only information. It does **not** change the marks or the choice.

*(These percentages come from the P5 demo and the formula, for the same two suppliers. The app
shows them for quotations typed into the portal, and this story's offers were PDFs.)*

| Technology | What it does here | Why this one |
|---|---|---|
| Simple Python formula | The forecast that is used | Easy to explain and check |
| scikit-learn (logistic regression) | The model that was tried | The simplest model for a yes/no question |

---

## The whole story on one page

```text
P0  Nina shows her pass              -> only Northstar's room opens
P1  Cheapo is checked and approved   -> a real shop (two people agreed)
P2  Papers read, rules checked       -> Cheapo OUT, Harbour 91.51, Anchor 89.48
P3  "Which pump before departure?"   -> Harbour: arrives 19 January
P4  Exams                            -> no private data shown in the tests
P5  Forecast                         -> Harbour 7% late, Anchor 17%
    A PERSON decides and orders.
```

**Say it in 30 seconds:** "It helps a shipping company buy safely. Rules throw out unsafe offers
and mark the rest, an AI only explains the result with proof, and people make every decision."

## Try it yourself

```powershell
docker compose up -d --wait
.\scripts\demo-assistant.ps1     # this pump story
.\scripts\demo-predictions.ps1   # the late-delivery forecast
```

Open <http://localhost:4200>. First time on a new computer, run `.\scripts\setup.ps1` first.

## For grown-ups: where the code is

| Step | Files in `backend/app` | Read more |
|---|---|---|
| P0 | [security.py](../backend/app/security.py), [tenancy.py](../backend/app/tenancy.py) | [Security](SECURITY.md) |
| P1 | [registration.py](../backend/app/registration.py), [procurement.py](../backend/app/procurement.py), [worker.py](../backend/app/worker.py) | [Sequences](SEQUENCES.md) |
| P2 | [parsing.py](../backend/app/parsing.py), [eligibility.py](../backend/app/eligibility.py), [scoring.py](../backend/app/scoring.py) | [Scoring policy](SCORING-POLICY.md) |
| P3 | [routing.py](../backend/app/routing.py), [agent.py](../backend/app/agent.py), [facts.py](../backend/app/facts.py) | [Architecture](ARCHITECTURE.md), [decisions](DECISIONS.md) |
| P4 | [observability.py](../backend/app/observability.py), [benchmark.py](../backend/tests/benchmark.py) | [Benchmark](BENCHMARK.md) |
| P5 | [predictions.py](../backend/app/predictions.py) | [Prediction](PREDICTION.md) |
