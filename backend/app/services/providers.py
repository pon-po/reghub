# language: Python, file: backend/app/services/providers.py
"""The provider catalog: seeded by the registry, read-only for the dashboard.

Providers are a dev-mode asset.  At process start the registry writes one row
per plugin into SQLite; every later read comes from that table.  There is no
endpoint that edits a provider, because the operator-facing dashboard is meant
for choosing where to register, not for authoring the plugin contract.
"""

import os
import sqlite3

from reghub.providers.registry import all_providers, get_provider

from ..core import db
from ..core.config import load_config, public_config


def catalog(cfg=None) -> list[dict]:
    """Registry + dev config -> one seed row per plugin."""
    cfg = cfg if cfg is not None else load_config()
    out = []
    for order, cls in enumerate(all_providers()):
        conf = cfg.providers.get(cls.slug)
        base_url = (conf.base_url if conf and conf.base_url else "") \
            or getattr(cls, "base_url", "")
        model = (conf.model if conf and conf.model else "") \
            or getattr(cls, "model", "") or getattr(cls, "free_model", "")
        out.append({
            "slug": cls.slug,
            "display_name": cls.display_name,
            "base_url": base_url,
            "model": model,
            "needs_proxy": bool(cls.needs_proxy),
            "needs_email": bool(cls.needs_email),
            "enabled": bool(conf.enabled) if conf else True,
            "warning": getattr(cls, "warning_code", ""),
            "sort_order": order,
        })
    return out


def seed_providers() -> int:
    """Write the catalog.  Called once per process, never from the UI."""
    return db.sync_providers(catalog())


def _ensure_seeded() -> list[dict]:
    """Reseed when the table is missing a plugin the registry offers.

    A new file in `reghub/providers/` therefore shows up on the next page
    load instead of waiting for a process restart; `pkgutil` rediscovers files
    on every call, so no import cache stands in the way.
    """
    try:
        rows = db.list_providers()
    except sqlite3.OperationalError:
        db.init_db()
        rows = []
    registry = {cls.slug for cls in all_providers()}
    stored = {row["slug"] for row in rows}
    # Either direction: a new file appears, a deleted one stops being offered.
    if not rows or registry ^ stored:
        seed_providers()
        rows = db.list_providers()
    return rows


def list_providers() -> list[dict]:
    """Catalog rows plus the readiness verdict the picker shows.

    Every field is resolved live: `catalog()` reads the dev config for
    `base_url`/`model`, `readiness()` reads it for `enabled` and the blockers.
    The seeded table stays the durable mirror (and what `GET /api/providers`
    used to serve), but a stale row must never outvote the config -- flipping a
    provider on or changing its model has to show up on the next page load.
    """
    _ensure_seeded()
    cfg = load_config()
    out = []
    for row in catalog(cfg):
        check = readiness(row["slug"], cfg)
        out.append({
            "slug": row["slug"],
            "display_name": row["display_name"],
            "base_url": row["base_url"],
            "model": row["model"],
            "needs_proxy": row["needs_proxy"],
            "needs_email": row["needs_email"],
            "enabled": check["enabled"],
            "prepared": check["prepared"],
            "warning": row["warning"],
            "reasons": check["reasons"],
        })
    return out


def readiness(slug: str = "tokenharbor", cfg=None) -> dict:
    """What still blocks a run, in operator language, with no secrets."""
    cfg = cfg if cfg is not None else load_config()
    reasons: list[str] = []

    try:
        cls = get_provider(slug)
    except KeyError:
        return {"slug": slug, "enabled": False, "prepared": False,
                "reasons": ["provider unknown"]}

    conf = cfg.providers.get(slug)
    enabled = bool(conf.enabled) if conf else True
    if conf is None:
        reasons.append("provider has no config entry")
    elif not conf.enabled:
        reasons.append("provider is disabled")

    if not cfg.telegram.bot_token:
        reasons.append("telegram bot token is empty")
    if not cfg.telegram.owner_id:
        reasons.append("telegram owner id is empty")

    # A direct provider talks to its own API host; demanding a proxy would
    # block a run that never opens a SOCKS5 connection.  The pool, not the file,
    # is the source of truth now -- an empty file with rows in the DB is fine.
    if cls.needs_proxy:
        try:
            from .proxy_pool import store as proxy_store
            available = proxy_store.count_available()
        except Exception:  # noqa: BLE001 - readiness must never raise
            available = 0
        if available <= 0:
            reasons.append("no usable proxies in the pool")

    # Dropmail is the primary mailbox backend and reads its own token straight
    # from the environment, so the temp-mail key alone is not the whole story.
    if cls.needs_email and not (cfg.temp_mail.api_key
                                or os.environ.get("DROPMAIL_TOKEN")):
        reasons.append("mail credential is empty (TEMP_MAIL_API_KEY / "
                       "DROPMAIL_TOKEN)")

    # A static signup gate is not a missing setting: no config flip makes the
    # provider able to create an account, so it belongs in the same verdict.
    # The gate text is the plugin's own, which keeps the panel and the run
    # summary telling the same story.
    gate = getattr(cls, "registration_gate", "")
    if gate:
        reasons.append(f"signup is blocked: {gate}")

    return {"slug": slug, "enabled": enabled, "prepared": not reasons,
            "reasons": reasons}


def provider_status_map() -> dict:
    return {item["slug"]: item for item in list_providers()}


def settings_snapshot() -> dict:
    cfg = load_config()
    return {
        "config": public_config(cfg),
        "providers": list_providers(),
    }