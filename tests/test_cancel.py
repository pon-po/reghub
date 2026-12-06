# language: Python, file: tests/test_cancel.py
"""Cancellation: the HTTP contract, the step checkpoints, the polling loop and
the engine's promise that a stopped run never leaves a half-written row."""

import threading
import time
from datetime import datetime, timezone

import pytest

from reghub.errors import ProxyPoolExhausted, TaskCancelled
from reghub.engine import run_parallel
from reghub.providers.base import Account, RegistrationContext
from reghub.proxy import Proxy


def _proxy(n: int) -> Proxy:
    return Proxy(scheme="http", host=f"10.0.0.{n}", port=8000 + n)


# ============================== HTTP CONTRACT ==============================

def test_cancel_running_task_reports_cancelling(api_client):
    from backend.app.core import db

    task = api_client.post("/api/tasks", json={"count": 3}).json()
    # Simulate the worker having claimed the row.
    db.claim_task(task["id"], 4242)
    db.add_event(task["id"], "info", "start", "worker picked up task")

    response = api_client.post(f"/api/tasks/{task['id']}/cancel")

    assert response.status_code == 200
    assert response.json() == {"status": "cancelling"}
    row = api_client.get(f"/api/tasks/{task['id']}").json()
    assert row["status"] == "cancelling"
    assert row["cancel_requested_at"] > 0
    assert row["worker_pid"] == 4242
    # A cancelling row is idempotent: the operator can press Stop twice.
    assert api_client.post(
        f"/api/tasks/{task['id']}/cancel").json() == {"status": "cancelling"}


def test_cancel_finished_task_is_a_conflict(api_client):
    from backend.app.core import db

    task = api_client.post("/api/tasks", json={"count": 1}).json()
    db.finish_task(task["id"], "done")

    response = api_client.post(f"/api/tasks/{task['id']}/cancel")

    assert response.status_code == 409
    assert response.json()["error"] == "task already finished"


def test_cancel_unknown_task_is_404(api_client):
    response = api_client.post("/api/tasks/nope/cancel")
    assert response.status_code == 404
    assert response.json()["error"] == "task not found"


def test_kill_marks_the_row_and_reports_the_pid(api_client):
    from backend.app.core import db

    task = api_client.post("/api/tasks", json={"count": 1}).json()
    db.claim_task(task["id"], 999999)  # a PID no test process owns

    response = api_client.post(f"/api/tasks/{task['id']}/kill")

    assert response.status_code == 200
    assert response.json()["status"] == "killed"
    assert response.json()["pid"] == 999999
    assert api_client.get(f"/api/tasks/{task['id']}").json()["status"] == "killed"


def test_cancel_is_recorded_as_an_event(api_client):
    task = api_client.post("/api/tasks", json={"count": 1}).json()
    api_client.post(f"/api/tasks/{task['id']}/cancel")

    events = api_client.get(f"/api/tasks/{task['id']}/events").json()["items"]
    assert any("cancel requested" in e["msg"] for e in events)


def test_stream_announces_a_status_change(api_client):
    import asyncio

    from backend.app.core import db
    from backend.app.services import tasks as tasks_service

    task = api_client.post("/api/tasks", json={"count": 1}).json()
    db.claim_task(task["id"], 4242)

    def flip():
        time.sleep(0.7)
        db.mark_cancelled(task["id"])

    threading.Thread(target=flip, daemon=True).start()

    async def collect() -> list[str]:
        frames: list[str] = []
        async for chunk in tasks_service.stream(task["id"]):
            frames.append(chunk)
            if any("status_change" in f for f in frames) and \
                    any("event: done" in f for f in frames):
                break
            if len(frames) > 24:
                break
        return frames

    frames = asyncio.run(collect())
    assert any("status_change" in f for f in frames)
    assert any('"status": "cancelled"' in f for f in frames)
    assert any("event: done" in f for f in frames)


def test_stream_offers_the_kill_switch_after_the_grace_period(api_client,
                                                             monkeypatch):
    import asyncio

    from backend.app.core import db
    from backend.app.services import tasks as tasks_service

    task = api_client.post("/api/tasks", json={"count": 1}).json()
    db.claim_task(task["id"], 4242)
    api_client.post(f"/api/tasks/{task['id']}/cancel")
    # Pretend the 30 s grace is already spent.
    monkeypatch.setattr(tasks_service, "KILL_AFTER_SECONDS", 0.0)

    async def collect() -> list[str]:
        frames: list[str] = []
        async for chunk in tasks_service.stream(task["id"]):
            frames.append(chunk)
            if any("cancel_timeout" in f for f in frames):
                break
            if len(frames) > 8:
                break
        return frames

    frames = asyncio.run(collect())
    assert any("cancel_timeout" in f for f in frames)
    assert any('"status": "cancelling"' in f for f in frames)


# ============================== CHECKPOINTS ==============================

def test_context_checkpoint_raises_only_when_asked():
    ctx = RegistrationContext(email="", password="")
    ctx.checkpoint("start")  # no predicate: never cancels

    stop = threading.Event()
    ctx.is_cancelled = stop.is_set
    ctx.checkpoint("start")

    stop.set()
    with pytest.raises(TaskCancelled):
        ctx.checkpoint("submit")


