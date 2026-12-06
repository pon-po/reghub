# language: Python, file: backend/app/core/config.py
"""Pydantic settings: config.toml -> config.local.toml -> .env.

`config.toml` is committed defaults.  `config.local.toml` is the user override
and is written by the Settings UI.  Secrets come from the environment (loaded
from the repo-root `.env` by `reghub.config`) and always win.
"""

import copy
import os
import tempfile
import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from ..paths import CONFIG_DEFAULT, CONFIG_LOCAL, ROOT
from reghub.providers.registry import all_providers

SECRET_SET = "__SET__"
SECRET_KEEP = "__KEEP__"


class GeneralSettings(BaseModel):
    default_password: str = ""
    default_language: str = "ru"
    theme: str = "dark"
    style: str = "strict"
    accent: str = "indigo"
    onboarded: bool = False


class TelegramSettings(BaseModel):
    bot_token: str = ""
    owner_id: str = ""
    group_chat_id: str = ""
    enabled: bool = True
    # Public HTTPS address of the panel; when set, /start gains a Mini App
    # button and the bot's menu button opens it (Telegram requires HTTPS).
    webapp_url: str = ""


class TempMailSettings(BaseModel):
    provider: str = "dropmail"
    base_url: str = "https://dropmail.me"
    api_key: str = ""
    poll_interval_sec: int = 5
    poll_timeout_sec: int = 300


class ProxySettings(BaseModel):
    """The pool's runtime policy.  Every key here is read by the scheduler,
    the validator or the lease manager (unlike the pre-v2 block, which was
    mostly decorative)."""

    enabled: bool = True
    sources: list[str] = Field(default_factory=lambda: [
        "proxmint", "proxar", "static:valid_socks5.txt"])
    file: str = "valid_socks5.txt"       # default for the static source
    check_url: str = "https://api.ipify.org?format=json"
    check_timeout_sec: int = 8
    scrape_interval_minutes: int = 30
    validate_interval_hours: int = 1
    dead_ttl_days: int = 7
    min_pool_size: int = 10
    fail_threshold: int = 3
    rotation_strategy: str = "least_failures"   # random | lru | least_failures
    lease_ttl_sec: int = 300
    vendor: str = ""                            # webshare | brightdata | ""
    scrape_limit: int = 200                     # rows requested per source

    @field_validator("rotation_strategy")
    @classmethod
    def _known_strategy(cls, value: str) -> str:
        value = (value or "least_failures").strip().lower()
        if value not in ("random", "lru", "least_failures"):
            raise ValueError(
                "rotation_strategy must be random, lru or least_failures")
        return value


class ProviderSettings(BaseModel):
    enabled: bool = True
    base_url: str = ""
    model: str = ""
    account_password: str = ""
    timezone: str = ""


class DashboardSettings(BaseModel):
    hidden_widgets: list[str] = Field(default_factory=list)


class SecuritySettings(BaseModel):
    """API surface that stays off unless the operator opts in.

    `/docs` and `/openapi.json` describe every route and are not needed by the
    panel; they are disabled by default and the landing link is hidden.
    """

    expose_docs: bool = False


class OutputSettings(BaseModel):
    """Shapes of the three files a run writes.

    Empty means "the provider's own default", which is what an untouched
    install produces.  A non-empty value is a template: literal text with
    `{field}` placeholders from `reghub.rowfmt.FIELDS`.
    """

    row_format: str = ""
    provider_row_format: str = ""
    credentials_format: str = ""

    @field_validator("row_format", "provider_row_format", "credentials_format")
    @classmethod
    def _valid_template(cls, value: str, info) -> str:
        from reghub import rowfmt

        text = rowfmt.normalize(value or "")
        problems = rowfmt.validate(text)
        if problems:
            raise ValueError("; ".join(problems))
        if not text:
            return ""
        # The two that are joined back to a rows file need the key columns, or
        # validation and credentials simply stop lining up.
        required = ("provider", "n") if info.field_name != "row_format" else ()
        missing = [name for name in required if "{" + name + "}" not in text]
        if missing:
            raise ValueError(
                "template must keep "
                + ", ".join("{" + name + "}" for name in missing))
        return text


