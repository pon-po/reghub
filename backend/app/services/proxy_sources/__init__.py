# language: Python, file: backend/app/services/proxy_sources/__init__.py
"""Proxy source plugins.

A source is a module in this package with one `ProxySource` subclass: it
declares `name`, `kind`, `description` and implements `async fetch()`.  The
scheduler rescans the package on every scrape, so dropping a new `.py` file
here is all it takes to add a source.

Which sources run is `[proxies].sources` in config.toml:

    sources = ["proxmint", "proxar", "static:valid_socks5.txt"]

An entry is either the bare plugin name or `name:<option>` (the option is
handed to the plugin; `static` uses it as a file path, `proxyproviders` ignores
it and reads `[proxies].vendor`).

Third-party implementations used by the bundled plugins:
  proxmint       — live, recently-proven free proxies (https://proxmint.com)
  proxar         — scrapes several public lists (fallback / volume)
  proxyproviders — paid vendors (Webshare, Bright Data), opt-in via `vendor`
"""

from __future__ import annotations

import importlib
import pkgutil
from abc import ABC, abstractmethod
from dataclasses import dataclass

from reghub.proxy import Proxy


@dataclass
class FetchedProxy:
    """One row a source produced, before it reaches the database."""

    scheme: str
    host: str
    port: int
    user: str | None = None
    pw: str | None = None
    country: str = ""
    latency_ms: float | None = None

    @property
    def protocol(self) -> str:
        return self.scheme.lower()

    @property
    def host_port(self) -> str:
        return f"{self.host}:{self.port}"

    def to_proxy(self) -> Proxy:
        return Proxy(scheme=self.scheme, host=self.host, port=self.port,
                     user=self.user, pw=self.pw,
                     raw=f"{self.scheme}://{self.host}:{self.port}")


class ProxySource(ABC):
    """One way to obtain proxies.  Subclasses are discovered by filename."""

    name: str = ""
    kind: str = "free"          # free | vendor | static
    description: str = ""

    def __init__(self, config=None, spec: str = ""):
        self.config = config
        self.spec = spec

    @classmethod
    def available(cls) -> bool:
        """False when the plugin's optional third-party package is missing."""
        return True

    @abstractmethod
    async def fetch(self) -> list[FetchedProxy]:
        """Return the source's current list.  Network errors propagate."""
        raise NotImplementedError

    @property
    def option(self) -> str:
        """The part after `name:` in the config entry (may be empty)."""
        return self.spec.split(":", 1)[1] if ":" in self.spec else ""


def discover() -> dict[str, type[ProxySource]]:
    """Import every module in this package and collect its source classes."""
    import backend.app.services.proxy_sources as package

    found: dict[str, type[ProxySource]] = {}
    for info in pkgutil.iter_modules(package.__path__):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{package.__name__}.{info.name}")
        for value in vars(module).values():
            if (isinstance(value, type) and issubclass(value, ProxySource)
                    and value is not ProxySource and value.name):
                found[value.name] = value
    return found


def configured_specs(config) -> list[str]:
    return [str(item).strip() for item in (config.proxies.sources or [])
            if str(item).strip()]


def enabled_sources(config) -> list[ProxySource]:
    """Instantiate the sources named in `[proxies].sources`, in that order."""
    classes = discover()
    instances: list[ProxySource] = []
    for spec in configured_specs(config):
        name = spec.split(":", 1)[0].strip()
        cls = classes.get(name)
        if cls is None:
            continue
        if not cls.available():
            continue
        instances.append(cls(config, spec))
    return instances
