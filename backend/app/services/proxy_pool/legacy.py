# language: Python, file: backend/app/services/proxy_pool/legacy.py
"""One-time import of the pre-v2 proxy stores into the `proxies` table.

Old code kept three disconnected stores.  Nothing reads them after the import;
they are left on disk as an archive and a marker records what was migrated.

Sources:
  * `[proxies].file` (valid_socks5.txt) — lines, credentials included;
  * `backend/proxy_state.json`          — page health (status/latency/country);
  * `proxy_health.db`                   — engine health (only rows alive now).

Set `REGHUB_PROXY_IMPORT=0` to skip the import (tests do).
"""

from __future__ import annotations

import json
import os
import pathlib
import sqlite3
import time

from ..proxy_sources.static import parse_line
from . import store

MARKER_NAME = "proxies.legacy.json"


def _marker_path() -> pathlib.Path:
    from ...paths import BACKEND_DIR
    return pathlib.Path(BACKEND_DIR) / MARKER_NAME


def _from_file(path: pathlib.Path) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parsed = parse_line(line)
        if parsed is None:
            continue
        key = f"{parsed.protocol}|{parsed.host}|{parsed.port}"
        rows[key] = {
            "host": parsed.host, "port": parsed.port,
            "protocol": parsed.protocol, "user": parsed.user,
            "pw": parsed.pw, "source": "legacy:file",
            "status": "unknown",
        }
    return rows


def _merge_state(rows: dict[str, dict], path: pathlib.Path) -> int:
    if not path.exists():
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    merged = 0
    for host_port, entry in (data or {}).items():
        host, _, port = host_port.partition(":")
        if not port.isdigit():
            continue
        key = f"socks5|{host}|{int(port)}"
        row = rows.setdefault(key, {
            "host": host, "port": int(port), "protocol": "socks5",
            "user": None, "pw": None, "source": "legacy:state",
        })
        status = str(entry.get("status") or "unknown")
        if status in ("alive", "dead", "blocked", "unknown"):
            row["status"] = status
        if entry.get("latency") is not None:
            row["latency_ms"] = float(entry["latency"])
        if entry.get("country"):
            row["country"] = str(entry["country"])
        merged += 1
    return merged


def _merge_health(rows: dict[str, dict], path: pathlib.Path) -> int:
    if not path.exists():
        return 0
    merged = 0
    now = time.time()
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return 0
    try:
        cursor = conn.execute(
            "SELECT host, latency, dead_until FROM exit "
            "WHERE ok = 1 AND dead_until < ?", (now,))
        for host_port, latency, _dead_until in cursor.fetchall():
            host, _, port = str(host_port).partition(":")
            if not port.isdigit():
                continue
            key = f"socks5|{host}|{int(port)}"
            row = rows.setdefault(key, {
                "host": host, "port": int(port), "protocol": "socks5",
                "user": None, "pw": None, "source": "legacy:health",
            })
            row["status"] = "alive"
            if latency:
                row["latency_ms"] = float(latency)
            merged += 1
    except sqlite3.Error:
        return merged
    finally:
        conn.close()
    return merged


def import_legacy(config) -> dict:
    if os.environ.get("REGHUB_PROXY_IMPORT", "1").strip().lower() in (
            "0", "false", "no", "off"):
        return {"imported": 0, "skipped": "disabled by REGHUB_PROXY_IMPORT"}
    marker = _marker_path()
    if store.count_all() or marker.exists():
        return {"imported": 0, "skipped": "pool not empty or marker present"}

    root = pathlib.Path.cwd()
    rows = _from_file(root / str(config.proxies.file or "valid_socks5.txt"))
    state_count = _merge_state(rows, root / "backend" / "proxy_state.json")
    health_count = _merge_health(rows, root / "proxy_health.db")

    inserted, updated, _ids = store.upsert(rows.values())
    for row in rows.values():
        if row.get("status") and row["status"] != "unknown":
            found = store.rows_by_host_ports([f"{row['host']}:{row['port']}"])
            for item in found:
                if item["protocol"] == row["protocol"]:
                    store.set_status(int(item["id"]), row["status"])
    summary = {
        "imported": inserted + updated,
        "from_file": len(rows),
        "from_state": state_count,
        "from_health": health_count,
        "at": time.time(),
    }
    try:
        marker.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    except OSError:
        pass
    return summary
