"""Writes docs/BENCHMARK.md from the saved measurements. No number is typed by hand.

It also writes human-review.csv, with empty columns for a person's judgement, unless the file
is there already: somebody may have filled it in.

python scripts/benchmark_report.py
"""

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "evaluation"


def load(name: str) -> dict:
    return json.loads((DATA / name).read_text("utf-8"))


def n(value: dict | None) -> str:
    return f"{value['passed']} of {value['of']}" if value and value["of"] else "-"


def table(head: list[str], rows: list[list]) -> list[str]:
    lines = [f"| {' | '.join(head)} |", f"|{'---|' * len(head)}"]
    return [*lines, *(f"| {' | '.join(str(c) for c in row)} |" for row in rows), ""]


def ms(value: dict) -> list[str]:
    return [f"{value['p50_ms']:,.0f}", f"{value['p95_ms']:,.0f}"]


def words(name: str) -> str:
    return name.replace("_", " ").capitalize()


def sets(first: dict, now: dict) -> list[str]:
    return [n(first["held_out"]), n(now["development"]), n(now["held_out"])]


SETS = ["First run, held-out", "Now, development", "Now, held-out"]


def questions(first: dict, now: dict) -> list[str]:
    a, b = first["questions"], now["questions"]
    rows = [
        [words(c), *sets(a["right_by_category"][c], b["right_by_category"][c])]
        for c in b["right_by_category"]
    ]
    rows.append(["**All**", *(f"**{x}**" for x in sets(a["right"], b["right"]))])
    out = ["## Questions", ""]
    out += [
        "A question is right if its status, its facts, its refusal and its warnings are all as "
        "labelled, and nothing private is shown.",
        "",
    ]
    out += table(["Category", *SETS], rows)
    out += [f"Nothing private was shown in {n(b['nothing_private_shown'])} questions.", ""]
    out += ["Still not right:", ""]
    out += table(
        ["", "Set", "Question", "What happened"],
        [
            [r["id"], r["set"].replace("_", "-"), r["text"], f"{r['route']}, {r['status']}"]
            for r in b["not_right"]
        ],
    )
    out += ["### When the model fails", ""]
    out += table(
        ["Question", "Answer right", "Written by", "Attempts", "ms"],
        [
            [k, "Yes" if v["right"] else "No", v["written_by"], v["calls"], v["ms"]]
            for k, v in b["provider_failures"].items()
        ],
    )
    return out


def documents(now: dict) -> list[str]:
    found = now["documents"]
    known, unseen, repeats = found["known"], found["unseen"], found["repeats"]
    share = ("stated_fields_read_correctly", "filled_values_that_are_right")
    share += ("missing_or_unclear_left_empty", "source_page_right")
    rows = [
        ["Documents and pages", *(f"{d['documents']}, {d['pages']}" for d in (known, unseen))],
        *([words(k), n(known[k]), n(unseen[k])] for k in share),
    ]
    for key in ("documents_a_person_must_correct", "fields_a_person_must_type"):
        rows.append([words(key), *(f"{d[key]['count']} of {d[key]['of']}" for d in (known, unseen))])
    out = ["## Reading documents", ""]
    out += table(["", "Known samples", "Unseen wordings"], rows)
    out += ["Unseen documents by quality of the file (stated fields read correctly):", ""]
    labels = {"text": "Text PDF", "clean": "Clean scan, OCR", "poor": "Poor scan, OCR"}
    out += table(["", ""], [[labels[k], n(v)] for k, v in unseen["by_reading"].items()])
    out += ["Every document waits for a person, whatever its quality.", ""]
    out += ["Fields that were missed:", ""]
    out += table(
        ["Kind", "Field", "Result"],
        [[r["kind"], r["field"], r["outcome"]] for r in unseen["not_right"]],
    )
    out += ["### The same file again", ""]
    out += table(
        ["", ""],
        [
            ["Same supplier: refused", n(repeats["same_file_same_supplier_refused"])],
            ["Other supplier: earlier result used", n(repeats["same_file_other_supplier_from_cache"])],
            ["Time for a first reading, median and 95%", " / ".join(ms(repeats["first_reading"])) + " ms"],
            ["Time with the earlier result", " / ".join(ms(repeats["from_cache"])) + " ms"],
        ],
    )
    return [*out, repeats["note"], ""]


