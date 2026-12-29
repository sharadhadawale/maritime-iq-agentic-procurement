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

USERS = {
    "nina.northstar": DemoUser("Nina North", ("client_staff",), ("northstar",)),
    "ben.bluewake": DemoUser("Ben Blue", ("client_staff",), ("bluewake",)),
    "joan.jcds": DemoUser("Joan Verifier", ("jcds_verifier",), ("northstar", "bluewake")),
    # Trades with both clients.
    "sam.supplier": DemoUser("Sam Supplier", ("supplier",), supplier_id="SUP-001"),
    # Trades with Northstar only.
    "bea.supplier": DemoUser("Bea Supplier", ("supplier",), supplier_id="SUP-002"),
}
