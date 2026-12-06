# language: Python, file: tests/test_output_contract.py
"""`id|key` in the rows file, `scope|id|email|password` in the sidecar.

The account record must not carry a login, and the panel must still see one.
"""

from reghub import config, store
from reghub.engine import CommitBuffer
from reghub.providers.tokenharbor import TokenHarborProvider


def test_commit_writes_the_row_and_the_credential_together(store_paths):
    buffer = CommitBuffer(1, str(store_paths.output), str(store_paths.counter),
                          str(store_paths.credentials))
    buffer.add(1, "1|thk_live_1", "tokenharbor|1|a@x.test|pw1")

    assert store_paths.output.read_text(encoding="utf-8") == "1|thk_live_1\n"
    assert (store_paths.credentials.read_text(encoding="utf-8")
            == "tokenharbor|1|a@x.test|pw1\n")


def test_rows_file_never_contains_an_email(store_paths):
    provider = TokenHarborProvider.__new__(TokenHarborProvider)
    buffer = CommitBuffer(1, str(store_paths.output), str(store_paths.counter),
                          str(store_paths.credentials))
    buffer.add(1, provider.account_row(1, "thk_live_1"),
               provider.credential_row(1, "a@x.test", "pw1"))

    assert "@" not in store_paths.output.read_text(encoding="utf-8")


def test_reader_joins_the_sidecar(store_paths):
    store.append_output("3|thk_live_3")
    store.append_credential("tokenharbor|3|a@x.test|pw3")

    rows = store.parse_output_rows()

    assert rows == [{
        "index": 0, "n": 3, "api_key": "thk_live_3",
        "email": "a@x.test", "password": "pw3", "line": "3|thk_live_3",
    }]


def test_a_missing_sidecar_leaves_the_email_blank(store_paths):
    store.append_output("5|thk_live_5")

    (row,) = store.parse_output_rows()

    assert row["api_key"] == "thk_live_5"
    assert row["email"] == "" and row["password"] == ""


def test_legacy_three_field_row_still_parses(store_paths):
    """An operator who never migrated must not lose the panel."""
    store.append_output("thk_live_old|old@x.test|oldpw")

    (row,) = store.parse_output_rows()

    assert (row["api_key"], row["email"], row["password"]) == (
        "thk_live_old", "old@x.test", "oldpw")


def test_provider_rows_join_their_own_scope(store_paths):
    store.append_output("cheapllm|1|sk-cheap-1",
                        str(store_paths.providers_output))
    store.append_credential("cheapllm|1|a@x.test|pw1")

    (row,) = store.parse_provider_rows()

    assert row["provider"] == "cheapllm"
    assert row["n"] == 1
    assert row["api_key"] == "sk-cheap-1"
    assert row["email"] == "a@x.test"


def test_two_scopes_with_the_same_number_do_not_collide(store_paths):
    store.append_credential("tokenharbor|1|th@x.test|thpw")
    store.append_credential("cheapllm|1|cheap@x.test|cheappw")

    creds = store.parse_credential_rows()

    assert creds[("tokenharbor", 1)]["email"] == "th@x.test"
    assert creds[("cheapllm", 1)]["email"] == "cheap@x.test"
    assert config.CREDENTIALS_FILE == str(store_paths.credentials)


def test_default_scope_of_a_plugin_is_its_slug():
    from reghub.providers.registry import get_provider

    provider = get_provider("cheapllm").__new__(get_provider("cheapllm"))

    assert provider.credential_row(4, "a@x.test", "pw").split("|")[0] == "cheapllm"