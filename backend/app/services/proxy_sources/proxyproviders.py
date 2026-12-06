# language: Python, file: backend/app/services/proxy_sources/proxyproviders.py
"""Paid vendor pool through the `proxyproviders` package.

Off unless `[proxies].vendor` names a provider.  Credentials come from the
environment, never from config.toml:

    WEBSHARE_API_KEY            vendor = "webshare"
    BRIGHTDATA_API_KEY          vendor = "brightdata"
    BRIGHTDATA_ZONE             required with brightdata

The package returns its own Proxy model; this plugin converts it to the row
shape the pool stores.  A proxy that advertises SOCKS5 is stored as SOCKS5,
otherwise as the HTTP endpoint the vendor gave out.
"""

from __future__ import annotations

import asyncio
import os

from . import FetchedProxy, ProxySource


class ProxyProvidersSource(ProxySource):
    name = "proxyproviders"
    kind = "vendor"
    description = "paid vendors via proxyproviders (webshare / brightdata)"

    @classmethod
    def available(cls) -> bool:
        try:
            import proxyproviders  # noqa: F401
        except Exception:
            return False
        return True

    def _provider(self):
        vendor = (getattr(self.config.proxies, "vendor", "") or "").lower()
        if vendor == "webshare":
            from proxyproviders import Webshare
            key = os.environ.get("WEBSHARE_API_KEY", "").strip()
            if not key:
                raise RuntimeError("WEBSHARE_API_KEY is empty")
            return Webshare(api_key=key)
        if vendor == "brightdata":
            from proxyproviders import BrightData
            key = os.environ.get("BRIGHTDATA_API_KEY", "").strip()
            zone = os.environ.get("BRIGHTDATA_ZONE", "").strip()
            if not key or not zone:
                raise RuntimeError("BRIGHTDATA_API_KEY / BRIGHTDATA_ZONE is empty")
            return BrightData(api_key=key, zone=zone)
        raise RuntimeError(f"unsupported [proxies].vendor: {vendor or '<empty>'}")

    async def fetch(self) -> list[FetchedProxy]:
        provider = self._provider()
        rows = await asyncio.to_thread(provider.list_proxies, True)
        out: list[FetchedProxy] = []
        for row in rows or []:
            protocols = [str(p).lower() for p in (row.protocols or [])]
            scheme = "socks5" if "socks5" in protocols else "http"
            out.append(FetchedProxy(
                scheme=scheme,
                host=str(row.proxy_address),
                port=int(row.port),
                user=row.username or None,
                pw=row.password or None,
                country=str(row.country_code or ""),
            ))
        return out
