# language: Python, file: tests/test_mail_proxy.py
"""Mail plumbing: every backend call must carry the attempt's proxy, and the
session must be per-thread because one `TempMailClient` is shared by workers."""

import threading

import pytest

from reghub.mail import MailGWBackend, MailTMBackend, TempMailError
from reghub.proxy import Proxy


class _Resp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = ""

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, get_payload=None, post_payload=None, status=200):
        self.calls = []
        self._get_payload = get_payload if get_payload is not None else []
        self._post_payload = post_payload if post_payload is not None else {}
        self._status = status

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return _Resp(self._get_payload, self._status)

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return _Resp(self._post_payload, self._status)


@pytest.fixture
def proxy():
    return Proxy(scheme="socks5", host="10.1.2.3", port=1080)


def _backend_with(session):
    backend = MailTMBackend()
    backend._session = lambda: session          # bypass the thread-local
    backend._domain = "x.test"                  # skip the domains round-trip
    return backend


def test_create_address_sends_the_proxy_on_every_call(proxy):
    session = FakeSession(
        post_payload={"token": "tok"},
        status=200,
    )
    backend = _backend_with(session)

    backend.create_address(proxy)

    assert [call[0] for call in session.calls] == ["POST", "POST"]
    for _, _, kwargs in session.calls:
        assert kwargs["proxies"] == proxy.req_proxies()


def test_create_address_without_proxy_sends_none(proxy):
    session = FakeSession(post_payload={"token": "tok"})
    backend = _backend_with(session)

    backend.create_address()

    for _, _, kwargs in session.calls:
        assert kwargs["proxies"] is None


def test_get_messages_sends_the_proxy(proxy):
    session = FakeSession(get_payload=[])
    backend = _backend_with(session)
    backend._tokens["a@x.test"] = "tok"

    backend.get_messages("a@x.test", proxy)

    method, url, kwargs = session.calls[0]
    assert (method, url) == ("GET", f"{MailTMBackend.BASE}/messages?page=1")
    assert kwargs["proxies"] == proxy.req_proxies()
    assert kwargs["headers"]["Authorization"] == "Bearer tok"


def test_get_messages_without_token_is_a_global_error():
    backend = _backend_with(FakeSession())
    with pytest.raises(TempMailError):
        backend.get_messages("missing@x.test")


def test_sessions_are_thread_local():
    backend = MailTMBackend()

    main_session = backend._session()
    assert backend._session() is main_session

    seen = {}

    def worker():
        seen["session"] = backend._session()

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()

    assert seen["session"] is not main_session


def test_backend_route_helper_is_shared():
    proxy = Proxy(scheme="socks5", host="h", port=1)
    assert MailGWBackend._route(proxy) == proxy.req_proxies()
    assert MailGWBackend._route(None) is None


def test_proxy_display_never_leaks_credentials():
    proxy = Proxy(scheme="socks5", host="h.test", port=1,
                  user="alice", pw="s3cret")
    assert "alice" not in proxy.display()
    assert "s3cret" not in proxy.display()
    # The requests URL does carry them, because that is how auth works.
    assert "alice" in proxy.requests_url()