# language: Python, file: tests/test_provider_store.py
"""`output_providers.txt`: four fields, its own counter, no overlap with output.txt."""

import pytest

from reghub import config, store
from reghub.engine import CommitBuffer
from reghub.proxy import DirectPool


def test_parse_provider_rows_keeps_four_fields(store_paths):
    store_paths.providers_output.write_text(
        "cheapllm|sk-1|a@x.test|pw1\n"
        "\n"
        "iteracompute|sk-2|b@x.test|pw2\n"
        "broken|sk-3|only-three-fields\n",
        encoding="utf-8",
    )

    rows = store.parse_provider_rows()

    assert [row["provider"] for row in rows] == ["cheapllm", "iteracompute"]
    assert rows[0] == {
        "index": 0, "n": 1, "provider": "cheapllm", "api_key": "sk-1",
        "email": "a@x.test", "password": "pw1",
        "line": "cheapllm|sk-1|a@x.test|pw1",
    }


def test_provider_rows_do_not_read_output_txt(store_paths):
    store.append_output("thk_live_1|th@x.test|pw")

    assert store.parse_provider_rows() == []


def test_commit_buffer_writes_to_the_provider_file(store_paths):
    buffer = CommitBuffer(1, str(store_paths.providers_output),
                          str(store_paths.providers_counter))
    buffer.add(1, "cheapllm|sk-1|a@x.test|pw1")

    raw = store_paths.providers_output.read_bytes()
    assert raw == b"cheapllm|sk-1|a@x.test|pw1\n"
    assert not store_paths.output.exists()
    assert store_paths.providers_counter.read_text(encoding="utf-8").strip() == "1"


def test_provider_numbering_is_independent(store_paths):
    store.append_output("k1|a@x.test|pw")
    store.append_output("k2|b@x.test|pw")

    assert store.next_output_index(
        str(store_paths.providers_output),
        str(store_paths.providers_counter)) == 1


def test_direct_pool_speaks_the_proxy_surface():
    pool = DirectPool()
    exit_ = pool.take()

    assert exit_.display() == "direct"
    assert exit_.host_port == "direct"
    assert exit_.req_proxies() is None
    assert pool.remaining() > 0
    pool.give_back(exit_)
    pool.discard(exit_)


def test_cheapllm_refuses_a_disposable_inbox_before_any_request(store_paths):
    """The fast-fail must not spend a mail mutation or a POST."""
    from reghub.errors import RegistrationBlocked
    from reghub.providers.cheapllm import CheapLLMProvider
    from reghub.providers.base import RegistrationContext

    provider = CheapLLMProvider()
    with pytest.raises(RegistrationBlocked) as excinfo:
        provider.register(RegistrationContext(
            email="someone@dropmail.me", password="pw1"))

    assert "disposable" in str(excinfo.value).lower()
    assert config.PROVIDERS_OUTPUT_FILE not in str(excinfo.value)


def _gated_run(monkeypatch, store_paths, gate="Turnstile"):
    """A gated provider stops the run once instead of spinning the upool."""
    import reghub.engine as engine
    from reghub.errors import RegistrationBlocked
    from reghub.providers.base import BaseProvider

    class _Gated(BaseProvider):
        slug = "gated"
        display_name = "Gated"
        needs_proxy = False
        needs_email = False
        uses_provider_output = True

        def register(self, ctx):
            raise RegistrationBlocked(self.slug, gate, "do it in a browser")

        def validate_key(self, key, proxy=None):
            return "invalid"

        def account_row(self, n, key):
            return f"{self.slug}|{n}|{key}"

        def credential_row(self, n, email, password):
            return f"{self.slug}|{n}|{email}|{password}"

    monkeypatch.setattr(engine, "get_provider", lambda slug: _Gated)
    return engine.run_parallel(2, DirectPool(), None, 0, 1,
                               provider_slug="gated")


def test_a_gated_provider_stops_the_run_and_writes_nothing(monkeypatch,
                                                           store_paths):
    code = _gated_run(monkeypatch, store_paths)

    assert code == 6
    assert not store_paths.providers_output.exists()
    assert not store_paths.output.exists()


def test_registration_blocked_is_still_an_attempt_failure():
    from reghub.errors import AttemptFailed, RegistrationBlocked

    error = RegistrationBlocked("x", "captcha", "manual")

    assert isinstance(error, AttemptFailed)
    assert error.gate == "captcha"
    assert "x: captcha -- manual" == str(error)