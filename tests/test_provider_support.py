# language: Python, file: tests/test_provider_support.py
"""What the five gated providers actually offer: a real key check, and where
the site allows it, a real recovery path.

Nothing here touches the network.  Every response is a stand-in shaped after the
live probe recorded in the plugin docstring, so a change in the code fails here
before it fails against a real console.
"""

import json

import pytest

from reghub.providers import common
from reghub.providers import iteracompute as itera_module


# ============================== fakes ==============================

class _Response:
    def __init__(self, status, payload, content_type="application/json"):
        self.status_code = status
        self._payload = payload
        self.text = payload if isinstance(payload, str) else json.dumps(payload)
        self.headers = {"content-type": content_type}

    def json(self):
        return json.loads(self.text)


class _Console:
    """Minimal stand-in for the console session: a scripted call list."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.cookies = {}

    def _take(self, method, url):
        self.calls.append((method, url.split("/v1/")[-1]))
        if not self.script:
            raise AssertionError(f"unexpected {method} {url}")
        expected_method, expected_tail, response = self.script.pop(0)
        assert method == expected_method, f"{method} != {expected_method}"
        assert url.endswith(expected_tail), f"{url} !~ {expected_tail}"
        return response

    def post(self, url, **kwargs):
        return self._take("POST", url)

    def get(self, url, **kwargs):
        return self._take("GET", url)


def _provider(monkeypatch, script):
    provider = itera_module.IteraComputeProvider()
    console = _Console(script)
    monkeypatch.setattr(provider, "_console_session", lambda proxy: console)
    return provider, console


# ============================== readiness ==============================

def test_readiness_names_the_static_signup_gate():
    from backend.app.services import providers as providers_service

    verdict = providers_service.readiness("unorouter")

    gate_reasons = [r for r in verdict["reasons"]
                    if r.startswith("signup is blocked: ")]
    assert gate_reasons, verdict["reasons"]
    assert "Turnstile" in gate_reasons[0]
    # A blocked signup is not "prepared", and the reason says why.
    assert verdict["prepared"] is False


def test_a_registrable_provider_has_no_gate_reason():
    from backend.app.services import providers as providers_service

    verdict = providers_service.readiness("cheapllm")

    assert not any(r.startswith("signup is blocked: ") for r in verdict["reasons"])
    assert verdict["enabled"] is True


@pytest.mark.parametrize("slug,needle", [
    ("unorouter", "0x4AAAAAACuPK5b5SmOxRGAW"),
    ("orcarouter", "0x4AAAAAAC-1NguHh8Yx0bZZ"),
    ("routeway", "Cloudflare"),
    ("zro", "Clerk"),
])
def test_each_gate_names_the_mechanism(slug, needle):
    from reghub.providers import registry

    cls = registry.get_provider(slug)

    assert needle in cls.registration_gate
    assert cls.registration_remedy, f"{slug} offers no way forward"


def test_iteracompute_is_registrable_because_the_solver_mints_the_token():
    """Its Turnstile is solved locally, so it is not a static gate any more --
    but the remedy still names the one dependency, and readiness must not call
    a registrable provider blocked."""
    from reghub.providers import registry

    cls = registry.get_provider("iteracompute")

    assert cls.registration_gate == ""
    assert "tools/turnstile/service.py" in cls.registration_remedy


# ============================== key extraction ==============================

def test_extract_secret_finds_a_nested_key():
    body = {"data": [{"id": 1, "token": {"value": "sk-abcdefgh12345678"}}]}

    assert common.extract_secret(body) == "sk-abcdefgh12345678"


def test_extract_secret_ignores_a_non_secret_string():
    assert common.extract_secret({"name": "key_api_1", "id": 7}) == ""
    assert common.extract_secret({"key": "sk-short"}) == ""


# ============================== the reasoning floor ==============================

def test_chat_completion_retries_at_the_reasoning_floor(monkeypatch):
    """A reasoning model's 400 must not be reported as a dead key."""
    seen = []

    def fake_post(url, **kwargs):
        seen.append(kwargs["json"]["max_tokens"])
        if len(seen) == 1:
            return _Response(400, {
                "error": {"message": "reasoning requires max_tokens of at "
                                     "least 128",
                          "code": "reasoning_requires_larger_max_tokens"}})
        return _Response(200, {"choices": []})

    monkeypatch.setattr(common.requests, "post", fake_post)

    verdict = common.chat_completion("https://api.test/v1", "m", "sk-key")

    assert seen == [1, 128]
    assert verdict["kind"] == "valid"


def test_chat_completion_keeps_an_auth_failure_invalid(monkeypatch):
    seen = []

    def fake_post(url, **kwargs):
        seen.append(kwargs["json"]["max_tokens"])
        return _Response(401, {"error": {"message": "invalid_api_key"}})

    monkeypatch.setattr(common.requests, "post", fake_post)

    verdict = common.chat_completion("https://api.test/v1", "m", "sk-key")

    assert seen == [1], "an auth failure must not be retried"
    assert verdict["kind"] == "invalid"


# ============================== authenticated catalog ==============================

