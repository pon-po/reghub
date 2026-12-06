# language: Python, file: tests/test_turnstile.py
"""The Turnstile gate: the solver client, the service contract, and the way the
IteraCompute plugin talks to both.

Nothing here launches Chrome.  The solver is a separate process reached over
HTTP, so the plugin's whole browser dependency is one `POST /solve`; these tests
stub that boundary and assert the parts that actually break in production --
the `action`/`cData` binding, the empty-token shape, the offline distinction,
and the refusal mapping.
"""

import json
from types import SimpleNamespace

import pytest
import requests

from reghub import turnstile
from reghub.errors import AccountStranded, AttemptFailed, RegistrationBlocked
from reghub.providers.base import RegistrationContext
from reghub.providers.iteracompute import IteraComputeProvider
from reghub.proxy import DirectExit, Proxy


class _Resp:
    def __init__(self, payload, status_code=200, text=""):
        self._payload = payload
        self.status_code = status_code
        self.text = text

    def json(self):
        if self._payload is _NOT_JSON:
            raise ValueError("no json")
        return self._payload


_NOT_JSON = object()


class FakeSession:
    """Minimal `requests.Session`: records calls, replays scripted answers."""

    def __init__(self, post_answers=None, get_answers=None):
        self.calls = []
        self.headers = {}
        self.cookies = {}
        self._post = list(post_answers or [])
        self._get = list(get_answers or [])

    def _answer(self, queue, fallback):
        if queue:
            item = queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return fallback

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self._answer(self._post, _Resp({}, 200))

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self._answer(self._get, _Resp({}, 200))


def _ctx(**kwargs):
    options = {"email": "farm@temp.tf", "password": "pw-1"}
    options.update(kwargs)
    return RegistrationContext(**options)


# ---------------------------------------------------------------- client ----


def test_exit_arg_reads_the_engine_proxy_object():
    assert turnstile.exit_arg(None) is None
    assert turnstile.exit_arg(DirectExit()) is None
    assert turnstile.exit_arg("") is None
    assert turnstile.exit_arg("socks5://1.2.3.4:1080") == "socks5://1.2.3.4:1080"
    plain = Proxy(scheme="socks5", host="1.2.3.4", port=1080)
    assert turnstile.exit_arg(plain) == "socks5://1.2.3.4:1080"
    auth = Proxy(scheme="http", host="1.2.3.4", port=8080, user="u", pw="p")
    assert turnstile.exit_arg(auth) == "http://u:p@1.2.3.4:8080"


def test_solve_sends_action_cdata_and_exit(monkeypatch):
    seen = {}

    def fake_post(url, json=None, timeout=None, headers=None):  # noqa: A002
        seen.update({"url": url, "json": json, "timeout": timeout})
        return _Resp({"token": "0.abc", "elapsed": 2.5})

    monkeypatch.setattr(turnstile.requests, "post", fake_post)
    proxy = Proxy(scheme="socks5", host="1.2.3.4", port=1080)
    token = turnstile.solve("0xSITE", "https://site.test/sign-up",
                            action="register", cdata="nonce-1", proxy=proxy)

    assert token == "0.abc"
    assert seen["url"].endswith("/solve")
    assert seen["json"]["sitekey"] == "0xSITE"
    assert seen["json"]["siteurl"] == "https://site.test/sign-up"
    assert seen["json"]["action"] == "register"
    assert seen["json"]["cdata"] == "nonce-1"
    assert seen["json"]["proxy"] == "socks5://1.2.3.4:1080"
    # The HTTP budget must outlive the solver's own budget, or every slow solve
    # would look like a dead service.
    assert seen["timeout"] > seen["json"]["timeout"]


def test_solve_leaves_out_optional_fields(monkeypatch):
    seen = {}

    def fake_post(url, json=None, timeout=None, headers=None):  # noqa: A002
        seen.update(json)
        return _Resp({"token": "t"})

    monkeypatch.setattr(turnstile.requests, "post", fake_post)
    turnstile.solve("0xSITE", "https://site.test/x")
    assert "action" not in seen and "cdata" not in seen and "proxy" not in seen


def test_solve_without_sitekey_never_calls_out(monkeypatch):
    calls = []
    monkeypatch.setattr(turnstile.requests, "post",
                        lambda *a, **k: calls.append(1))
    with pytest.raises(turnstile.SolveFailed):
        turnstile.solve("", "https://site.test/x")
    assert calls == []


