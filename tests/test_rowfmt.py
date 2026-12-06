# language: Python, file: tests/test_rowfmt.py
"""Row templates: validate, render, read back, and the config that pins them."""

import pytest

from reghub import config, rowfmt, store

from reghub.providers.base import Account
from datetime import datetime


# ============================== TEMPLATE ==============================

def test_default_templates_render_the_frozen_rows():
    values = {"n": 7, "api_key": "thk_live_abc", "provider": "tokenharbor"}
    assert rowfmt.render("{n}|{api_key}", values) == "7|thk_live_abc"
    assert (rowfmt.render("{provider}|{n}|{api_key}", values)
            == "tokenharbor|7|thk_live_abc")


def test_bare_column_list_is_accepted_as_shorthand():
    assert rowfmt.normalize("acc_id|api_key") == "{n}|{api_key}"
    assert rowfmt.validate("login|pass|email|api_key") == []
    assert rowfmt.render("acc_id|api_key", {"n": 3, "api_key": "k"}) == "3|k"


@pytest.mark.parametrize("template", ["", "   "])
def test_empty_template_is_the_provider_default(template):
    assert rowfmt.validate(template) == []


def test_unknown_field_and_missing_placeholder_are_rejected():
    assert rowfmt.validate("{n}|{bogus}")
    assert rowfmt.validate("n api key")  # no placeholder, not a column list
    assert rowfmt.validate("{n}|{api_key")  # unbalanced


def test_round_trip_keeps_a_separator_inside_the_last_value():
    parsed = rowfmt.parse("{n}|{api_key}", "7|key|with|pipes")
    assert parsed == {"n": "7", "api_key": "key|with|pipes"}


def test_alias_and_canonical_name_are_one_column():
    assert rowfmt.fields("{acc_id}|{n}|{api_key}") == ["n", "api_key"]
    parsed = rowfmt.parse("{login}|{pass}|{api_key}", "a@x.test|pw|k")
    assert parsed == {"email": "a@x.test", "password": "pw", "api_key": "k"}


# ============================== WRITERS ==============================

def _account(**kw):
    base = dict(provider="tokenharbor", email="a@x.test", password="pw1",
                api_key="thk_live_1", created_at=datetime(2026, 1, 2, 3, 4),
                proxy="1.2.3.4:1080")
    base.update(kw)
    return Account(**base)


def test_template_changes_the_rows_line_but_not_the_default():
    from reghub.providers.registry import get_provider

    provider = get_provider("tokenharbor")()
    account = _account()
    assert provider.account_row(7, "thk_live_abc") == "7|thk_live_abc"

    config.OUTPUT_ROW_FORMAT = "{email}|{password}|{api_key}"
    try:
        assert (provider.account_row(7, "thk_live_abc", account)
                == "a@x.test|pw1|thk_live_abc")
    finally:
        config.OUTPUT_ROW_FORMAT = ""


def test_credentials_template_must_keep_the_join_key(monkeypatch):
    from backend.app.core.config import OutputSettings

    OutputSettings(credentials_format="{provider}|{n}|{email}|{password}")
    with pytest.raises(ValueError):
        OutputSettings(credentials_format="{email}|{password}")
    with pytest.raises(ValueError):
        OutputSettings(provider_row_format="{n}|{api_key}")


# ============================== READ BACK ==============================

def test_custom_output_template_round_trips_through_the_store(store_paths):
    config.OUTPUT_ROW_FORMAT = "{email}|{password}|{api_key}"
    try:
        store.append_output("a@x.test|pw1|thk_live_1")
        store.append_output("b@x.test|pw2|thk_live_2")
        rows = store.parse_output_rows()
    finally:
        config.OUTPUT_ROW_FORMAT = ""
    assert [(r["n"], r["email"], r["api_key"]) for r in rows] == [
        (1, "a@x.test", "thk_live_1"), (2, "b@x.test", "thk_live_2")]


def test_custom_provider_template_round_trips_with_its_credentials(store_paths):
    config.PROVIDER_ROW_FORMAT = "{n}|{provider}|{api_key}"
    config.CREDENTIALS_ROW_FORMAT = "{provider}|{n}|{email}|{password}"
    try:
        store.append_output("4|cheapllm|sk-1", str(store_paths.providers_output))
        store.append_credential("cheapllm|4|a@x.test|pw1")
        rows = store.parse_provider_rows(str(store_paths.providers_output))
    finally:
        config.PROVIDER_ROW_FORMAT = ""
        config.CREDENTIALS_ROW_FORMAT = ""
    assert rows[0]["provider"] == "cheapllm"
    assert rows[0]["n"] == 4
    assert rows[0]["email"] == "a@x.test"


def test_legacy_provider_four_field_row_still_parses(store_paths):
    store_paths.providers_output.write_text(
        "cheapllm|sk-legacy|a@x.test|pw1\n", encoding="utf-8")
    rows = store.parse_provider_rows(str(store_paths.providers_output))
    assert rows[0]["api_key"] == "sk-legacy"
    assert rows[0]["email"] == "a@x.test"