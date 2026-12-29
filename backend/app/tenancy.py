"""The only source of tenant-specific database names, users and cache keys."""

import re
from dataclasses import dataclass

_CLIENT_ID = re.compile(r"[a-z][a-z0-9]{2,30}")


@dataclass(frozen=True)
class TenantContext:
    client_id: str

    def __post_init__(self):
        if not _CLIENT_ID.fullmatch(self.client_id):
            raise ValueError("invalid client id")

    @property
    def registry_database(self) -> str:
        return f"registry_{self.client_id}"

    @property
    def registry_user(self) -> str:
        return f"registry_{self.client_id}_app"

    @property
    def sql_database(self) -> str:
        return f"erp_{self.client_id}"

    @property
    def sql_user(self) -> str:
        return f"erp_{self.client_id}_app"

    @property
    def knowledge_database(self) -> str:
        return f"knowledge_{self.client_id}"

    @property
    def knowledge_user(self) -> str:
        return f"knowledge_{self.client_id}_app"

    def cache_key(self, *parts: str) -> str:
        # Length prefixes stop ("a:b", "c") and ("a", "b:c") sharing a key.
        return f"tenant:{self.client_id}:" + "|".join(f"{len(p)}:{p}" for p in parts)
