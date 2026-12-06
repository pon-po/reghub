# language: Python, file: backend/app/services/system.py
"""Host health and version info for the dashboard."""

import os
import platform
import shutil
import sys
import time
from pathlib import Path

from ..paths import ROOT

_STARTED = time.time()

try:  # optional: better numbers when present
    import psutil  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    psutil = None


def _cpu_percent() -> float:
    if psutil is not None:
        try:
            return round(psutil.cpu_percent(interval=0.0), 1)
        except Exception:
            pass
    return round(min(100.0, os.getloadavg()[0] * 100 / (os.cpu_count() or 1)), 1) \
        if hasattr(os, "getloadavg") else 0.0


def _memory_percent() -> float:
    if psutil is not None:
        try:
            return round(psutil.virtual_memory().percent, 1)
        except Exception:
            pass
    return 0.0


def _disk_percent() -> float:
    try:
        usage = shutil.disk_usage(str(ROOT))
        return round(100.0 * usage.used / usage.total, 1)
    except OSError:
        return 0.0


def snapshot() -> dict:
    return {
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.release()}",
        "cpu_percent": _cpu_percent(),
        "memory_percent": _memory_percent(),
        "disk_percent": _disk_percent(),
        "uptime_sec": round(time.time() - _STARTED, 1),
        "version": "2.0.0",
    }


def tail_log(limit: int = 200) -> list[dict]:
    from ..paths import LOG_FILE

    path = Path(LOG_FILE)
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    out = []
    for raw in lines[-limit:]:
        import json

        try:
            record = json.loads(raw)
        except ValueError:
            continue
        event = str(record.get("event") or "log")
        fields = {
            key: value
            for key, value in record.items()
            if key not in ("ts", "event", "level", "msg")
        }
        parts = [str(record.get("msg") or event)]
        parts += [f"{key}={value}" for key, value in fields.items()]
        level = str(record.get("level") or "").lower()
        if not level:
            if "error" in event or "fail" in event:
                level = "error"
            elif "warn" in event or "retry" in event or "blocked" in event:
                level = "warn"
            else:
                level = "info"
        out.append({
            "ts": float(record.get("ts") or 0),
            "level": level,
            "message": " · ".join(parts)[:400],
        })
    return out


def interpreter() -> str:
    return sys.executable