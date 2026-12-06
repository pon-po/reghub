# language: Python, file: backend/app/services/proxies.py
"""Proxy inventory, live checks and pool building over the SQLite pool.

The ``proxies`` table (see :mod:`app.services.proxy_pool.store`) is the single
source of truth: sources scrape into it, validation updates ``status``, the
worker leases from it and the page reads it.  Because both the engine and the UI
go through the same table they can no longer disagree about which exits exist --
the old file + in-memory ``state`` path is only a best-effort mirror now.

The live check is still the registrar's own probe (``proxy.probe``), so the UI
cannot tell the operator an exit is good when the chain would refuse it.
"""

from __future__ import annotations

import concurrent.futures as cf
import os
from typing import Optional

from reghub.providers.registry import all_providers, get_provider
from reghub.proxy import parse_proxy_line, probe

from ..core import state
from ..core.config import load_config
from .proxy_pool import checker, scheduler, store
from .proxy_sources import configured_specs, discover
from .proxy_sources import static as static_source


def _provider(slug: str = "tokenharbor"):
    try:
        cls = get_provider(slug)
    except KeyError:
        providers = all_providers()
        cls = providers[0]
    return cls()


def _item(row: dict) -> dict:
    """Map a stored row to the shape the page expects (latency in seconds)."""
    latency_ms = row.get("latency_ms")
    host = row.get("host") or ""
    port = row.get("port")
    return {
        "id": row.get("id"),
        "host_port": row.get("host_port") or f"{host}:{port}",
        "scheme": row.get("scheme") or row.get("protocol") or "socks5",
        "protocol": row.get("protocol") or "",
        "source": row.get("source") or "",
        "status": row.get("status", "unknown"),
        "latency": round(latency_ms / 1000.0, 3) if latency_ms else None,
        "country": row.get("country") or "",
        "ip": host,
        "uses": 0,
        "fail_count": int(row.get("fail_count") or 0),
        "last_checked": row.get("last_checked"),
        "last_used": row.get("last_used"),
        "added_at": row.get("added_at"),
        "error": "",
    }


def list_proxies(status: Optional[str] = None, protocol: Optional[str] = None,
                 source: Optional[str] = None, limit: int = 500,
                 offset: int = 0) -> list[dict]:
    rows = store.list_rows(status=status, protocol=protocol, source=source,
                           limit=limit, offset=offset)
    return [_item(row) for row in rows]


def summary() -> dict:
    stats = store.stats()
    return {"total": stats["total"], "alive": stats["alive"],
            "dead": stats["dead"]}


def stats(days: int = 7) -> dict:
    """The full pool picture: per-status counts, per-source split and a trend."""
    return store.stats(series_days=days)


def sources() -> list[dict]:
    """Every registered source with whether it is enabled and importable."""
    cfg = load_config()
    enabled = {spec.split(":", 1)[0].strip()
               for spec in configured_specs(cfg)}
    out: list[dict] = []
    for name, cls in sorted(discover().items()):
        try:
            available = bool(cls.available())
        except Exception:  # a broken import must not hide the source
            available = False
        out.append({
            "name": name,
            "kind": getattr(cls, "kind", "free"),
            "description": getattr(cls, "description", ""),
            "enabled": name in enabled,
            "available": available,
        })
    return out


def check_one(host_port: str, timeout_sec: int = 10,
              slug: str = "tokenharbor", hooks=None) -> dict:
    proxy = parse_proxy_line(f"socks5://{host_port}")
    if proxy is None:
        return {"host_port": host_port, "ok": False, "status": "dead",
                "error": "bad proxy line"}
    hooks = hooks if hooks is not None else _provider(slug)
    try:
        latency = probe(proxy, int(timeout_sec * 1000), hooks)
    except Exception as exc:
        latency = None
        state.set_proxy_health(host_port, False, None,
                               error=f"{type(exc).__name__}: {str(exc)[:120]}")
        return {"host_port": host_port, "ok": False, "status": "dead",
                "error": str(exc)[:160]}
    ok = latency is not None
    state.set_proxy_health(host_port, ok, latency,
                           error="" if ok else "probe failed")
    return {"host_port": host_port, "ok": ok, "status": "alive" if ok else "dead",
            "latency": round(latency, 2) if latency is not None else None,
            "error": "" if ok else "probe failed"}


