# language: Python, file: tests/test_validate_key.py
"""Three-state key validation: valid / invalid / transport_error.

The distinction matters operationally: `invalid` is a real verdict about the
key and is cached; `transport_error` says nothing about the key and must never
be stored as a verdict.
"""

import pytest
import requests

from reghub.providers import tokenharbor as th
from reghub.proxy import Proxy


class _Resp:
    def __init__(self, status_code):
        self.status_code = status_code
        self.text = ""


@pytest.fixture
def fake_get(monkeypatch):
    """Record calls and replay a scripted list of results."""
    calls = []

    def _install(results):
        def _get(url, **kwargs):
            calls.append({"url": url, **kwargs})
            result = results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        monkeypatch.setattr(requests, "get", _get)
        return calls

    return _install


def test_200_is_valid(fake_get):
    calls = fake_get([_Resp(200)])
    assert th.validate_key("thk_live_abc") == "valid"
    assert len(calls) == 1
    assert calls[0]["headers"]["Authorization"] == "Bearer thk_live_abc"
    assert calls[0]["url"] == th.MODELS_URL


def test_401_is_invalid(fake_get):
    fake_get([_Resp(401)])
    assert th.validate_key("thk_live_abc") == "invalid"


def test_403_is_invalid(fake_get):
    fake_get([_Resp(403)])
    assert th.validate_key("thk_live_abc") == "invalid"


def test_network_failure_is_transport_error(fake_get):
    fake_get([requests.ConnectionError("tunnel down")])
    assert th.validate_key("thk_live_abc") == "transport_error"


def test_5xx_is_transport_error(fake_get):
    fake_get([_Resp(503)])
    assert th.validate_key("thk_live_abc") == "transport_error"


def test_proxy_route_gives_a_second_chance(fake_get):
    """Direct route dies, proxy route answers 200 -> valid."""
    proxy = Proxy(scheme="socks5", host="10.0.0.1", port=1080)
    calls = fake_get([requests.Timeout("direct"), _Resp(200)])

    assert th.validate_key("thk_live_abc", proxy) == "valid"
    assert len(calls) == 2
    assert calls[0]["proxies"] is None
    assert calls[1]["proxies"] == proxy.req_proxies()


def test_proxy_route_can_downgrade_transport_to_invalid(fake_get):
    """Neither route could reach the API, but both refused the key."""
    proxy = Proxy(scheme="socks5", host="10.0.0.1", port=1080)
    fake_get([requests.Timeout("direct"), _Resp(401)])

    assert th.validate_key("thk_live_abc", proxy) == "invalid"


def test_unreachable_both_routes_is_transport_error(fake_get):
    proxy = Proxy(scheme="socks5", host="10.0.0.1", port=1080)
    fake_get([requests.Timeout("direct"), requests.Timeout("proxy")])

    assert th.validate_key("thk_live_abc", proxy) == "transport_error"


def test_instance_method_uses_its_own_proxy(fake_get):
    proxy = Proxy(scheme="socks5", host="10.0.0.2", port=1080)
    provider = th.TokenHarborProvider(proxy)
    calls = fake_get([requests.Timeout("direct"), _Resp(200)])

    assert provider.validate_key("thk_live_abc") == "valid"
    assert calls[0]["proxies"] is None
    assert calls[1]["proxies"] == proxy.req_proxies()