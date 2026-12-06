# language: Python, file: tests/test_provider_contract.py
"""The plugin boundary: discovery, slug lookup, and what the provider owns."""

import pytest

from reghub import config, provider_const
from reghub.providers import registry
from reghub.providers.base import BaseProvider
from reghub.providers.tokenharbor import TokenHarborProvider


PLUGIN_SLUGS = {
    "tokenharbor",
    "cheapllm",
    "iteracompute",
    "unorouter",
    "orcarouter",
    "routeway",
    "zro",
    # Wrappers around vendored reform-autoreg scripts (autoregs/SOURCE.md).
    "reform_jev",
    "reform_ur",
    "reform_klio",
}


def test_registry_discovers_every_plugin():
    classes = registry.all_providers()
    slugs = {cls.slug for cls in classes}

    assert slugs == PLUGIN_SLUGS
    assert all(issubclass(cls, BaseProvider) for cls in classes)


def test_get_provider_returns_the_class():
    assert registry.get_provider("tokenharbor") is TokenHarborProvider


def test_unknown_slug_raises_key_error():
    with pytest.raises(KeyError) as excinfo:
        registry.get_provider("nope")
    # The message lists what is actually available, so a typo is self-healing.
    assert "tokenharbor" in str(excinfo.value)


def test_provider_declares_its_requirements():
    assert TokenHarborProvider.needs_proxy is True
    assert TokenHarborProvider.needs_email is True
    assert TokenHarborProvider.display_name


def test_account_row_is_the_id_and_key_only():
    provider = TokenHarborProvider.__new__(TokenHarborProvider)

    line = provider.account_row(7, "thk_live_abc")

    assert line == "7|thk_live_abc"
    assert len(line.split("|")) == 2


def test_credential_row_keeps_the_login_out_of_the_rows_file():
    provider = TokenHarborProvider.__new__(TokenHarborProvider)

    line = provider.credential_row(7, "a@x.test", "pw1")

    assert line == "tokenharbor|7|a@x.test|pw1"
    assert "@" not in provider.account_row(7, "thk_live_abc")


def test_key_label_is_account_numbered():
    provider = TokenHarborProvider.__new__(TokenHarborProvider)
    assert provider.key_label(1) == "key_api_1"
    assert provider.key_label(42) == "key_api_42"


def test_provider_owns_the_verification_link_shape():
    link = "https://tokenharbor.ai/verify-email?token=abc123.DEF-456"
    assert provider_const.VERIFY_LINK_RE.search(link).group(0) == link


def test_verification_regex_rejects_a_lookalike_host():
    assert provider_const.VERIFY_LINK_RE.search(
        "https://tokenharbor.ai.evil.test/verify-email?token=abc") is None
    assert provider_const.VERIFY_LINK_RE.search(
        "https://evil.test/verify-email?token=abc") is None
    # An empty token is not a link.
    assert provider_const.VERIFY_LINK_RE.search(
        "https://tokenharbor.ai/verify-email?token=") is None


def test_provider_owns_the_site_contract():
    defaults = TokenHarborProvider.config_schema["properties"]
    assert defaults["base_url"]["default"] == provider_const.SITE_BASE
    assert defaults["account_password"]["default"] == \
        provider_const.ACCOUNT_PASSWORD
    # No tracked default: the password comes from TOKENHARBOR_PASSWORD (.env)
    # or the provider config; an empty value means "not configured yet".
    assert provider_const.ACCOUNT_PASSWORD == \
        provider_const.os.environ.get("TOKENHARBOR_PASSWORD", "")


def test_config_reexports_are_the_same_objects():
    """`legacy_selenium.py` imports these names; they must not fork."""
    assert config.SIGNUP_URL is provider_const.SIGNUP_URL
    assert config.VERIFY_LINK_RE is provider_const.VERIFY_LINK_RE
    assert config.ACCOUNT_PASSWORD == provider_const.ACCOUNT_PASSWORD
    assert config.KEYS_URL == provider_const.KEYS_URL


def test_config_still_owns_paths_and_timeouts():
    """Provider consts moved out; runtime policy stayed behind."""
    assert "OUTPUT_FILE" in dir(config)
    assert "OUTPUT_COUNTER_FILE" in dir(config)
    assert isinstance(config.HTTP_TIMEOUT, int)
    assert config.DEFAULT_WORKERS > 0


def test_provider_instance_does_not_share_cookies():
    a = TokenHarborProvider()
    b = TokenHarborProvider()
    assert a.session is not b.session
    assert a.fp != b.fp


# ----- the added provider plugins -------------------------------------------

NEW_SLUGS = PLUGIN_SLUGS - {"tokenharbor"}


def test_new_plugins_write_to_their_own_file():
    """Token Harbor keeps output.txt; nothing else may land there."""
    assert TokenHarborProvider.uses_provider_output is False
    assert TokenHarborProvider.output_paths() == (None, None)
    for slug in NEW_SLUGS:
        cls = registry.get_provider(slug)
        assert cls.uses_provider_output is True
        assert cls.output_paths() == (config.PROVIDERS_OUTPUT_FILE,
                                      config.PROVIDERS_COUNTER_FILE)


def test_new_plugins_emit_slug_id_and_key():
    for slug in NEW_SLUGS:
        cls = registry.get_provider(slug)
        provider = cls.__new__(cls)

        assert provider.account_row(3, "sk-test-1") == f"{slug}|3|sk-test-1"
        assert (provider.credential_row(3, "a@x.test", "pw1")
                == f"{slug}|3|a@x.test|pw1")


def test_provider_row_rejects_a_pipe_in_a_field():
    from reghub.providers.common import provider_row

    with pytest.raises(ValueError):
        provider_row("cheapllm", "sk|bad", "a@x.test", "pw")


def test_every_plugin_names_its_host_and_model():
    """The run summary is useless without a base URL and a model id."""
    for slug in PLUGIN_SLUGS:
        cls = registry.get_provider(slug)
        assert cls.base_url, f"{slug} has no base_url"
        assert cls.model, f"{slug} has no model"


def test_gated_plugins_say_why_they_cannot_register():
    """No plugin pretends to register past a captcha or challenge."""
    from reghub.errors import RegistrationBlocked, AttemptFailed
    from reghub.providers.base import RegistrationContext

    gated = NEW_SLUGS - {"cheapllm"}
    for slug in gated:
        provider = registry.get_provider(slug)()
        with pytest.raises(RegistrationBlocked) as excinfo:
            provider.register(RegistrationContext(
                email="a@x.test", password="pw1"))

        message = str(excinfo.value)
        assert slug in message
        assert excinfo.value.gate, f"{slug} must name the gate"
        # A blocked registration is still an attempt failure, so the engine
        # retires the slot instead of hanging on it.
        assert isinstance(excinfo.value, AttemptFailed)


def test_every_plugin_declares_a_model_and_a_base_url():
    for slug in NEW_SLUGS:
        cls = registry.get_provider(slug)
        assert cls.base_url.startswith("https://")
        assert cls.model
        assert cls.config_schema["properties"]["model"]["default"] == cls.model


def test_disposable_mail_fast_fail_covers_the_project_backends():
    from reghub.providers.common import looks_disposable

    assert looks_disposable("x@dropmail.me")
    assert looks_disposable("x@emlpro.com")
    assert not looks_disposable("x@gmail.com")