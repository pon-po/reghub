# language: Python, file: tests/test_proxy_lap.py
"""A consumed list is not a spent list.

The site's cap clears hourly and a tunnel's rest expires, so an exit that was
refused at 10:00 is worth another look at 11:00.  `replenish` deliberately will
not re-add a host the pool already holds, so if the pool cannot lap its own
list, a long run that has walked off the end can only spin in place.
"""

import reghub.proxy as proxy_mod


class FakeHealth:
    """Everything is usable, nothing is remembered between calls."""

    def usable(self, host_port):
        return True

    def stats(self):
        return "fake"

    def mark_alive(self, host_port, latency):
        pass

    def mark_dead(self, host_port, reason="", ttl=None):
        pass


def _pool(monkeypatch, count=2, batch=2):
    monkeypatch.setattr(proxy_mod.health, "store", lambda: FakeHealth())
    monkeypatch.setattr(proxy_mod, "log_raw", lambda *a, **k: None)
    calls = []

    def fake_probe(batch_rows, timeout_ms=0, provider=None, refused=None):
        calls.append([p.host_port for p in batch_rows])
        return [(0.5 + i * 0.1, p) for i, p in enumerate(batch_rows)]

    monkeypatch.setattr(proxy_mod, "probe_batch", fake_probe)
    source = [proxy_mod.parse_proxy_line(f"10.0.0.{n}:1080")
              for n in range(1, count + 1)]
    return proxy_mod.ProxyPool(source, batch=batch), calls


def test_the_pool_laps_its_own_list_instead_of_spinning(monkeypatch):
    pool, calls = _pool(monkeypatch, count=2, batch=2)

    assert pool._refill() is True            # first pass over the list
    assert calls == [["10.0.0.1:1080", "10.0.0.2:1080"]]

    pool._ready.clear()                      # every exit has been handed out
    assert pool._refill() is True            # and the list is worth another look
    assert pool.laps == 1
    assert calls[1] == ["10.0.0.1:1080", "10.0.0.2:1080"]


def test_a_lap_happens_once_per_refill_so_a_dry_pool_still_reports_dry(monkeypatch):
    """The caller must get `False` back: `take()` is what pauses and harvests.

    Lapping inside the walk without a bound would keep `_refill` looping forever
    over rows that are all still cooling, and the pool would never return to the
    harvest path that actually adds supply.
    """

    class Cooling(FakeHealth):
        def usable(self, host_port):
            return False

    monkeypatch.setattr(proxy_mod.health, "store", lambda: Cooling())
    monkeypatch.setattr(proxy_mod, "log_raw", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(proxy_mod, "probe_batch",
                        lambda rows, **k: calls.append(len(rows)) or [])
    pool = proxy_mod.ProxyPool(
        [proxy_mod.parse_proxy_line("10.0.0.1:1080")], batch=1)

    assert pool._refill() is False
    assert calls == []                       # nothing was probed at all
    assert pool.laps == 1                    # it looked once, then admitted dry