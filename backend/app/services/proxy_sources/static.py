# language: Python, file: backend/app/services/proxy_sources/static.py
"""A local file of proxy lines: the operator's own list.

Syntax: `socks5://[user:pass@]host:port`, `http://...`, `socks4://...` or a
bare `host:port` (SOCKS5).  `#` starts a comment; a line with a credential in
it keeps them for the connection but the UI shows only `host:port`.
"""

from __future__ import annotations

import pathlib
from urllib.parse import urlsplit

from . import FetchedProxy, ProxySource

SCHEMES = {"http", "https", "socks4", "socks5", "socks5h"}


def parse_line(line: str) -> FetchedProxy | None:
    text = line.split("#", 1)[0].strip().lstrip("﻿")
    if not text:
        return None
    if "://" not in text:
        text = "socks5://" + text
    parts = urlsplit(text)
    scheme = parts.scheme.lower()
    if scheme not in SCHEMES:
        return None
    try:
        port = int(parts.port or 0)
    except ValueError:
        return None
    if not parts.hostname or not port:
        return None
    if scheme in ("socks5", "socks5h"):
        scheme = "socks5"
    return FetchedProxy(
        scheme=scheme, host=parts.hostname, port=port,
        user=parts.username, pw=parts.password,
    )


class StaticSource(ProxySource):
    name = "static"
    kind = "static"
    description = "a local file of proxy lines (valid_socks5.txt by default)"

    async def fetch(self) -> list[FetchedProxy]:
        path = self.option or getattr(self.config.proxies, "file",
                                      "valid_socks5.txt")
        target = pathlib.Path(path)
        if not target.is_absolute():
            target = pathlib.Path.cwd() / target
        if not target.exists():
            return []
        out: list[FetchedProxy] = []
        for line in target.read_text(encoding="utf-8", errors="replace").splitlines():
            parsed = parse_line(line)
            if parsed is not None:
                out.append(parsed)
        return out
