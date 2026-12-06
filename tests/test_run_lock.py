"""The run lock is the guarantee that two registrars cannot share output.txt."""

import os
import subprocess
import sys
import time

from reghub import store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_run_lock_serialises_across_processes(tmp_path):
    out = str(tmp_path / "output.txt")
    child = (
        "import sys, time\n"
        f"sys.path.insert(0, {ROOT!r})\n"
        "from reghub.store import run_lock\n"
        f"with run_lock({out!r}):\n"
        "    print('held', flush=True)\n"
        "    time.sleep(3)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", child],
                            stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "held"
        start = time.monotonic()
        with store.run_lock(out):
            waited = time.monotonic() - start
    finally:
        proc.wait(timeout=15)
    assert waited > 1.0


def test_run_lock_is_exclusive_and_reusable(tmp_path):
    out = str(tmp_path / "output.txt")
    for _ in range(2):
        start = time.monotonic()
        with store.run_lock(out):
            pass
        assert time.monotonic() - start < 5.0
    assert os.path.exists(out + ".lock")
