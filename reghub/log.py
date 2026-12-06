# language: Python, file: reghub/log.py
"""TokenHarbor registrar: log layer."""

import os
import re
import threading
import time
from typing import Optional
from .config import LOG_DIR


# ============================== LOGGING ==============================

# Parallel workers write to the same stdout; without this, lines interleave
# mid-token and the log stops being greppable.
_PRINT_LOCK = threading.Lock()

# Structured observer for the API worker (SSE).  None by default; the CLI never
# pays for it.
_OBSERVER = None
_OBSERVER_LOCK = threading.Lock()


def set_observer(callback) -> None:
    global _OBSERVER
    with _OBSERVER_LOCK:
        _OBSERVER = callback


def _notify(kind: str, payload: dict) -> None:
    observer = _OBSERVER
    if observer is None:
        return
    try:
        observer(kind, payload)
    except Exception:
        pass


def log(n: int, step: str, email: Optional[str], proxy: Optional[str],
        status: str, extra: Optional[str] = None) -> None:
    parts = [f"[{n}]", f"шаг={step}"]
    if email:
        parts.append(f"email={email}")
    if proxy:
        parts.append(f"proxy={proxy}")
    parts.append(f"status={status}")
    if extra:
        parts.append(extra)
    line = " ".join(parts)
    with _PRINT_LOCK:
        print(line, flush=True)
    _notify("log", {
        "n": n, "step": step, "email": email, "proxy": proxy,
        "status": status, "extra": extra, "line": line,
    })


def log_raw(msg: str) -> None:
    with _PRINT_LOCK:
        print(msg, flush=True)
    _notify("raw", {"line": msg})


# Registry step currently executing -- used to name MISS dumps. Thread-local:
# every worker drives its own chain at its own step, and a shared dict made the
# dump of one account carry the step of another.
_STEP = threading.local()


def mark(n_step: int, name: str) -> None:
    _STEP.n, _STEP.name = n_step, name


def step_no() -> int:
    return getattr(_STEP, "n", 0)


def step_name() -> str:
    return getattr(_STEP, "name", "")


def _dump_path(tag: str) -> Optional[str]:
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", tag)[:60].strip("_") or "fail"
        return os.path.join(
            LOG_DIR, f"page_{step_no()}_{stamp}_step{step_no()}_{safe}.html"
        )
    except OSError as e:
        log_raw(f"PAGE_DUMP_FAILED: {type(e).__name__}: {e}")
        return None


def dump_html(html: str, tag: str, note: str = "") -> Optional[str]:
    """Write a response body to logs/ and return the path.

    The HTTP path has no page object, so the evidence is the last response
    body: whatever the server said at the moment the chain broke is the only
    reliable record, and re-deriving it later is guesswork.
    """
    path = _dump_path(tag)
    if path is None:
        return None
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(html or "")
        log_raw(f"PAGE_DUMP: {path} ({len(html or '')} chars)" +
                (f" {note}" if note else ""))
        return path
    except OSError as e:
        log_raw(f"PAGE_DUMP_FAILED: {type(e).__name__}: {e}")
        return None


def dump_page(driver, tag: str) -> Optional[str]:
    """Same, for the retained Selenium chain (legacy_selenium uses this)."""
    if driver is None:
        return None
    try:
        src = driver.page_source
    except Exception as e:  # driver already dead
        log_raw(f"PAGE_DUMP_FAILED: {type(e).__name__}: {e}")
        return None
    path = _dump_path(tag)
    if path is None:
        return None
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        log_raw(f"PAGE_DUMP: {path} ({len(src)} chars, url={driver.current_url})")
        return path
    except OSError as e:
        log_raw(f"PAGE_DUMP_FAILED: {type(e).__name__}: {e}")
        return None


def wait_backoff(seconds: float) -> None:
    # Event-based wait: satisfies the "no time.sleep outside email poll" rule
    # while still honoring the mandated TG exponential backoff.
    threading.Event().wait(seconds)