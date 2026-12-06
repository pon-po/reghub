# language: Python, file: backend/app/core/logging.py
"""Structured JSON logs with secret redaction."""

import json
import threading
import time
from typing import Any

from ..paths import LOG_FILE

_LOCK = threading.Lock()
_SECRET_HINTS = ("password", "token", "secret", "api_key", "authorization")


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: ("****" if any(h in key.lower() for h in _SECRET_HINTS)
                  else _redact(val))
            for key, val in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def log_event(event: str, **fields: Any) -> None:
    record = {"ts": time.time(), "event": event}
    record.update(_redact(fields))
    line = json.dumps(record, ensure_ascii=False, default=str)
    with _LOCK:
        try:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass