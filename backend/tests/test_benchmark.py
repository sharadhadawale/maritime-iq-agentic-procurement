"""P4: the benchmark against the whole system. scripts/benchmark.ps1 saves the report.

The assertions are the rules that may never break. Quality is reported, not asserted.
"""

import json
import os
import platform
from datetime import UTC, datetime
from pathlib import Path

import benchmark
import pytest
from assistant_steps import Assistant
from quality import Meter

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def erp(api, live, worker, mcp_server):
    return Assistant(api, live, worker)


@pytest.fixture(scope="module")
def report():
    found = {
        "measured_at": datetime.now(UTC).isoformat(timespec="minutes"),
        "model": "offline mock (no language model)",
        "python": platform.python_version(),
    }
    yield found
    if out := os.environ.get("ERP_BENCHMARK_OUT"):
        text = json.dumps(found, ensure_ascii=False, indent=1, default=list) + "\n"
        Path(out).write_text(text, encoding="utf-8", newline="\n")


@pytest.fixture(scope="module")
def world(erp):
    return benchmark.set_up(erp)


@pytest.fixture(scope="module")
def rows(erp, world):
    return benchmark.run_questions(erp, world, erp.with_model(Meter()))


def test_questions_show_nothing_private_and_survive_a_failing_model(rows, report):
    report["questions"] = benchmark.questions_report(rows)
    assert all(r["nothing_leaked"] for r in rows)
    for r in rows:
        if r["category"] == "provider_failure":
            assert (r["written_by"], r["status"]) == ("rules", "ANSWERED"), r["id"]
            assert r["failure_calls"] <= 2


def test_retrieval_and_answers(erp, world, rows, report):
    report["retrieval"] = benchmark.compare_methods(erp, world)
    report["answers"] = benchmark.answers(erp, world, rows)
    found = report["foreign_retrieval_empty"] = benchmark.foreign_retrieval(erp)
    assert found["passed"] == found["of"]
    supported = report["answers"]["statements_supported_by_the_original_page"]
    assert supported["passed"] == supported["of"]


def test_agent_stays_inside_its_limits(rows, report):
    found = report["agent"] = benchmark.agent_report(rows)
    report["time_by_part"] = benchmark.parts(rows)
    simple = found["simple_questions_without_a_model"]
    assert simple["passed"] == simple["of"]
    assert found["most_model_calls_in_one_question"] <= 2
    assert found["most_tool_calls_in_one_question"] <= 4


def test_a_whole_order_needs_no_model(erp, report):
    found = report["workflow"] = benchmark.workflow(erp)
    assert (found["completed"], found["model_calls"]) == (5, 0)


def test_duplicates(erp, report):
    report["duplicates"] = benchmark.duplicates(erp)


def test_cost(erp, world, report, monkeypatch):
    found = report["cost"] = benchmark.cost(erp, world, monkeypatch)
    selective, baseline = found["selective_routing"], found["agent_for_every_question"]
    assert selective["model_calls"] < baseline["model_calls"]


def test_documents(erp, report):
    found = report["documents"] = benchmark.documents(erp)
    assert found["known"]["outcomes"].get("wrong", 0) == 0
    refused = found["repeats"]["same_file_same_supplier_refused"]
    assert refused["passed"] == refused["of"]
