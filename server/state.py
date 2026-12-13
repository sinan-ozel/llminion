"""Where jobs and evaluation state live: this process, or a shared Redis.

``State`` is a small facade with two kinds of entries:

- records: JSON-able dicts (a job, an evaluation status), read and written by
  name;
- leases: "someone is working on this" markers. A lease is claimed
  atomically, kept alive by a heartbeat, and expires on its own when the
  process holding it dies. A record that says *running* but has no lease was
  abandoned by a dead replica.

Without Redis everything is a plain dict in this process. With Redis the
records and leases go through ``synced-memory``, so every replica sees them.
"""

import asyncio
import json
import logging
import uuid
from typing import Any

from .config import StateConfig

logger = logging.getLogger(__name__)


class State:
    """Records and leases, in memory or in Redis (see module docstring)."""

    def __init__(self, config: StateConfig):
        self.config = config
        self.shared = config.redis is not None
        self.owner = uuid.uuid4().hex
        if config.redis is None:
            self._records: dict[str, Any] = {}
            self._leases: set[str] = set()
            return
        from synced_memory.redis import PrefixedMemory  # noqa: PLC0415

        r = config.redis
        options = {
            "redis_hostname": r.host,
            "redis_port": r.port,
            "password": r.password or None,
            "db": r.db,
            "ssl": r.ssl,
            "preload": False,
        }
        self._records = PrefixedMemory("llminion-state", **options)
        self._leases = PrefixedMemory(
            "llminion-lease", ttl=config.lease_ttl, **options
        )

    # ---------------------------------------------------------------- records

    def get(self, name: str) -> dict[str, Any] | None:
        """Return a copy of a record, or None."""
        try:
            value = self._records[name]
        except KeyError:
            return None
        return json.loads(json.dumps(value)) if self.shared else value

    def put(self, name: str, record: dict[str, Any]) -> None:
        """Store a record, replacing the previous one."""
        self._records[name] = record

    def delete(self, name: str) -> None:
        """Remove a record; unknown names are ignored."""
        self._records.pop(name, None)

    def names(self, prefix: str) -> list[str]:
        """List record names that start with ``prefix``."""
        return [n for n in self._records if n.startswith(prefix)]

    def expire_in(self, name: str, seconds: float) -> None:
        """Let a record vanish ``seconds`` from now (shared state only)."""
        if self.shared:
            self._records.expire(name, seconds)

    # ----------------------------------------------------------------- leases

    def claim(self, name: str) -> bool:
        """Take the lease; False when another holder has it."""
        if not self.shared:
            if name in self._leases:
                return False
            self._leases.add(name)
            return True
        return self._leases.setdefault(name, self.owner) == self.owner

    def refresh(self, name: str) -> None:
        """Push the lease expiry out; the holder calls this as a heartbeat."""
        if self.shared:
            self._leases[name] = self.owner

    def release(self, name: str) -> None:
        """Give the lease up."""
        if self.shared:
            self._leases.pop(name, None)
        else:
            self._leases.discard(name)

    def held(self, name: str) -> bool:
        """True while some replica holds the lease."""
        return name in self._leases

    async def heartbeat(self, name: str) -> None:
        """Keep a lease alive until cancelled (run it as a task)."""
        interval = max(self.config.lease_ttl / 3, 0.5)
        while True:
            await asyncio.sleep(interval)
            try:
                self.refresh(name)
            except Exception as e:  # the next beat may succeed
                logger.warning("Lease heartbeat for %s failed: %s", name, e)
