# language: Python, file: reghub/providers/registry.py
"""Auto-discovery for provider plugins.

Every module in `reghub.providers` is imported once; every concrete
`BaseProvider` subclass found in it is registered under its `slug`.  A broken
plugin is skipped with a log line so one bad file cannot hide the others.
"""

import importlib
import inspect
import pkgutil
import threading

from .base import BaseProvider

_LOCK = threading.Lock()
_REGISTRY: dict[str, type[BaseProvider]] = {}
_LOADED = False


def discover(force: bool = False) -> dict[str, type[BaseProvider]]:
    global _LOADED
    with _LOCK:
        if _LOADED and not force:
            return dict(_REGISTRY)
        _REGISTRY.clear()
        package = importlib.import_module(__package__)
        for info in pkgutil.iter_modules(package.__path__):
            if info.name in ("base", "registry"):
                continue
            module_name = f"{__package__}.{info.name}"
            try:
                module = importlib.import_module(module_name)
            except Exception as exc:  # a broken plugin must not hide the rest
                try:
                    from ..log import log_raw
                    log_raw(f"PROVIDER_LOAD_FAILED {module_name}: "
                            f"{type(exc).__name__}: {exc}")
                except Exception:
                    pass
                continue
            for _, obj in inspect.getmembers(module, inspect.isclass):
                if (issubclass(obj, BaseProvider) and obj is not BaseProvider
                        and not inspect.isabstract(obj)
                        and getattr(obj, "slug", "")):
                    _REGISTRY[obj.slug] = obj
        _LOADED = True
        return dict(_REGISTRY)


def get_provider(slug: str) -> type[BaseProvider]:
    registry = discover()
    if slug not in registry:
        raise KeyError(f"unknown provider '{slug}'; available: "
                       f"{', '.join(sorted(registry)) or 'none'}")
    return registry[slug]


def all_providers() -> list[type[BaseProvider]]:
    found = discover()
    return [found[slug] for slug in sorted(found)]