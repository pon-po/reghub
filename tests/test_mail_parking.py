# language: Python, file: tests/test_mail_parking.py
"""A failing mail backend is parked, not buried.

Real sequence: tempmail.lol started answering 403 (an account is now required to
mint inboxes) and dropmail/mail.tm each failed three times early in a 20-worker
run.  All three were retired for the whole run, so every attempt fell through to
temp.tf's shared gmail/outlook bases -- which the site answers with "this email
is already on board" once the base has been used.  A quota refills; a backend
parked for the run never does.
"""

import time

import reghub.mail as mail_mod
from reghub.mail import TempMailClient


class Backend:
    def __init__(self, name):
        self.name = name
        self.calls = 0

    def create_address(self, proxy=None):
        self.calls += 1
        return f"box{self.calls}@{self.name}"


def _client(*names):
    client = TempMailClient.__new__(TempMailClient)      # no real backends
    client.backends = [Backend(n) for n in names]
    client._owner = {}
    client._dead = set()
    client._parked = {}
    client._failures = {}
    client._totals = {}
    import threading
    client._lock = threading.Lock()
    return client


def test_a_parked_backend_comes_back(monkeypatch):
    monkeypatch.setattr(mail_mod, "log_raw", lambda *a, **k: None)
    monkeypatch.setattr(TempMailClient, "PARK_SECONDS", 0.05)
    client = _client("dropmail", "temp.tf")

    for _ in range(TempMailClient.RETIRE_AFTER):
        client._note_backend("dropmail", ok=False)

    assert [b.name for b in client._live()] == ["temp.tf"]
    time.sleep(0.06)
    assert [b.name for b in client._live()] == ["dropmail", "temp.tf"]


def test_a_success_forgets_the_failures(monkeypatch):
    monkeypatch.setattr(mail_mod, "log_raw", lambda *a, **k: None)
    client = _client("dropmail")

    for _ in range(TempMailClient.RETIRE_AFTER - 1):
        client._note_backend("dropmail", ok=False)
    client._note_backend("dropmail", ok=True)
    for _ in range(TempMailClient.RETIRE_AFTER - 1):
        client._note_backend("dropmail", ok=False)

    assert [b.name for b in client._live()] == ["dropmail"]


def test_enough_failures_retire_it_for_the_run(monkeypatch):
    monkeypatch.setattr(mail_mod, "log_raw", lambda *a, **k: None)
    monkeypatch.setattr(TempMailClient, "PARK_SECONDS", 0.0)
    client = _client("dropmail", "mailtm")

    for _ in range(TempMailClient.RETIRE_TOTAL):
        client._note_backend("dropmail", ok=False)

    assert [b.name for b in client._live()] == ["mailtm"]
    assert "dropmail" in client._dead


def test_when_everything_is_parked_one_still_answers(monkeypatch):
    """The run must not spin: a long task cannot wait out a cooldown."""

    monkeypatch.setattr(mail_mod, "log_raw", lambda *a, **k: None)
    monkeypatch.setattr(TempMailClient, "PARK_SECONDS", 600.0)
    client = _client("dropmail", "mailtm", "temp.tf")

    for name in ("dropmail", "mailtm", "temp.tf"):
        for _ in range(TempMailClient.RETIRE_AFTER):
            client._note_backend(name, ok=False)

    assert [b.name for b in client._live()] == ["dropmail"]


def test_a_refused_address_parks_the_backend_that_minted_it(monkeypatch):
    """temp.tf mints shared gmail bases; the target says "already on board".

    Without this the chain keeps asking the same backend for another address
    and keeps getting a base the target has already seen.
    """

    monkeypatch.setattr(mail_mod, "log_raw", lambda *a, **k: None)
    client = _client("temp.tf", "dropmail")
    client._owner["a+1@gmail.com"] = client.backends[0]

    client.note_refused("a+1@gmail.com")
    assert [b.name for b in client._live()] == ["temp.tf", "dropmail"]

    for _ in range(TempMailClient.RETIRE_AFTER - 1):
        client.note_refused("a+1@gmail.com")
    assert [b.name for b in client._live()] == ["dropmail"]


def test_marking_a_backend_blocked_still_retires_it(monkeypatch):
    monkeypatch.setattr(mail_mod, "log_raw", lambda *a, **k: None)
    client = _client("temp.tf", "dropmail")
    client._owner["a+1@gmail.com"] = client.backends[0]

    client.mark_blocked("a+1@gmail.com")

    assert [b.name for b in client._live()] == ["dropmail"]