class AppConfig(BaseModel):
    general: GeneralSettings = Field(default_factory=GeneralSettings)
    telegram: TelegramSettings = Field(default_factory=TelegramSettings)
    temp_mail: TempMailSettings = Field(default_factory=TempMailSettings)
    proxies: ProxySettings = Field(default_factory=ProxySettings)
    output: OutputSettings = Field(default_factory=OutputSettings)
    providers: dict[str, ProviderSettings] = Field(default_factory=dict)
    dashboard: DashboardSettings = Field(default_factory=DashboardSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)


class EnvSecrets(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT / ".env"), env_file_encoding="utf-8",
        extra="ignore", case_sensitive=False,
    )
    tg_bot_token: str = ""
    tg_owner_id: str = ""
    tg_group_chat_id: str = ""
    tg_webapp_url: str = ""
    temp_mail_api_key: str = ""
    dropmail_token: str = ""
    tokenharbor_password: str = ""


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _read_toml(path: Path) -> dict:
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise RuntimeError(f"cannot read {path}: {e}")


def _provider_defaults() -> dict[str, dict]:
    out = {}
    for cls in all_providers():
        schema = cls.config_schema or {}
        props = schema.get("properties") or {}
        defaults = {
            "enabled": True,
            "base_url": props.get("base_url", {}).get("default", ""),
            "model": (props.get("model", {}).get("default", "") or
                      getattr(cls, "model", "") or
                      getattr(cls, "free_model", "")),
            "account_password": getattr(cls, "account_password", "") or
            props.get("account_password", {}).get("default", ""),
            "timezone": props.get("timezone", {}).get("default", ""),
        }
        out[cls.slug] = defaults
    return out


def load_config() -> AppConfig:
    return _resolve_config(_read_toml(CONFIG_LOCAL))


def _resolve_config(override: dict) -> AppConfig:
    raw = _deep_merge(_read_toml(CONFIG_DEFAULT), override)

    providers = dict(raw.get("providers") or {})
    for slug, defaults in _provider_defaults().items():
        providers[slug] = _deep_merge(defaults, providers.get(slug) or {})
    raw["providers"] = providers

    cfg = AppConfig.model_validate(raw)

    env = EnvSecrets()
    if env.tg_bot_token:
        cfg.telegram.bot_token = env.tg_bot_token
    if env.tg_owner_id:
        cfg.telegram.owner_id = env.tg_owner_id
    if env.tg_group_chat_id:
        cfg.telegram.group_chat_id = env.tg_group_chat_id
    if env.tg_webapp_url:
        cfg.telegram.webapp_url = env.tg_webapp_url
    if env.temp_mail_api_key:
        cfg.temp_mail.api_key = env.temp_mail_api_key
    elif not cfg.temp_mail.api_key and env.dropmail_token:
        # `DROPMAIL_TOKEN` is the same secret under its registry name; without
        # this the panel showed an empty token field while the worker was
        # happily using the one from `.env`.
        cfg.temp_mail.api_key = env.dropmail_token
    if env.tokenharbor_password:
        if "tokenharbor" not in cfg.providers:
            cfg.providers["tokenharbor"] = ProviderSettings()
        cfg.providers["tokenharbor"].account_password = env.tokenharbor_password
    return cfg


# ----- serialization ------------------------------------------------------

def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    text = str(value).replace("\\", "\\\\").replace("\"", "\\\"")
    text = text.replace("\n", "\\n")
    return f"\"{text}\""


def dump_toml(cfg: AppConfig) -> str:
    lines: list[str] = []
    for section in ("general", "telegram", "temp_mail", "proxies", "output",
                    "security"):
        data = getattr(cfg, section).model_dump()
        lines.append(f"[{section}]")
        for key, value in data.items():
            lines.append(f"{key} = {_toml_value(value)}")
        lines.append("")
    for slug, provider in cfg.providers.items():
        lines.append(f"[providers.{slug}]")
        for key, value in provider.model_dump().items():
            lines.append(f"{key} = {_toml_value(value)}")
        lines.append("")
    lines.append("[dashboard]")
    lines.append(f"hidden_widgets = {_toml_value(cfg.dashboard.hidden_widgets)}")
    lines.append("")
    return "\n".join(lines)


