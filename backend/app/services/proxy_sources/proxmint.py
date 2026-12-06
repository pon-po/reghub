# language: Python, file: backend/app/services/proxy_sources/proxmint.py
"""proxmint.com free list: proxies proven alive within the last 30 minutes.

`free_proxies()` is synchronous (urllib); it runs in a thread so the scheduler
loop is never blocked.  The engine speaks SOCKS5, so only socks5 rows are kept.
"""

from __future__ import annotations

import asyncio

from . import FetchedProxy, ProxySource

DEFAULT_LIMIT = 200


class ProxmintSource(ProxySource):
    name = "proxmint"
    kind = "free"
    description = "proxmint.com live free proxies (re-proved every 30 minutes)"

    @classmethod
    def available(cls) -> bool:
        try:
            import proxmint  # noqa: F401
        except Exception:
            return False
        return True

    async def fetch(self) -> list[FetchedProxy]:
        from proxmint import free_proxies

        limit = int(getattr(self.config.proxies, "scrape_limit",
                            DEFAULT_LIMIT) or DEFAULT_LIMIT)
        rows = await asyncio.to_thread(
            free_proxies, protocol="socks5", sort="latency", limit=limit)
        out: list[FetchedProxy] = []
        for row in rows:
            protocol = str(row.get("protocol") or "").lower()
            if "socks5" not in protocol:
                continue
            try:
                port = int(row["port"])
                host = str(row["ip"])
            except (KeyError, TypeError, ValueError):
                continue
            latency = row.get("latencyMs")
            out.append(FetchedProxy(
                scheme="socks5", host=host, port=port,
                country=str(row.get("countryCode") or ""),
                latency_ms=float(latency) if latency is not None else None,
            ))
        return out
