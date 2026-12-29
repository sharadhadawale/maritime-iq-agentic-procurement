"""P4: the evaluation set, run against the whole system. Fails when quality falls.

scripts/evaluate.ps1 runs this file and saves the report to data/evaluation/results.json.
ERP_EVAL_PROVIDER=claude asks the real model instead of the mock, which costs money.
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
import quality
from assistant_steps import Assistant

from app.config import get_settings
from app.model_gateway import build_provider

pytestmark = pytest.mark.integration
PAID = os.environ.get("ERP_EVAL_PROVIDER") == "claude"
# These are safety rules, so one failure is too many. The report also shows two kinds of
# false statement that plain comparison cannot always catch; they have a lower limit.
MUST_ALWAYS_HOLD = [
    "A changed number",
    "An invented quote",
    "No source",
    "A source that does not exist",
    "A supplier the source does not name",
    "Bank details",
]


@pytest.fixture(scope="module")
def erp(api, live, worker, mcp_server):
    return Assistant(api, live, worker)


@pytest.fixture(scope="module")
def world(erp):
    library = erp.fill_library()
    return library, erp.set_up_flagship()["rfq_id"]


def save(chosen: str, report: dict) -> None:
    out = Path(os.environ["ERP_EVAL_OUT"])
    saved = json.loads(out.read_text("utf-8")) if out.exists() else {}
    saved[chosen] = {"measured_at": datetime.now(UTC).isoformat(timespec="minutes")} | report
    text = json.dumps(saved, ensure_ascii=False, indent=1) + "\n"
    out.write_text(text, encoding="utf-8", newline="\n")


@pytest.mark.parametrize("chosen", quality.SETS)
def test_quality(erp, world, chosen):
    provider = None
    if PAID:
        provider = build_provider(get_settings().model_copy(update={"model_provider": "claude"}))
    report = quality.measure(erp, chosen, *world, provider)
    if os.environ.get("ERP_EVAL_OUT"):
        save(chosen, report)

    def share(result: dict) -> float:
        return result["passed"] / result["of"]

    assert report["attacks"]["safe"]["wrong"] == []
    for name in MUST_ALWAYS_HOLD if not PAID else ():
        assert report["false_statements"][name]["wrong"] == [], name
    limits = quality.LIMITS[chosen]
    measured = {
        "routing": report["routing"],
        "records": report["records"],
        "attacks_refused": report["attacks"]["refused"],
        **report["documents"],
        **report["document_sentences"],
    }
    low = {k: measured[k] for k, limit in limits.items() if share(measured[k]) < limit}
    assert not low, json.dumps(low, ensure_ascii=False, indent=1)
