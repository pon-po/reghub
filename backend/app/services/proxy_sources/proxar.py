# language: Python, file: backend/app/services/proxy_sources/proxar.py
"""proxar: public-list scraper used as volume/fallback behind proxmint.

`Proxar.get_proxies(save_to_file=False)` returns `{protocol: [url, ...]}`.
Only SOCKS5 rows are kept (the registrar's HTTP chain speaks SOCKS5).
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from . import FetchedProxy, ProxySource

SUPPORTED = {"socks5", "socks5h"}


def parse_url(url: str) -> FetchedProxy | None:
    text = url.strip()
    if not text:
        return None
    if "://" not in text:
        text = "socks5://" + text
    parts = urlsplit(text)
    scheme = parts.scheme.lower()
    if scheme not in SUPPORTED:
        return None
    try:
        port = int(parts.port or 0)
    except ValueError:
        return None
    if not parts.hostname or not port:
        return None
    return FetchedProxy(
        scheme="socks5", host=parts.hostname, port=port,
        user=parts.username, pw=parts.password,
    )


class ProxarSource(ProxySource):
    name = "proxar"
    kind = "free"
    description = "proxar public lists (several sources, raw and unfiltered)"

    @classmethod
    def available(cls) -> bool:
        try:
            import proxar  # noqa: F401
        except Exception:
            return False
        return True

    async def fetch(self) -> list[FetchedProxy]:
        from proxar import Proxar

        from ...paths import BACKEND_DIR

        storage = Path(BACKEND_DIR) / "proxar"
        data = await Proxar(storage_dir=storage).get_proxies(save_to_file=False)
        out: list[FetchedProxy] = []
        for protocol, urls in (data or {}).items():
            if "socks5" not in str(protocol).lower():
                continue
            for url in urls or []:
                parsed = parse_url(str(url))
                if parsed is not None:
                    out.append(parsed)
        return out
