"""P5: the estimate of late deliveries, over the public API, and the refusal of the model.

Creates one RFQ with two quotations. Nothing else in the demo data changes.
"""

import subprocess
import sys
from pathlib import Path

from demo import day, refused, say, send, wait

NINA, NORTH = "nina.northstar", "northstar"


def main() -> None:
    print("1. Two suppliers quote for one RFQ")
    body = {
        "title": "Injector nozzles",
        "vessel_id": "VSL-N1",
        "currency": "USD",
        "quote_due": day(7),
        "required_by": day(30),
        "lines": [{"item": "Fuel injector nozzle", "quantity": "4", "unit": "EA"}],
        "supplier_ids": ["SUP-001", "SUP-002"],
    }
    rfq_id = send("POST", "/rfqs", NINA, NORTH, body)["rfq_id"]
    for user, price in (("sam.supplier", "430.00"), ("bea.supplier", "410.00")):
        wait(
            f"{rfq_id} in the portal",
            lambda user=user: any(r["rfq_id"] == rfq_id for r in send("GET", "/portal/rfqs", user)),
        )
        quotation = {
            "lines": [{"line_no": 1, "unit_price": price}],
            "lead_days": 15,
            "warranty_months": 12,
            "valid_until": day(60),
        }
        send("POST", f"/portal/rfqs/{NORTH}/{rfq_id}/quotation", user, body=quotation)
    wait("both quotations", lambda: send("GET", f"/rfqs/{rfq_id}", NINA, NORTH)["quoted"] == 2)

    print("2. How likely is each to arrive late?")
    risk = send("GET", f"/rfqs/{rfq_id}/delivery-risk", NINA, NORTH)
    for q in risk["quotations"]:
        say(
            f"{q['legal_name']}: {q['late_probability']:.0%} late "
            f"(range {q['range_low']:.0%} to {q['range_high']:.0%}), from {q['supplier_late']} late "
            f"of {q['supplier_deliveries']}. Source: {q['source']} {q['version']}"
        )
    say(risk["notice"])
    path = f"/rfqs/{rfq_id}/delivery-risk"
    say(f"BlueWake asks for it: {refused(404, 'GET', path, 'ben.bluewake', 'bluewake')}")
    say(f"A supplier asks for it: {refused(403, 'GET', path, 'sam.supplier', NORTH)}")

    print("3. How good were earlier estimates?")
    state = send("GET", "/predictions/delivery-risk/monitoring", NINA, NORTH)
    recent = state["recent"]
    say(
        f"{recent['deliveries']} deliveries, {recent['late']} late. Error of the baseline "
        f"{recent['brier_baseline']:.3f}, of a plain average {recent['brier_average_rate']:.3f}"
    )
    say(f"Answering now: {state['serving']}. {state['reason']}")

    print("4. An administrator tries to activate a trained model")
    backend = Path(__file__).resolve().parents[1] / "backend"
    command = [sys.executable, "-m", "training.delay", "--activate", NORTH, "--by", "demo"]
    result = subprocess.run(command, cwd=backend, capture_output=True, text=True)  # noqa: S603
    say(result.stderr.strip().splitlines()[-1])
    if result.returncode == 0:
        raise SystemExit("The model should have been refused.")
    print("Done.")


if __name__ == "__main__":
    main()