def _persist_checks(results: list[dict]) -> None:
    """Mirror a UI check back into the pool.  Best-effort, never fatal.

    A timeout is not a verdict, so it is skipped; the row keeps whatever health
    the scheduler last wrote.
    """
    try:
        rows = store.rows_by_host_ports(
            [item["host_port"] for item in results
             if item.get("status") != "timeout"])
    except Exception:
        return
    by_host_port = {row["host_port"]: row for row in rows}
    for item in results:
        if item.get("status") == "timeout":
            continue
        row = by_host_port.get(item["host_port"])
        if not row:
            continue
        latency = item.get("latency")
        latency_ms = float(latency) * 1000.0 if latency else None
        try:
            store.set_check(row["id"], bool(item.get("ok")), latency_ms)
        except Exception:
            pass


def check_many(host_ports: list[str], timeout_sec: int = 10,
               parallel: int = 192, slug: str = "tokenharbor",
               budget_sec: Optional[float] = None) -> list[dict]:
    """Check every target, never past `budget_sec` of wall clock.

    A proxy that has not answered by the deadline comes back as `timeout` and
    leaves its stored health untouched: asking for a fast pass must not
    overwrite "alive" with a fabricated death.  Already-started checks finish
    in the background and land in the store on their own.

    One provider instance is shared by the whole batch -- constructing one per
    proxy costs nothing but serializes nothing either.
    """
    if not host_ports:
        return []

    targets = list(dict.fromkeys(host_ports))
    hooks = _provider(slug)
    if budget_sec:
        # A leg may not outlive the budget it was given.
        timeout_sec = max(1, min(int(timeout_sec), int(budget_sec)))

    workers = max(1, min(parallel, len(targets)))
    pool = cf.ThreadPoolExecutor(max_workers=workers)
    out: list[dict] = []
    try:
        futures = {pool.submit(check_one, hp, timeout_sec, slug, hooks): hp
                   for hp in targets}
        done, pending = cf.wait(futures, timeout=budget_sec)
        for fut in done:
            try:
                out.append(fut.result())
            except Exception as exc:
                out.append({"host_port": futures[fut], "ok": False,
                            "status": "dead", "error": str(exc)[:160]})
        for fut in pending:
            fut.cancel()
            out.append({"host_port": futures[fut], "ok": False,
                        "status": "timeout",
                        "error": "not finished within the budget"})
    finally:
        # Do not block the response on stragglers: requests bounds them on
        # their own timeout and their result is written when it arrives.
        pool.shutdown(wait=False)

    order = {hp: i for i, hp in enumerate(targets)}
    out.sort(key=lambda item: order.get(item["host_port"], len(order)))
    _persist_checks(out)
    return out


def append_lines(lines: str) -> int:
    """Parse operator-supplied lines and add them to the pool (``manual``)."""
    rows: list[dict] = []
    seen: set[tuple] = set()
    for raw in lines.splitlines():
        fetched = static_source.parse_line(raw)
        if fetched is None:
            continue
        key = (fetched.host, fetched.port, fetched.protocol)
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "host": fetched.host,
            "port": fetched.port,
            "protocol": fetched.protocol,
            "source": "manual",
            "user": fetched.user,
            "pw": fetched.pw,
            "country": fetched.country,
            "latency_ms": fetched.latency_ms,
        })
    inserted, _updated, _ids = store.upsert(rows)
    return inserted


def reload_from_disk() -> dict:
    """Re-import the configured static file into the pool."""
    cfg = load_config()
    path = cfg.proxies.file
    rows: list[dict] = []
    if path and os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                fetched = static_source.parse_line(line)
                if fetched is None:
                    continue
                rows.append({
                    "host": fetched.host,
                    "port": fetched.port,
                    "protocol": fetched.protocol,
                    "source": "static",
                    "user": fetched.user,
                    "pw": fetched.pw,
                    "country": fetched.country,
                    "latency_ms": fetched.latency_ms,
                })
    inserted, updated, _ids = store.upsert(rows)
    return {"inserted": inserted, "updated": updated, **summary()}


async def scrape() -> dict:
    """Run one scrape cycle through the configured sources (network)."""
    return await scheduler.scrape_now(load_config())


async def build_pool(limit: Optional[int] = None) -> dict:
    """Scrape now and report the result; kept name-compatible with the UI."""
    result = await scheduler.scrape_now(load_config())
    validated = result.get("validated") or {}
    result["alive"] = int(validated.get("alive", 0))
    return result


async def validate(ids: Optional[list[int]] = None) -> dict:
    """Re-validate the given rows, or the whole pool when `ids` is empty."""
    return await scheduler.validate_now(load_config(), ids or None)


def delete(ids: list[int]) -> int:
    return store.delete_ids(list(ids))


def delete_dead() -> int:
    return store.delete_status("dead")
