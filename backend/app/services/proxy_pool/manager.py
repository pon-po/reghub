# language: Python, file: backend/app/services/proxy_pool/manager.py
"""Lease manager over the `proxies` table.

pharox (0.11) models a pool with UUIDs and its own storage interface; the
panel already keeps the pool in tasks.db with integer ids, so this module
implements the same lease semantics directly: acquire picks a row, a success
resets `fail_count`, a failure increments it and retires the row at
`[proxies].fail_threshold`.  Leases expire after `lease_ttl_sec` so a crashed
attempt cannot pin a proxy forever.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from reghub.log import log_raw
from reghub.proxy import Proxy

from . import store


@dataclass
class Lease:
    proxy_id: int
    host_port: str
    deadline: float


def wire_proxy(row: dict) -> Proxy:
    return Proxy(
        scheme=row["protocol"],
        host=row["host"],
        port=int(row["port"]),
        user=row.get("username") or None,
        pw=row.get("password") or None,
        raw=f"{row['protocol']}://{row['host']}:{row['port']}",
    )


class ProxyPoolManager:
    def __init__(self, config):
        self.config = config
        self._leases: dict[int, Lease] = {}
        self._lock = threading.Lock()

    # ----- configuration ---------------------------------------------------
    @property
    def _threshold(self) -> int:
        return max(1, int(self.config.proxies.fail_threshold))

    @property
    def strategy(self) -> str:
        return str(self.config.proxies.rotation_strategy or "least_failures")

    @property
    def lease_ttl(self) -> float:
        return max(1.0, float(self.config.proxies.lease_ttl_sec))

    # ----- leases ----------------------------------------------------------
    def _purge(self, now: float) -> None:
        with self._lock:
            expired = [key for key, lease in self._leases.items()
                       if lease.deadline <= now]
            for key in expired:
                self._leases.pop(key, None)

    def active_leases(self) -> int:
        return len(self._leases)

    def acquire(self) -> tuple[dict, Proxy] | None:
        self._purge(time.time())
        with self._lock:
            busy = set(self._leases)
            row = store.pick(self.strategy, busy)
            if row is None:
                return None
            self._leases[int(row["id"])] = Lease(
                proxy_id=int(row["id"]), host_port=row["host_port"],
                deadline=time.time() + self.lease_ttl)
        store.mark_used(int(row["id"]))
        return row, wire_proxy(row)

    def release(self, host_port: str, success: bool,
                latency_ms: float | None = None) -> dict:
        with self._lock:
            lease = next((item for item in self._leases.values()
                          if item.host_port == host_port), None)
            if lease is not None:
                self._leases.pop(lease.proxy_id, None)
        if lease is None:
            return {}
        return store.record_result(lease.proxy_id, success, self._threshold,
                                   latency_ms)


class LeasePool:
    """Engine-compatible pool (take/give_back/discard/remaining).

    `reghub.engine` only calls those four methods, so this replaces the
    probing ``ProxyPool`` for backend runs without touching the registrar's
    own module (CLI runs keep using it).
    """

    keep_going = False

    def __init__(self, config):
        self.manager = ProxyPoolManager(config)
        self.current: Proxy | None = None
        # Engine bookkeeping fields; kept for log compatibility.
        self.probed = 0
        self.dead = 0
        self.skipped = 0
        self.harvested = 0
        self.laps = 0

    def take(self) -> Proxy:
        acquired = self.manager.acquire()
        if acquired is None:
            from reghub.errors import ProxyPoolExhausted
            raise ProxyPoolExhausted()
        row, proxy = acquired
        self.current = proxy
        self.probed += 1
        log_raw(f"PROXY_PICK {proxy.display()} "
                f"(pool {self.remaining()}, source={row.get('source') or '-'})")
        return proxy

    def give_back(self, proxy: Proxy) -> None:
        self.manager.release(proxy.host_port, True)
        if self.current is proxy:
            self.current = None

    def discard(self, proxy: Proxy) -> None:
        self.dead += 1
        self.manager.release(proxy.host_port, False)
        if self.current is proxy:
            self.current = None

    def remaining(self) -> int:
        return max(0, store.count_available() - self.manager.active_leases())