def test_context_treats_a_broken_predicate_as_stop():
    def broken():
        raise RuntimeError("db gone")

    ctx = RegistrationContext(email="", password="", is_cancelled=broken)
    assert ctx.cancelled() is True


def test_wait_for_verify_link_hears_the_stop_during_a_sleep():
    from reghub.providers.tokenharbor import TokenHarborProvider

    calls = {"n": 0}

    class Mail:
        def get_messages(self, email, proxy=None, is_cancelled=None):
            calls["n"] += 1
            if is_cancelled and is_cancelled():
                raise TaskCancelled("mail-poll")
            return []

    stop = threading.Event()
    provider = TokenHarborProvider()

    def flip():
        time.sleep(0.1)  # the provider is already inside its first nap
        stop.set()

    threading.Thread(target=flip, daemon=True).start()
    started = time.monotonic()
    with pytest.raises(TaskCancelled):
        provider.wait_for_verify_link(Mail(), "a@x.test", 1, "direct",
                                      is_cancelled=stop.is_set)
    # The poll interval is seconds long; the sliced nap must cut that to the
    # next 250 ms slice rather than finishing the sleep.
    assert time.monotonic() - started < 2.0


# ============================== ENGINE ==============================

class _Pool:
    """Just enough of `ProxyPool` for `run_parallel`."""

    def __init__(self, count: int):
        self._free = [_proxy(i + 1) for i in range(count)]
        self._reuse = []

    def take(self):
        if self._free:
            return self._free.pop()
        if self._reuse:
            return self._reuse.pop()
        raise ProxyPoolExhausted("empty")

    def give_back(self, proxy):
        self._reuse.append(proxy)

    def discard(self, proxy):
        pass

    def remaining(self) -> int:
        return len(self._free) + len(self._reuse)


class _FakeProvider:
    slug = "fake"
    display_name = "Fake"
    needs_proxy = False
    needs_email = False
    account_password = "pw"

    def __init__(self, proxy=None):
        self.proxy = proxy

    def account_row(self, n, key):
        return f"{n}|{key}"

    def credential_row(self, n, email, password):
        return f"{self.slug}|{n}|{email}|{password}"

    def register(self, ctx):
        ctx.checkpoint("start")
        time.sleep(0.15)  # a window for the stop to land mid-attempt
        ctx.checkpoint("submit")
        return Account(provider=self.slug, email=f"u{ctx.n}@x.test",
                       password="pw", api_key=f"thk_live_{ctx.n}",
                       created_at=datetime.now(timezone.utc))


def test_run_stops_on_cancel_and_never_writes_a_partial_line(store_paths,
                                                             monkeypatch):
    import reghub.engine as engine

    monkeypatch.setattr(engine, "get_provider", lambda slug: _FakeProvider)
    stop = threading.Event()
    threading.Timer(0.05, stop.set).start()

    code = run_parallel(6, _Pool(6), None, 0, 3, provider_slug="fake",
                        should_stop=stop.is_set)

    assert code == 130
    text = store_paths.output.read_text(encoding="utf-8") if \
        store_paths.output.exists() else ""
    for line in text.splitlines():
        # A committed row is exactly key|email|password -- never truncated.
        assert line.count("|") == 2, repr(line)


def test_cancel_before_start_does_not_touch_the_output(store_paths,
                                                       monkeypatch):
    import reghub.engine as engine

    monkeypatch.setattr(engine, "get_provider", lambda slug: _FakeProvider)

    code = run_parallel(2, _Pool(2), None, 0, 1, provider_slug="fake",
                        should_stop=lambda: True)

    assert code == 130
    assert not store_paths.output.exists()


def test_completed_accounts_survive_a_later_cancel(store_paths, monkeypatch):
    """Whatever finished before the stop is already in output.txt, whole."""
    import reghub.engine as engine

    monkeypatch.setattr(engine, "get_provider", lambda slug: _FakeProvider)

    code = run_parallel(4, _Pool(4), None, 0, 1, provider_slug="fake")

    assert code == 0
    lines = store_paths.output.read_text(encoding="utf-8").splitlines()
    assert lines == ["1|thk_live_1", "2|thk_live_2",
                     "3|thk_live_3", "4|thk_live_4"]
    creds = store_paths.credentials.read_text(encoding="utf-8").splitlines()
    assert creds[0] == "fake|1|u1@x.test|pw"
    assert len(creds) == 4


def test_the_run_waits_for_the_summary_upload(store_paths, monkeypatch):
    """The one end-of-run message must outlive `run_parallel`, but not forever.

    A daemon thread alone is killed when the process exits, so the engine joins
    it -- with a ceiling, so a dead Telegram cannot hold a finished run.
    """
    import reghub.engine as engine

    monkeypatch.setattr(engine, "get_provider", lambda slug: _FakeProvider)
    waited = []

    class _Thread:
        def join(self, timeout=None):
            waited.append(timeout)

    monkeypatch.setattr(engine, "notify_summary_async",
                        lambda *a, **k: _Thread())

    code = run_parallel(1, _Pool(1), None, 0, 1, provider_slug="fake")

    assert code == 0
    assert waited == [engine.TG_SUMMARY_WAIT]
    assert engine.TG_SUMMARY_WAIT > 0