def test_models_require_key_turns_the_catalog_into_a_verdict(monkeypatch):
    """Zro's /models refuses anonymous callers, so 200 there is the verdict."""
    from reghub.providers.zro import ZroProvider

    provider = ZroProvider()
    monkeypatch.setattr(common.requests, "get",
                        lambda *a, **k: _Response(200, {"data": []}))
    assert provider.validate_key("sk-live") == "valid"

    monkeypatch.setattr(common.requests, "get", lambda *a, **k: _Response(
        401, {"error": {"code": "401"}}))
    assert provider.validate_key("sk-dead") == "invalid"

    monkeypatch.setattr(common.requests, "get", lambda *a, **k: _Response(
        500, "boom", content_type="text/plain"))
    assert provider.validate_key("sk-live") == "transport_error"


def test_a_dead_key_on_an_authenticated_catalog_reads_invalid(monkeypatch):
    """`unsupported` would make `probe` report a dead key as merely unreachable."""
    from reghub.providers.zro import ZroProvider

    monkeypatch.setattr(common.requests, "get", lambda *a, **k: _Response(
        401, {"error": {"message": "No api key passed in."}}))

    result = ZroProvider().smoke_test("sk-dead")

    assert result["kind"] == "invalid"
    assert "api key" in result["detail"]


def test_a_live_key_on_an_authenticated_catalog_calls_its_own_model(monkeypatch):
    from reghub.providers.zro import ZroProvider

    sent = {}

    def fake_get(url, **kwargs):
        assert url.endswith("/models")
        return _Response(200, {"data": [{"id": "glm-5.3"},
                                       {"id": "deepseek-v4.1-flash"}]})

    def fake_post(url, **kwargs):
        sent["model"] = kwargs["json"]["model"]
        return _Response(200, {"choices": []})

    monkeypatch.setattr(common.requests, "get", fake_get)
    monkeypatch.setattr(common.requests, "post", fake_post)

    result = ZroProvider().smoke_test("sk-live")

    assert result["kind"] == "valid"
    # The configured model is preferred when the key's catalog lists it.
    assert sent["model"] == "deepseek-v4.1-flash"


def test_public_catalog_plugins_still_probe_the_chat_endpoint(monkeypatch):
    from reghub.providers.unorouter import UnoRouterProvider

    sent = {}

    def fake_post(url, **kwargs):
        sent["url"] = url
        return _Response(401, {"error": {"message": "Invalid token"}})

    monkeypatch.setattr(common.requests, "post", fake_post)

    assert UnoRouterProvider().validate_key("sk-dead") == "invalid"
    assert sent["url"].endswith("/chat/completions")


# ============================== recovery ==============================

def test_recover_returns_an_existing_console_key(monkeypatch):
    provider, console = _provider(monkeypatch, [
        ("POST", "/auth/login", _Response(200, {"ok": True})),
        ("GET", "/api-keys", _Response(200, {
            "data": [{"name": "old", "key": "sk-existing0000000000"}]})),
    ])
    monkeypatch.setattr(itera_module, "chat_completion",
                        lambda *a, **k: {"kind": "valid", "status": 200,
                                         "detail": "ok", "ok": True})

    key = provider.recover("a@x.test", "pw1", "key_api_1")

    assert key == "sk-existing0000000000"
    assert ("POST", "api-keys") not in console.calls


def test_recover_mints_a_key_when_the_console_has_none(monkeypatch):
    provider, console = _provider(monkeypatch, [
        ("POST", "/auth/login", _Response(200, {"ok": True})),
        ("GET", "/api-keys", _Response(200, {"data": []})),
        ("POST", "/api-keys", _Response(201,
                                        {"key": "sk-fresh000000000000"})),
    ])
    monkeypatch.setattr(itera_module, "chat_completion",
                        lambda *a, **k: {"kind": "valid", "status": 200,
                                         "detail": "ok", "ok": True})

    assert provider.recover("a@x.test", "pw1", "key_api_1") \
        == "sk-fresh000000000000"
    assert ("POST", "api-keys") in console.calls


def test_recover_refuses_a_key_the_chat_endpoint_rejects(monkeypatch):
    from reghub.errors import AttemptFailed

    provider, _ = _provider(monkeypatch, [
        ("POST", "/auth/login", _Response(200, {"ok": True})),
        ("GET", "/api-keys", _Response(200, {"key": "sk-stale0000000000000"})),
    ])
    monkeypatch.setattr(itera_module, "chat_completion",
                        lambda *a, **k: {"kind": "invalid", "status": 401,
                                         "detail": "invalid_api_key",
                                         "ok": False})

    with pytest.raises(AttemptFailed) as excinfo:
        provider.recover("a@x.test", "pw1", "key_api_1")
    assert "refuses" in str(excinfo.value)


def test_recover_reports_a_refused_login(monkeypatch):
    from reghub.errors import AttemptFailed

    provider, _ = _provider(monkeypatch, [
        ("POST", "/auth/login", _Response(401, {
            "error": {"message": "Email or password is incorrect.",
                      "code": "invalid_credentials"}})),
    ])

    with pytest.raises(AttemptFailed) as excinfo:
        provider.recover("a@x.test", "wrong", "key_api_1")
    assert "login refused" in str(excinfo.value)


def test_recover_does_not_invent_a_key_from_an_unknown_shape(monkeypatch):
    from reghub.errors import AttemptFailed

    provider, _ = _provider(monkeypatch, [
        ("POST", "/auth/login", _Response(200, {"ok": True})),
        ("GET", "/api-keys", _Response(200, {"data": []})),
        ("POST", "/api-keys", _Response(201, {"id": 12, "name": "key_api_1"})),
    ])

    with pytest.raises(AttemptFailed) as excinfo:
        provider.recover("a@x.test", "pw1", "key_api_1")
    assert "no key" in str(excinfo.value)