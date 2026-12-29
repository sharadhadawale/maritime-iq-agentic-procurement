"""Fictional clients and users. P1 replaces this with records in JCDS."""

from typing import NamedTuple


class DemoUser(NamedTuple):
    name: str
    roles: tuple[str, ...]
    clients: tuple[str, ...]


CLIENTS = {
    "northstar": "Northstar Shipping (fictional)",
    "bluewake": "BlueWake Maritime (fictional)",
}

USERS = {
    "nina.northstar": DemoUser("Nina North", ("client_staff",), ("northstar",)),
    "ben.bluewake": DemoUser("Ben Blue", ("client_staff",), ("bluewake",)),
    "joan.jcds": DemoUser("Joan Verifier", ("jcds_verifier",), ("northstar", "bluewake")),
}
