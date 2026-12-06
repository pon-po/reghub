# language: Python, file: backend/app/core/state.py
"""Small JSON sidecars: Telegram delivery flags and proxy health.

These are infrastructure state, not account storage.  The account record remains
`output.txt`; this only remembers "was this row sent to Telegram" and "when was
this proxy last checked".
"""

import json
import os
import threading
import time
from typing import Optional

from ..paths import PROXY_STATE, TG_STATE

_LOCK = threading.Lock()


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path, data) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ----- telegram delivery -------------------------------------------------

def tg_map() -> dict:
    return _load(TG_STATE, {})


def mark_tg_sent(email: str, task_id: str = "") -> None:
    with _LOCK:
        data = tg_map()
        data[email] = {"sent": True, "ts": time.time(), "task": task_id}
        _save(TG_STATE, data)


def is_tg_sent(email: str) -> bool:
    item = tg_map().get(email) or {}
    return bool(item.get("sent"))


def tg_sent_count() -> int:
    return sum(1 for item in tg_map().values() if item.get("sent"))


# ----- proxies -----------------------------------------------------------

def proxy_map() -> dict:
    return _load(PROXY_STATE, {})


def proxy_entry(host_port: str) -> dict:
    return proxy_map().get(host_port) or {}


def update_proxy(host_port: str, **fields) -> None:
    with _LOCK:
        data = proxy_map()
        entry = data.get(host_port) or {}
        entry.update(fields)
        entry.setdefault("uses", 0)
        data[host_port] = entry
        _save(PROXY_STATE, data)


def set_proxy_health(host_port: str, ok: bool, latency: Optional[float],
                     ip: str = "", country: str = "",
                     error: str = "") -> None:
    update_proxy(
        host_port, status="alive" if ok else "dead",
        latency=round(latency, 3) if latency is not None else None,
        ip=ip or "", country=country or "", error=error,
        last_checked=time.time(),
    )


def prune_proxies(host_ports: set[str]) -> None:
    with _LOCK:
        data = proxy_map()
        for key in list(data):
            if key not in host_ports:
                data.pop(key, None)
        _save(PROXY_STATE, data)