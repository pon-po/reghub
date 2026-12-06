# language: Python, file: tests/test_proxy_budget.py
"""A fast pass must be fast, and it must not invent deaths.

`check_many(budget_sec=...)` returns by the deadline whatever is still running,
marks those rows `timeout`, and leaves the stored health alone -- an exit that
was alive a minute ago is not dead because the operator asked for a quick look.
"""

import threading
import time

from backend.app.services import proxies as proxies_service


def test_the_budget_is_a_ceiling_not_a_target(monkeypatch):
    def slow(hp, timeout_sec=10, slug="tokenharbor", hooks=None):
        time.sleep(5)
        return {"host_port": hp, "ok": True, "status": "alive", "latency": 5.0}

    monkeypatch.setattr(proxies_service, "check_one", slow)

    started = time.monotonic()
    out = proxies_service.check_many(
        ["1.1.1.1:1080", "2.2.2.2:1080"], timeout_sec=10, budget_sec=1)
    elapsed = time.monotonic() - started

    assert elapsed < 3, elapsed
    assert [item["status"] for item in out] == ["timeout", "timeout"]
    # The rows are reported in the order the operator asked for them.
    assert [item["host_port"] for item in out] == ["1.1.1.1:1080", "2.2.2.2:1080"]


def test_a_finished_check_is_reported_without_waiting_for_the_slow_one(monkeypatch):
    release = threading.Event()

    def fake_check_one(hp, timeout_sec=10, slug="tokenharbor", hooks=None):
        if hp == "fast:1":
            return {"host_port": hp, "ok": True, "status": "alive", "latency": 0.1}
        release.wait(5)
        return {"host_port": hp, "ok": True, "status": "alive", "latency": 9.0}

    monkeypatch.setattr(proxies_service, "check_one", fake_check_one)

    started = time.monotonic()
    out = proxies_service.check_many(
        ["fast:1", "slow:2"], timeout_sec=10, budget_sec=1)
    elapsed = time.monotonic() - started
    release.set()

    assert elapsed < 3, elapsed
    by_host = {item["host_port"]: item for item in out}
    assert by_host["fast:1"]["status"] == "alive"
    assert by_host["slow:2"]["status"] == "timeout"


def test_a_timeout_does_not_touch_the_stored_health(monkeypatch):
    """The row was alive; a budgeted pass must not mark it dead."""
    from backend.app.core import state

    state.set_proxy_health("3.3.3.3:1080", True, 0.4)
    before = state.proxy_entry("3.3.3.3:1080")

    monkeypatch.setattr(
        proxies_service, "check_one",
        lambda hp, timeout_sec=10, slug="tokenharbor", hooks=None:
            {"host_port": hp, "ok": False, "status": "timeout",
             "error": "not finished within the budget"},
    )
    proxies_service.check_many(["3.3.3.3:1080"], budget_sec=1)

    after = state.proxy_entry("3.3.3.3:1080")
    assert after["status"] == before["status"] == "alive"
    assert after["latency"] == before["latency"]


def test_one_provider_instance_serves_the_whole_batch(monkeypatch):
    """Constructing a provider per proxy is waste, not isolation."""
    built = []

    class _Hooks:
        def probe(self, proxy, timeout_ms):
            return 0.05

    original = proxies_service._provider

    def counting(slug="tokenharbor"):
        built.append(slug)
        return _Hooks()

    monkeypatch.setattr(proxies_service, "_provider", counting)
    try:
        proxies_service.check_many(
            ["a:1", "b:2", "c:3"], timeout_sec=2, budget_sec=5)
    finally:
        monkeypatch.setattr(proxies_service, "_provider", original)

    assert len(built) == 1, built