def save_config(cfg: AppConfig) -> None:
    save_raw(dump_toml(cfg))


def _preserved_sections(exclude: set[str] | None = None) -> str:
    """Render the sections `AppConfig` does not own, chiefly `[auth]`.

    The owner block lives in the same file but is read by `api.auth`; a routine
    save or reset must not silently delete the login credentials and signing
    key.  Sections already present in the new text are skipped so a hand-edited
    file cannot end up with a duplicate table.
    """
    preserved = {
        key: value for key, value in _read_toml(CONFIG_LOCAL).items()
        if key not in AppConfig.model_fields and key not in (exclude or set())
    }
    if not preserved:
        return ""
    return "\n\n" + "\n".join(
        f"[{section}]\n" + "\n".join(
            f"{name} = {_toml_value(value)}"
            for name, value in (body or {}).items())
        for section, body in preserved.items()) + "\n"


def save_raw(text: str) -> AppConfig:
    """Validate raw TOML, then persist it as the local override."""
    try:
        override = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"invalid TOML: {e}")
    cfg = _resolve_config(override)
    # The Settings UI sends only the sections `AppConfig` knows.
    text = text.rstrip() + _preserved_sections(set(override))
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                         dir=CONFIG_LOCAL.parent, delete=False) as f:
            tmp = Path(f.name)
            f.write(text)
        os.replace(tmp, CONFIG_LOCAL)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return cfg


def reset_local() -> AppConfig:
    # Reset covers the UI-managed settings, not the owner login.
    preserved = _preserved_sections() if CONFIG_LOCAL.exists() else ""
    if preserved:
        CONFIG_LOCAL.write_text(preserved.lstrip("\n"), encoding="utf-8")
    elif CONFIG_LOCAL.exists():
        CONFIG_LOCAL.unlink()
    return load_config()


# ----- secret handling ----------------------------------------------------

def mask_secret(value: str) -> str:
    return SECRET_SET if value else ""


def public_config(cfg: AppConfig, reveal: bool = False) -> dict:
    data = cfg.model_dump()
    if not reveal:
        data["general"]["default_password"] = mask_secret(cfg.general.default_password)
        data["telegram"]["bot_token"] = mask_secret(cfg.telegram.bot_token)
        data["temp_mail"]["api_key"] = mask_secret(cfg.temp_mail.api_key)
        for provider in data["providers"].values():
            provider["account_password"] = mask_secret(
                provider.get("account_password", ""))
    return data


def _merge_secret(section: dict, key: str, old: str) -> str:
    """Resolve one secret field from a settings payload.

    The payload is JSON, so three cases are distinguishable:

      * key absent / null      -> keep the stored value (partial update)
      * ""                     -> clear it (the operator emptied the field)
      * "__SET__" / "__KEEP__" -> keep it (the form echoed the mask back)
      * any other string       -> replace it

    Clearing writes "" to `config.local.toml`; a secret that also comes from
    `.env` stays set at load time, because the environment always wins.
    """
    if key not in section:
        return old
    value = section[key]
    if value is None or value in (SECRET_SET, SECRET_KEEP):
        return old
    return value


def apply_update(payload: dict) -> AppConfig:
    """Validate a full config payload and persist it locally."""
    old = load_config()
    data = copy.deepcopy(payload)
    general = data.setdefault("general", {})
    general["default_password"] = _merge_secret(
        general, "default_password", old.general.default_password)
    telegram = data.setdefault("telegram", {})
    telegram["bot_token"] = _merge_secret(
        telegram, "bot_token", old.telegram.bot_token)
    temp_mail = data.setdefault("temp_mail", {})
    temp_mail["api_key"] = _merge_secret(
        temp_mail, "api_key", old.temp_mail.api_key)
    # Providers are dev-owned.  The dashboard may read the catalog, never
    # rewrite it: whatever the payload claims, the loaded values are kept.
    data["providers"] = {slug: provider.model_dump()
                         for slug, provider in old.providers.items()}
    cfg = AppConfig.model_validate(data)
    save_config(cfg)
    return load_config()
