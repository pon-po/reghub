# language: Python, file: tests/test_backend_config.py
"""Settings persistence: secrets are masked on read and never overwritten by
a masked value coming back from the UI."""

import tomllib

import pytest

from backend.app.core.config import (
    SECRET_SET, AppConfig, GeneralSettings, ProviderSettings, TelegramSettings,
    apply_update, dump_toml, load_config, mask_secret, public_config,
    reset_local, save_raw,
)


def test_mask_secret_only_signals_presence():
    assert mask_secret("real-token") == SECRET_SET
    assert mask_secret("") == ""


def test_public_config_hides_every_secret():
    cfg = AppConfig(telegram=TelegramSettings(bot_token="tg-secret",
                                              owner_id="42"))
    cfg.providers["tokenharbor"] = ProviderSettings(
        account_password="hunter2")
    cfg.general.default_password = "secret-password"

    shown = public_config(cfg)

    assert shown["telegram"]["bot_token"] == SECRET_SET
    assert shown["telegram"]["owner_id"] == "42"
    assert shown["providers"]["tokenharbor"]["account_password"] == SECRET_SET
    assert shown["general"]["default_password"] == SECRET_SET


def test_reveal_flag_is_explicit():
    cfg = AppConfig(telegram=TelegramSettings(bot_token="tg-secret"))
    assert public_config(cfg, reveal=True)["telegram"]["bot_token"] == \
        "tg-secret"


def test_apply_update_keeps_the_stored_secret(local_config):
    base = public_config(load_config())

    first = dict(base)
    first["telegram"] = dict(base["telegram"], bot_token="tok-1")
    first["general"] = dict(base["general"], default_password="secret-password")
    apply_update(first)
    assert load_config().telegram.bot_token == "tok-1"

    second = dict(base)
    second["telegram"] = dict(base["telegram"], bot_token=SECRET_SET)
    second["general"] = dict(base["general"], default_password=SECRET_SET)
    apply_update(second)
    assert load_config().telegram.bot_token == "tok-1"
    assert load_config().general.default_password == "secret-password"


def test_apply_update_persists_a_plain_value(local_config):
    base = public_config(load_config())
    payload = dict(base)
    payload["general"] = dict(base["general"], default_language="en",
                              onboarded=True)

    apply_update(payload)
    saved = tomllib.loads(local_config.read_text(encoding="utf-8"))

    assert saved["general"]["default_language"] == "en"
    assert saved["general"]["onboarded"] is True


def test_dump_toml_is_valid_toml():
    cfg = load_config()
    cfg.general = GeneralSettings(default_language="ru", theme="light")

    parsed = tomllib.loads(dump_toml(cfg))

    assert parsed["general"]["theme"] == "light"
    assert "tokenharbor" in parsed["providers"]


def test_save_raw_rejects_broken_toml(local_config):
    with pytest.raises(ValueError):
        save_raw("this is [not = toml")


def test_save_raw_does_not_replace_config_on_schema_error(local_config):
    original = '[general]\ntheme = "light"\n'
    save_raw(original)
    before = local_config.read_bytes()
    with pytest.raises(ValueError):
        save_raw('[general]\ntheme = 42\n')
    assert local_config.read_bytes() == before
    assert load_config().general.theme == "light"


def test_save_raw_does_not_duplicate_sections_that_are_already_there(local_config):
    local_config.write_text('[auth]\nusername = "owner"\n', encoding="utf-8")
    save_raw(dump_toml(load_config()) + '\n[auth]\nusername = "owner"\n')

    text = local_config.read_text(encoding="utf-8")
    assert text.count("[auth]") == 1
    assert tomllib.loads(text)["auth"]["username"] == "owner"


def test_reset_local_falls_back_to_committed_defaults(local_config):
    base = public_config(load_config())
    payload = dict(base)
    payload["general"] = dict(base["general"], theme="light")
    local_config.write_text('[auth]\nusername = "owner"\n', encoding="utf-8")
    apply_update(payload)
    assert load_config().general.theme == "light"

    cfg = reset_local()

    assert cfg.general.theme != "light" or cfg.general.theme == "dark"
    # The owner block is not part of the reset.
    assert tomllib.loads(local_config.read_text(encoding="utf-8"))["auth"][
        "username"] == "owner"
