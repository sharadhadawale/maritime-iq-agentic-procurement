"""Fictional clients and users for demo sign-in."""

from typing import NamedTuple


class DemoUser(NamedTuple):
    name: str
    roles: tuple[str, ...]
    clients: tuple[str, ...] = ()
    supplier_id: str | None = None


CLIENTS = {
    "northstar": "Northstar Shipping (fictional)",
    "bluewake": "BlueWake Maritime (fictional)",
}

CLIENT_ROLES = ("client_staff", "buyer", "po_approver", "finance")
JCDS_ROLES = ("jcds_verifier", "jcds_approver")

USERS = {
    "nina.northstar": DemoUser("Nina North", ("client_staff", "buyer"), ("northstar",)),
    # Also sees how an answer was made: steps, calls, tokens and cost.
    "dev.northstar": DemoUser("Dana Developer", ("client_staff", "ai_developer"), ("northstar",)),
    "petra.northstar": DemoUser("Petra Purchase", ("po_approver",), ("northstar",)),
    "fay.northstar": DemoUser("Fay Finance", ("finance",), ("northstar",)),
    "finn.northstar": DemoUser("Finn Finance", ("finance",), ("northstar",)),
    "ben.bluewake": DemoUser("Ben Blue", ("client_staff", "buyer"), ("bluewake",)),
    "paul.bluewake": DemoUser("Paul Purchase", ("po_approver",), ("bluewake",)),
    "gia.bluewake": DemoUser("Gia Finance", ("finance",), ("bluewake",)),
    "gus.bluewake": DemoUser("Gus Finance", ("finance",), ("bluewake",)),
    "joan.jcds": DemoUser("Joan Verifier", ("jcds_verifier",), ("northstar", "bluewake")),
    "arun.jcds": DemoUser("Arun Approver", ("jcds_approver",), ("northstar", "bluewake")),
    # Trades with both clients.
    "sam.supplier": DemoUser("Sam Supplier", ("supplier",), supplier_id="SUP-001"),
    # Trades with Northstar only.
    "bea.supplier": DemoUser("Bea Supplier", ("supplier",), supplier_id="SUP-002"),
}

BANKS = [
    {"bank_code": "FICTSGHB", "bank_name": "Fictional Harbour Bank", "country": "Singapore"},
    {"bank_code": "FICTDEEB", "bank_name": "Fictional Elbe Bank", "country": "Germany"},
    {"bank_code": "FICTGBTB", "bank_name": "Fictional Thames Bank", "country": "United Kingdom"},
]
CURRENCIES = ("USD", "EUR", "GBP", "SGD")
UNITS = ("EA", "SET", "KG", "L", "M")
# Incoterms 2020
DELIVERY_TERMS = (
    "EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP"
)  # fmt: skip