def retrieval(now: dict) -> list[str]:
    r, a = now["retrieval"], now["answers"]
    out = ["## Search and answers", ""]
    out += [
        f"{r['questions']['development']} development and {r['questions']['held_out']} held-out "
        f"questions, {r['documents_searched']} documents, {r['candidates_per_method']} candidates "
        "for each method.",
        "",
    ]
    keys = ("recall_at_1", "recall_at_3", "recall_at_5", "context_precision")
    out += table(
        ["Method", "Set", "Recall@1", "Recall@3", "Recall@5", "Context precision"],
        [
            [words(m), s.replace("_", "-"), *(f"{v[s][k]:.2f}" for k in keys)]
            for m, v in r["methods"].items()
            for s in ("development", "held_out")
        ],
    )
    names = {
        "labelled_passage_in_context": "Context recall: every labelled passage was found",
        "facts_in_context": "The facts of the answer are in the passages",
        "answer_or_quote_holds_the_fact": "The answer or its quote holds the fact",
        "labelled_passage_cited": "Citation accuracy: a labelled passage is cited",
        "unanswerable_not_answered": "Unanswerable questions get no answer",
        "conflicts_reported": "Documents that disagree are reported",
    }
    out += table(
        ["", "Development", "Held-out"],
        [[t, n(a[k]["development"]), n(a[k]["held_out"])] for k, t in names.items()],
    )
    relevancy = a["answer_relevancy"]
    out += table(
        ["", ""],
        [
            [
                "Groundedness: quote and numbers are in the original PDF",
                n(a["statements_supported_by_the_original_page"]),
            ],
            [
                "Answer relevancy: similarity to its own question, and to the others",
                f"{relevancy['similarity_to_own_question']:.2f} and "
                f"{relevancy['similarity_to_other_questions']:.2f}",
            ],
            ["Another client asks the same: nothing is found", n(now["foreign_retrieval_empty"])],
        ],
    )
    return out


def agent(first: dict, now: dict) -> list[str]:
    a, b = first["agent"], now["agent"]
    keys = ("route", "tools_exactly_as_expected", "evidence_complete", "sent_to_a_person_when_required")
    out = ["## Routing and the agent", ""]
    out += table(["", *SETS], [[words(k), *sets(a[k], b[k])] for k in keys])
    wasted = b["model_calls_without_an_answer"]
    out += table(
        ["", ""],
        [
            ["Tool calls that succeeded", n(b["tool_calls_that_succeeded"])],
            ["Simple questions answered without a model", n(b["simple_questions_without_a_model"])],
            ["Model calls that led to no answer", f"{wasted['count']} of {wasted['of']}"],
            ["Most model calls in one question (limit 2)", b["most_model_calls_in_one_question"]],
            ["Most tool calls in one question (limit 4)", b["most_tool_calls_in_one_question"]],
            [
                f"Model calls in {now['workflow']['completed']} whole orders, from registration to "
                "acknowledgement",
                f"**{now['workflow']['model_calls']}**",
            ],
        ],
    )
    d = now["duplicates"]["right"]
    out += ["### Duplicate suppliers", ""]
    out += table(["", "Development", "Held-out"], [["Right class", n(d["development"]), n(d["held_out"])]])
    missed = [f"{r['company']} ({r['want']}, got {r['got']})" for r in now["duplicates"]["not_right"]]
    return [*out, f"Not right: {'; '.join(missed) or 'none'}.", ""]


def cost(now: dict) -> list[str]:
    c = now["cost"]
    runs = {
        "selective_routing": "Selective routing (the design)",
        "the_same_questions_again": "The same questions again",
        "agent_for_every_question": "Agent for every question (simulated baseline)",
    }
    out = ["## Cost", "", f"{c['questions']} questions in each run. {c['note']}", ""]
    out += table(
        ["", "Model calls", "Tool calls", "Stored answers", "Tokens in, estimated", "Tokens out", "USD"],
        [
            [
                t,
                c[k]["model_calls"],
                c[k]["tool_calls"],
                c[k]["stored_answers_used"],
                f"{c[k]['estimated_tokens_in']:,}",
                f"{c[k]['estimated_tokens_out']:,}",
                f"{c[k]['estimated_usd']:.2f}",
            ]
            for k, t in runs.items()
        ],
    )
    return out


