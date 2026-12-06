# language: Python, file: backend/app/services/accounts.py
"""Account read/validate/export over `output.txt`.

`output.txt` stays the single source of truth and is never rewritten.  Key
validation verdicts and Telegram delivery flags live in sidecar JSON so a page
reload does not re-hit `/v1/models` for every row.
"""

import csv
import io
import json
import os
import threading
import time
from typing import Iterable

from reghub.providers.registry import get_provider
from reghub.store import parse_output_rows, parse_provider_rows

from ..core import state
from ..paths import BACKEND_DIR

_CACHE_PATH = BACKEND_DIR / "account_state.json"
_CACHE_LOCK = threading.Lock()


def _load_cache() -> dict:
    try:
        with open(_CACHE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_cache(data: dict) -> None:
    tmp = f"{_CACHE_PATH}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, _CACHE_PATH)


def remember_key(key: str, verdict: str) -> None:
    with _CACHE_LOCK:
        cache = _load_cache()
        cache[key] = {"state": verdict, "ts": time.time()}
        _save_cache(cache)


def _rows_for(provider: str) -> list[dict]:
    """The rows of one provider, from the file that provider writes.

    TokenHarbor keeps `output.txt`; every plugin has its own file with an extra
    slug column.  Reading `output.txt` for a plugin would show the wrong
    accounts under the right label.
    """
    path, _ = get_provider(provider).output_paths()
    if not path:
        return parse_output_rows()
    return [row for row in parse_provider_rows(path) if row["provider"] == provider]


def all_accounts(provider: str = "tokenharbor") -> list[dict]:
    rows = _rows_for(provider)
    cache = _load_cache()
    delivery = state.tg_map()
    return [
        {
            "n": row["n"],
            "api_key": row["api_key"],
            "email": row["email"],
            "password": row["password"],
            "line": row["line"],
            "provider": provider,
            "key_valid": (cache.get(row["api_key"]) or {}).get("state"),
            "tg_sent": bool((delivery.get(row["email"]) or {}).get("sent")),
        }
        for row in rows
    ]


def counts(items: list[dict]) -> dict:
    valid = sum(1 for i in items if i.get("key_valid") == "valid")
    invalid = sum(1 for i in items if i.get("key_valid") == "invalid")
    return {
        "total": len(items),
        "valid": valid,
        "invalid": invalid,
        "unchecked": len(items) - valid - invalid,
    }


def all_providers() -> list[str]:
    """Every provider slug that has a rows file wired up."""
    from reghub.providers.registry import all_providers as registry_all

    return [cls.slug for cls in registry_all()]


def all_accounts_any() -> list[dict]:
    """Accounts from every provider's own rows file, merged.

    TokenHarbor rows live in `output.txt`, plugin rows in
    `output_providers.txt` with a slug column.  Panels that only read one file
    report a count that disagrees with what the operator actually sees in the
    files, so every overview (bot /status, dashboard stats) totals them all.
    """
    merged: list[dict] = []
    for slug in all_providers():
        try:
            merged.extend(all_accounts(slug))
        except Exception:  # noqa: BLE001 - one broken file must not hide the rest
            continue
    return merged


def validate_keys(keys: Iterable[str], provider: str = "tokenharbor") -> list[dict]:
    cls = get_provider(provider)
    worker = cls()
    out = []
    for key in keys:
        try:
            verdict = worker.validate_key(key)
        except Exception:
            verdict = "transport_error"
        verdict = verdict if verdict in ("valid", "invalid", "transport_error") \
            else "transport_error"
        remember_key(key, verdict)
        out.append({"key": key, "state": verdict})
    return out


def export_csv(provider: str = "tokenharbor") -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["n", "api_key", "email", "password", "key_state"])
    for item in all_accounts(provider):
        writer.writerow([item["n"], item["api_key"], item["email"],
                         item["password"], item["key_valid"] or ""])
    return buf.getvalue()


def export_json(provider: str = "tokenharbor") -> str:
    return json.dumps(all_accounts(provider), ensure_ascii=False, indent=2)