def test_solver_offline_is_its_own_failure(monkeypatch):
    def boom(*args, **kwargs):
        raise requests.exceptions.ConnectionError("refused")

    monkeypatch.setattr(turnstile.requests, "post", boom)
    with pytest.raises(turnstile.SolverUnavailable) as error:
        turnstile.solve("0xSITE", "https://site.test/x")
    assert "service.py" in str(error.value)      # the fix travels with the error


def test_service_error_body_lands_in_solve_failed(monkeypatch):
    monkeypatch.setattr(turnstile.requests, "post",
                        lambda *a, **k: _Resp({"error": "Cloudflare said no"}, 500))
    with pytest.raises(turnstile.SolveFailed, match="Cloudflare said no"):
        turnstile.solve("0xSITE", "https://site.test/x")


def test_health_reports_none_when_nobody_listens(monkeypatch):
    def boom(*args, **kwargs):
        raise requests.exceptions.ConnectionError("refused")

    monkeypatch.setattr(turnstile.requests, "get", boom)
    assert turnstile.health() is None
    assert turnstile.is_available() is False


# ---------------------------------------------------------------- plugin ----


def _challenge(**overrides):
    payload = {"required": True, "site_key": "0x4AAAAAATEST",
               "registration_nonce": "nonce-abc"}
    payload.update(overrides)
    return payload


@pytest.fixture
def provider():
    return IteraComputeProvider()


def _wire(monkeypatch, provider, *, config=None, register=None, solver=None,
          is_available=True, solve_error=None, recover_error=None):
    """Point the plugin at fakes and return the captured call log."""
    log = {"solve": [], "register": [], "verify_link": None, "recover": []}

    monkeypatch.setattr(
        provider, "_console_session",
        lambda proxy: FakeSession(post_answers=[register] if register is not None
                                  else [_Resp({"status": "queued"}, 202)]))
    monkeypatch.setattr(provider, "wait_for_verify_link",
                        lambda ctx, email: log.__setitem__("verify_link", "link")
                        or log["verify_link"])
    monkeypatch.setattr(provider, "open_verify_link", lambda link, proxy: 200)

    def fake_recover(email, password, label, proxy=None):
        log["recover"].append({"email": email, "password": password,
                               "label": label, "proxy": proxy})
        if recover_error:
            raise recover_error
        return "sk-key-1"

    monkeypatch.setattr(provider, "recover", fake_recover)

    def fake_solve(sitekey, siteurl, action=None, cdata=None, proxy=None,
                   timeout=None):
        log["solve"].append({"sitekey": sitekey, "siteurl": siteurl,
                             "action": action, "cdata": cdata, "proxy": proxy})
        if solve_error:
            raise solve_error
        return "0.solved-token"

    monkeypatch.setattr(turnstile, "solve", fake_solve)
    monkeypatch.setattr(turnstile, "is_available", lambda *a, **k: is_available)

    monkeypatch.setattr(provider, "_challenge_config",
                        lambda ctx: _challenge(**(config or {})))
    monkeypatch.setattr(provider, "account_password", "", raising=False)
    return log


def test_register_mints_the_token_the_form_mints(monkeypatch, provider):
    log = _wire(monkeypatch, provider, config={},
                register=_Resp({"status": "verification_email_queued"}, 202))
    ctx = _ctx(n=7)

    account = provider.register(ctx)

    assert log["solve"] == [{"sitekey": "0x4AAAAAATEST",
                             "siteurl": provider.signup_url,
                             "action": "register",
                             "cdata": "nonce-abc",
                             "proxy": ctx.proxy}]
    assert account.api_key == "sk-key-1"
    assert account.email == "farm@temp.tf"
    assert account.proxy == "direct"
    assert provider.account_password == "pw-1"
    assert log["recover"][0]["label"] == provider.key_label(7)


def test_register_body_carries_token_and_terms(monkeypatch, provider):
    _wire(monkeypatch, provider, config={})
    session = FakeSession(post_answers=[
        _Resp({"status": "verification_email_queued"}, 202)])
    monkeypatch.setattr(provider, "_console_session", lambda proxy: session)

    provider.register(_ctx())

    method, url, kwargs = session.calls[0]
    assert method == "POST" and url.endswith("/v1/auth/register")
    body = kwargs["json"]
    assert body["turnstile_token"] == "0.solved-token"
    assert body["accepted_terms"] is True
    assert body["email"] == "farm@temp.tf"
    assert body["password"] == "pw-1"
    # Register is a write on other endpoints too: the idempotency header is
    # required for key creation, and must not sneak onto this call.
    assert "Idempotency-Key" not in kwargs.get("headers", {})


