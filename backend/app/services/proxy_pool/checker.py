# language: Python, file: backend/app/services/proxy_pool/checker.py
"""Validation: a real HTTP request through the proxy, not a TCP connect.

The pool only keeps a proxy as `alive` when `[proxies].check_url` answers
through it.  Requests run in threads under a semaphore so one slow exit cannot
stall the scheduler or the API handler.
"""

from __future__ import annotations

import asyncio
import time

import requests

from . import store

CONCURRENCY = 16


def probe_row(row: dict, url: str, timeout: float) -> tuple[bool, float | None, str]:
    from .manager import wire_proxy

    proxy = wire_proxy(row)
    started = time.monotonic()
    try:
        response = requests.get(url, proxies=proxy.req_proxies(),
                                timeout=timeout)
        ok = response.status_code < 400
        latency = round((time.monotonic() - started) * 1000, 1)
        return ok, latency, "" if ok else f"http {response.status_code}"
    except Exception as exc:  # noqa: BLE001 - any transport error means "dead"
        return False, None, type(exc).__name__


async def validate_rows(rows: list[dict], url: str, timeout: float,
                        concurrency: int = CONCURRENCY) -> dict:
    """Probe every row through `url`, persist the verdict, return a summary."""
    if not rows:
        return {"checked": 0, "alive": 0, "dead": 0}
    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def one(row: dict) -> bool:
        async with semaphore:
            ok, latency, _error = await asyncio.to_thread(
                probe_row, row, url, timeout)
            store.set_check(int(row["id"]), ok, latency)
            return ok

    results = await asyncio.gather(*(one(row) for row in rows))
    alive = sum(1 for ok in results if ok)
    return {"checked": len(results), "alive": alive,
            "dead": len(results) - alive}


async def validate_ids(ids: list[int], config) -> dict:
    rows = [row for row in (store.get(i) for i in ids) if row]
    return await validate_rows(rows, config.proxies.check_url,
                               float(config.proxies.check_timeout_sec))


async def validate_all(config, max_rows: int = 1000) -> dict:
    rows = store.list_rows(limit=max_rows)
    return await validate_rows(rows, config.proxies.check_url,
                               float(config.proxies.check_timeout_sec))
