# language: Python, file: backend/app/services/proxy_pool/scheduler.py
"""Scrape / validate / prune loops and the on-demand entry points.

`main.py` starts one `ProxyScheduler` in the lifespan.  The API's Scrape and
Validate buttons call the same `scrape_now`/`validate_now` functions, so a
manual action and a scheduled tick cannot diverge.
"""

from __future__ import annotations

import asyncio
import time

from ...core.config import load_config
from ...core.logging import log_event
from ..proxy_sources import enabled_sources
from . import checker, store

TICK_SECONDS = 30.0
SOURCE_TIMEOUT = 120.0
LOW_POOL_RETRY_SECONDS = 300.0


async def scrape_now(config=None, sources=None, validate_new: bool = True) -> dict:
    """Fetch every enabled source, merge, dedupe and store the result.

    Only newly inserted rows are validated: an existing row was already
    checked by a previous cycle (or arrived from proxmint already proven).
    """
    cfg = config or load_config()
    chosen = sources if sources is not None else enabled_sources(cfg)
    errors: dict[str, str] = {}

    async def pull(source):
        try:
            rows = await asyncio.wait_for(source.fetch(), timeout=SOURCE_TIMEOUT)
            return source.name, rows
        except Exception as exc:  # noqa: BLE001 - one dead source is not fatal
            errors[source.name] = f"{type(exc).__name__}: {str(exc)[:200]}"
            return source.name, []

    pulled = await asyncio.gather(*(pull(source) for source in chosen))

    merged: dict[tuple[str, str, int], dict] = {}
    for name, rows in pulled:
        for row in rows:
            key = (row.protocol, row.host, int(row.port))
            current = merged.get(key)
            if current is None:
                merged[key] = {
                    "host": row.host, "port": int(row.port),
                    "protocol": row.protocol, "user": row.user, "pw": row.pw,
                    "country": row.country, "latency_ms": row.latency_ms,
                    "source": name,
                }
                continue
            if not current.get("country") and row.country:
                current["country"] = row.country
            if current.get("latency_ms") is None and row.latency_ms is not None:
                current["latency_ms"] = row.latency_ms
            if current.get("user") is None and row.user:
                current["user"] = row.user
                current["pw"] = row.pw

    inserted, updated, inserted_ids = store.upsert(merged.values())
    result = {
        "sources": len(chosen),
        "fetched": len(merged),
        "inserted": inserted,
        "updated": updated,
        "errors": errors,
        "validated": {"checked": 0, "alive": 0, "dead": 0},
    }
    if validate_new and inserted_ids:
        result["validated"] = await checker.validate_ids(inserted_ids, cfg)
    log_event("proxy.scraped", **{k: v for k, v in result.items()
                                  if k != "errors"}, errors=errors)
    return result


async def validate_now(config=None, ids: list[int] | None = None) -> dict:
    cfg = config or load_config()
    result = (await checker.validate_ids(ids, cfg) if ids
              else await checker.validate_all(cfg))
    log_event("proxy.validated", **result)
    return result


class ProxyScheduler:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._last_scrape = 0.0
        self._last_validate = 0.0
        self._last_prune = time.time()

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="proxy-scheduler")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def tick(self) -> None:
        cfg = load_config()
        if not cfg.proxies.enabled:
            return
        now = time.time()
        interval = max(1, int(cfg.proxies.scrape_interval_minutes)) * 60
        # A starved pool must not wait a full interval: proxmint first (the
        # source order in config), then the slower scrapers.
        alive = store.stats()["alive"]
        if alive < int(cfg.proxies.min_pool_size):
            interval = min(interval, LOW_POOL_RETRY_SECONDS)
        if now - self._last_scrape >= interval:
            await scrape_now(cfg)
            self._last_scrape = now

        validate_every = max(1, int(cfg.proxies.validate_interval_hours)) * 3600
        if now - self._last_validate >= validate_every:
            await validate_now(cfg)
            self._last_validate = now

        if now - self._last_prune >= 86400:
            removed = store.prune_dead(int(cfg.proxies.dead_ttl_days))
            self._last_prune = now
            if removed:
                log_event("proxy.pruned", removed=removed)

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception as exc:  # noqa: BLE001 - the loop must survive
                log_event("proxy.scheduler_error",
                          error=f"{type(exc).__name__}: {str(exc)[:200]}")
            await asyncio.sleep(TICK_SECONDS)


async def bootstrap(config=None) -> dict:
    """Seed the pool from legacy stores and local files; no network calls."""
    from .legacy import import_legacy

    cfg = config or load_config()
    summary = import_legacy(cfg)
    if cfg.proxies.enabled and store.count_all() == 0:
        statics = [source for source in enabled_sources(cfg)
                   if source.kind == "static"]
        if statics:
            await scrape_now(cfg, sources=statics, validate_new=False)
    return summary