def test_register_gives_up_early_when_the_solver_is_down(monkeypatch, provider):
    log = _wire(monkeypatch, provider, config={}, is_available=False,
                register=_Resp({"status": "queued"}, 202))

    with pytest.raises(RegistrationBlocked) as error:
        provider.register(_ctx())

    assert "service.py" in error.value.remedy
    assert log["solve"] == []                      # nothing was attempted
    assert "0x4AAAAAATEST" in str(error.value)   # the gate is named


def test_register_refuses_before_spending_a_mailbox(monkeypatch, provider):
    _wire(monkeypatch, provider, config={})
    with pytest.raises(RegistrationBlocked, match="disposable"):
        provider.register(_ctx(email="farm@dropmail.me"))


def test_register_without_nonce_is_a_blocked_gate(monkeypatch, provider):
    _wire(monkeypatch, provider, config={"registration_nonce": ""})
    with pytest.raises(RegistrationBlocked) as error:
        provider.register(_ctx())
    assert "registration_nonce" in error.value.gate


def test_register_without_sitekey_is_a_blocked_gate(monkeypatch, provider):
    _wire(monkeypatch, provider, config={"site_key": ""})
    with pytest.raises(RegistrationBlocked) as error:
        provider.register(_ctx())
    assert "site_key" in error.value.gate


def test_challenge_not_required_posts_an_empty_token(monkeypatch, provider):
    log = _wire(monkeypatch, provider, config={"required": False})
    session = FakeSession(post_answers=[_Resp({"status": "queued"}, 202)])
    monkeypatch.setattr(provider, "_console_session", lambda proxy: session)

    provider.register(_ctx())

    assert log["solve"] == []                      # no token was needed
    assert session.calls[0][2]["json"]["turnstile_token"] == ""


def test_refused_token_is_an_attempt_not_a_gate(monkeypatch, provider):
    _wire(monkeypatch, provider, config={},
          register=_Resp({"code": "human_verification_failed"}, 403))
    with pytest.raises(AttemptFailed) as error:
        provider.register(_ctx())
    assert not isinstance(error.value, RegistrationBlocked)
    assert "human_verification" in str(error.value)


def test_refused_mailbox_is_a_gate(monkeypatch, provider):
    _wire(monkeypatch, provider, config={},
          register=_Resp({"code": "email_address_not_supported"}, 400))
    with pytest.raises(RegistrationBlocked, match="permanent inboxes"):
        provider.register(_ctx())


def test_rate_limit_is_retryable(monkeypatch, provider):
    _wire(monkeypatch, provider, config={}, register=_Resp({}, 429))
    with pytest.raises(AttemptFailed) as error:
        provider.register(_ctx())
    assert not isinstance(error.value, RegistrationBlocked)
    assert "rate limited" in str(error.value)


def test_created_account_that_loses_its_key_is_stranded(monkeypatch, provider):
    _wire(monkeypatch, provider, config={},
          register=_Resp({"status": "queued"}, 202),
          recover_error=AttemptFailed("login refused: email not verified"))
    with pytest.raises(AccountStranded) as error:
        provider.register(_ctx())
    assert error.value.email == "farm@temp.tf"


def test_solver_failure_on_one_exit_is_retryable(monkeypatch, provider):
    _wire(monkeypatch, provider, config={},
          solve_error=turnstile.SolveFailed("timeout after 45s"))
    with pytest.raises(AttemptFailed) as error:
        provider.register(_ctx())
    assert not isinstance(error.value, RegistrationBlocked)
    assert "turnstile" in str(error.value)


def test_verify_link_is_opened_when_the_mail_arrives(monkeypatch, provider):
    opened = {}
    _wire(monkeypatch, provider, config={},
          register=_Resp({"status": "queued"}, 202))
    monkeypatch.setattr(provider, "open_verify_link",
                        lambda link, proxy: opened.setdefault("link", link) or 204)

    provider.register(_ctx())

    assert opened["link"] == "link"


def test_missing_verify_mail_still_tries_the_login(monkeypatch, provider):
    log = _wire(monkeypatch, provider, config={},
                register=_Resp({"status": "queued"}, 202))
    monkeypatch.setattr(provider, "wait_for_verify_link",
                        lambda ctx, email: None)

    provider.register(_ctx())

    # The account is only judged by what the console does for it, not by
    # whether a link was seen.
    assert log["recover"]


def test_registration_gate_is_not_advertised_any_more(provider):
    assert provider.registration_gate == ""
    assert "service.py" in provider.registration_remedy
    assert provider.signup_url.endswith("/sign-up")
    assert provider.mail_backends == ("temp.tf:outlook",)