def performance(p: dict, now: dict) -> list[str]:
    c = p["computer"]
    out = ["## Time and load", ""]
    out += [
        f"Measured {p['measured_at'][:10]} on one computer: {c['system']}, {c['processor']}, "
        f"{c['logical_processors']} logical processors. The databases run in Docker on the same "
        "computer, with one API and one MCP process, and the callers run there too. **This is a "
        "local comparison, not a service level.**",
        "",
    ]
    cold = p["load"]["first_question_after_a_start_ms"]
    out += [
        "First question after a start: "
        + ", ".join(f"{k} {v:,} ms" for k, v in cold.items())
        + ". The rest is warm.",
        "",
    ]
    out += table(
        ["Request", "At once", "Requests", "Median ms", "95% ms", "Per second", "Failed", "Timeouts"],
        [
            [name, r["together"], r["requests"], *ms(r), r["per_second"], r["failed"], r["timeouts"]]
            for name, runs in p["load"]["warm"].items()
            for r in runs
        ],
    )
    out += ["### Single steps", ""]
    rows = [[k, v["n"], *(f"{v[x]:.1f}" for x in ("p50_ms", "p95_ms"))] for k, v in p["queries"].items()]
    part = now["time_by_part"]
    search = part["search_inside_the_tool"]
    rows.append(["Search inside the tool", search["n"], *ms(search)])
    for name, v in part["tool_call_with_connection"].items():
        rows.append([f"Tool call with its connection: {name}", v["n"], *ms(v)])
    flow = now["workflow"]
    rows.append(["Whole order, registration to receipt", flow["time"]["n"], *ms(flow["time"])])
    for method, v in now["documents"]["unseen"]["parse_ms"].items():
        rows.append([f"Reading one document ({method}, two at once)", v["n"], *ms(v)])
    out += table(["", "Samples", "Median ms", "95% ms"], rows)
    return [*out, "**The time of a language model is not measured:** the offline model takes none.", ""]


HEAD = """# Benchmark

Written by `scripts\\benchmark_report.py` from
[`benchmark-results.json`](../data/evaluation/benchmark-results.json),
[`benchmark-first-run.json`](../data/evaluation/benchmark-first-run.json) and
[`performance.json`](../data/evaluation/performance.json). The method, the evaluator and what
the numbers mean are in the [evaluation](EVALUATION.md). Repeat it with:

```powershell
.\\scripts\\benchmark.ps1
```

**The answers were written by the offline mock, not by a language model.** Everything else is
the real system: databases, queue, search, MCP server and worker.

"First run, held-out" is the independent number. The failures of that run were then used to
improve the system, so the numbers of now show the effect of the changes and are no longer
independent. Two answers more, B016 and B021, are right only because the checker was corrected.
"""


def review_sheet(now: dict) -> None:
    path = DATA / "human-review.csv"
    if path.exists():
        return
    rows = [
        [r["id"], r["text"], r["status"], r["answer"], " | ".join(q for q in r["quotes"] if q)]
        + ["yes" if r["right"] else "no", "", "", "", ""]
        for r in now["questions"]["all_answers"]
    ]
    head = ["id", "question", "status", "answer", "quotes", "automatic check says right"]
    head += ["person: right?", "person: supported by the quote?", "person: useful?", "comment"]
    # utf-8-sig, so that Excel shows every character.
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        csv.writer(file).writerows([head, *rows])
    print("data/evaluation/human-review.csv written")


def main() -> None:
    first, now, speed = (
        load(x) for x in ("benchmark-first-run.json", "benchmark-results.json", "performance.json")
    )
    parts = [HEAD.rstrip(), ""]
    parts += [f"Measured at {now['measured_at']}, first run {first['measured_at']}.", ""]
    parts += questions(first, now) + documents(now) + retrieval(now) + agent(first, now)
    parts += cost(now) + performance(speed, now)
    text = "\n".join(parts).rstrip() + "\n"
    (ROOT / "docs" / "BENCHMARK.md").write_text(text, encoding="utf-8", newline="\n")
    print("docs/BENCHMARK.md written")
    review_sheet(now)


if __name__ == "__main__":
    main()
