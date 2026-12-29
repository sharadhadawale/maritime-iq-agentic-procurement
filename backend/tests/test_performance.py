"""P4: load and query times. Run it alone: scripts/benchmark.ps1 does.

It fails on errors and timeouts, not on slow answers, which depend on the computer.
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import performance
import pytest
from assistant_steps import Assistant

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif("ERP_PERFORMANCE_OUT" not in os.environ, reason="scripts/benchmark.ps1"),
]


def test_load(api, live, worker, mcp_server):
    erp = Assistant(api, live, worker)
    erp.fill_library()
    rfq_id = erp.set_up_flagship()["rfq_id"]
    report = {
        "measured_at": datetime.now(UTC).isoformat(timespec="minutes"),
        "computer": performance.computer(),
        "queries": performance.queries(erp),
    }
    with performance.servers(live) as base:
        report["load"] = performance.load(live, rfq_id, base)
    text = json.dumps(report, ensure_ascii=False, indent=1) + "\n"
    Path(os.environ["ERP_PERFORMANCE_OUT"]).write_text(text, encoding="utf-8", newline="\n")
    runs = [r for runs in report["load"]["warm"].values() for r in runs]
    assert sum(r["failed"] + r["timeouts"] for r in runs) == 0, runs
