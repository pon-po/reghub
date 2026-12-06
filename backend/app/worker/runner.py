# language: Python, file: backend/app/worker/runner.py
"""Task worker: `python -m backend.app.worker.runner`.

One process, one task at a time.  It claims a queued row, runs the registrar's
own parallel engine with providers, streams structured events into SQLite for
the SSE console, and releases the task when the run ends.
"""

import os
import sys
import threading
import time
import traceback
import weakref

from reghub.config import DEFAULT_WORKERS
from reghub.engine import run_parallel
from reghub.log import set_observer
from reghub.mail import TempMailClient
from reghub.proxy import DirectPool

from ..core import db
from ..core.config import load_config
from ..core.logging import log_event
from ..paths import anchor_cwd
from ..services import providers as providers_service
from ..services.proxy_pool import LeasePool
from ..services import runtime as runtime_service

POLL_SECONDS = 2.0
HEARTBEAT_SECONDS = 3.0

# A progress line is not urgent, so it rides a batch.  The size bounds how much
# a run can hide behind the writer; the age bounds how long a single line waits
# before the console shows it.
FLUSH_ROWS = 40
FLUSH_SECONDS = 0.4

# `log()` reports a status word, not a level.  Anything unexpected is `debug`:
# it still reaches the console, it just sorts below the failures.
STATUS_LEVEL = {
    "OK": "info",
    "FAIL": "warn",
    "STOP": "warn",
    "SKIP": "debug",
    "WAIT": "debug",
}

# `log_raw()` lines have no level of their own; the prefix is the level.
RAW_ERROR = {"FATAL", "CRASH", "ERROR", "TRACEBACK", "EXCEPTION"}
RAW_WARN_PREFIX = "FAIL"


class EventSink:
    """Every progress line of a run -> task_events + worker_state.

    Three sources feed it: the engine observer (`account_success`, `proxy`,
    structured `ctx.emit`), `reghub.log.log()` and `log_raw()`.  The last
    two are the ones that used to go to a stdout the worker discards, which is
    why a run looked silent while it was working.

    Writes are batched: one SQLite transaction per 40 lines or 0.4 s, with a
    forced flush on anything an operator is waiting for (a finished account, a
    failure).
    """

    def __init__(self, task_id: str):
        self.task_id = task_id
        self.last_beat = 0.0
        self.step = ""
        self.proxy = ""
        self._pending: list[dict] = []
        self._lock = threading.Lock()
        self._last_flush = time.time()
        self._register(self)

    # One timer for the whole process, not one thread per task: a worker runs
    # tasks back to back and a leaked thread per task would pile up.
    _live: "weakref.WeakSet[EventSink]" = weakref.WeakSet()
    _pump_thread: "threading.Thread | None" = None
    _pump_lock = threading.Lock()

    @classmethod
    def _register(cls, sink: "EventSink") -> None:
        with cls._pump_lock:
            cls._live.add(sink)
            if cls._pump_thread is None or not cls._pump_thread.is_alive():
                cls._pump_thread = threading.Thread(
                    target=cls._pump, daemon=True, name="event-sink")
                cls._pump_thread.start()

    @classmethod
    def _pump(cls) -> None:
        """Drain every live sink on a timer.

        `note()` used to flush only when the *next* line arrived, so a 40 s
        proxy probe left `run:` and `PROXY_PROBE` invisible and then stamped
        them all with one timestamp -- the console looked frozen mid-run.
        """
        while True:
            time.sleep(FLUSH_SECONDS)
            for sink in list(cls._live):
                try:
                    sink.flush()
                except Exception:
                    pass

    def beat(self, status: str = "working") -> None:
        now = time.time()
        if now - self.last_beat < HEARTBEAT_SECONDS:
            return
        self.last_beat = now
        db.worker_heartbeat(status, current_task=self.task_id,
                            current_step=self.step, current_proxy=self.proxy,
                            pid=os.getpid())

    def note(self, level: str, step: str, msg: str, data: dict | None = None,
             force: bool = False) -> None:
        if not msg:
            return
        with self._lock:
            self._pending.append({
                "level": level,
                "step": step or "",
                "msg": msg,
                "data": data or {},
            })
            due = (force or len(self._pending) >= FLUSH_ROWS
                   or time.time() - self._last_flush >= FLUSH_SECONDS)
        if due:
            self.flush()

    def flush(self) -> None:
        with self._lock:
            rows, self._pending = self._pending, []
            self._last_flush = time.time()
        if not rows:
            return
        try:
            db.add_events(self.task_id, rows)
        except Exception:
            pass

    # ----- `reghub.log` bridge ---------------------------------------

    def log_line(self, payload: dict) -> None:
        """One `log(n, step, ...)` row: already formatted, only level missing."""
        step = str(payload.get("step") or "")
        if step:
            self.step = step
        status = str(payload.get("status") or "").upper()
        line = str(payload.get("line") or "")
        self.note(STATUS_LEVEL.get(status, "debug"), step, line, payload)

    def raw_line(self, line: str) -> None:
        """One `log_raw` row: proxy probes, mail routing, registry failures."""
        if not line:
            return
        head = line.split(":", 1)[0].split(" ", 1)[0].upper()
        if head in RAW_ERROR or line.lstrip().startswith("Traceback"):
            level = "error"
        elif RAW_WARN_PREFIX in head:
            level = "warn"
        else:
            level = "debug"
        self.note(level, head.lower()[:24], line)

    def __call__(self, kind: str, payload: dict) -> None:
        try:
            if kind == "account_success":
                db.bump_task(self.task_id, "success_count")
                self.step = "account"
                self.note("success", "account",
                          f"account #{payload.get('n')} written: "
                          f"{payload.get('email')}", payload, force=True)
            elif kind == "account_failure":
                db.bump_task(self.task_id, "fail_count")
                self.step = str(payload.get("step") or "")
                self.note("warn", self.step,
                          f"attempt #{payload.get('n')} failed: "
                          f"{payload.get('reason', '')}", payload, force=True)
            elif kind == "proxy":
                self.proxy = str(payload.get("proxy") or "")
                self.step = "proxy"
                self.note("info", "proxy", f"exit {self.proxy}", payload)
            elif kind == "log":
                self.log_line(payload)
            elif kind == "raw":
                self.raw_line(str(payload.get("line") or ""))
            else:
                level = str(payload.get("level") or kind or "info")
                step = str(payload.get("step") or "")
                if step:
                    self.step = step
                message = str(payload.get("msg") or payload.get("line") or "")
                self.note(level, step, message, payload)
            self.beat()
        except Exception:
            # A UI event must never break a registration.
            pass


def _build_pool(task: dict, provider_cls):
    if not provider_cls.needs_proxy:
        # A direct provider talks to its own API host; asking it for a SOCKS5
        # exit would block the run on a pool it never uses.
        return DirectPool()
    # Every run leases from the same SQLite pool the scheduler fills and the
    # page shows, so the engine and the UI can no longer disagree about which
    # exits exist.  The pool re-reads the DB on every hand-out, so a scrape that
    # lands mid-run is visible immediately.
    return LeasePool(load_config())


def run_task(task: dict) -> None:
    task_id = task["id"]
    provider_slug = task["provider"]
    options = task.get("options") or {}
    sink = EventSink(task_id)

    if db.is_cancel_requested(task_id):
        # The row was cancelled while it sat in the queue: nothing to run.
        db.mark_cancelled(task_id, "cancelled before start")
        db.add_event(task_id, "warn", "cancel", "task cancelled by user")
        return

    config = load_config()
    # Row templates live in the registrar's globals and this is a separate
    # process: a settings save that happened after it started would be missed.
    runtime_service.apply(config)
    from reghub.providers.registry import get_provider

    try:
        provider_cls = get_provider(provider_slug)
    except KeyError:
        db.add_event(task_id, "error", "config",
                     f"provider is not in the registry: {provider_slug}")
        db.finish_task(task_id, "failed", "unknown provider")
        return

    provider_conf = config.providers.get(provider_slug)
    if provider_conf is not None and not provider_conf.enabled:
        db.add_event(task_id, "error", "config",
                     f"provider is disabled in the dev configuration: "
                     f"{provider_slug}")
        db.finish_task(task_id, "failed", "provider disabled")
        return

    db.worker_heartbeat("working", current_task=task_id, pid=os.getpid())
    db.add_event(task_id, "info", "start",
                 f"worker picked up task: {task['count']} x {provider_slug}")

    # Set before the pool is built: proxy-source resolution is the first thing
    # that logs, and a run that dies there must still leave a trail.
    set_observer(sink)
    try:
        pool = _build_pool(task, provider_cls)
        sink.note("info", "pool", f"pool ready: {pool.remaining()} proxies",
                  force=True)
        # A provider that blocks disposable domains brings its own chain, but
        # the panel's mail choice wins: `temp_mail.provider` is the operator
        # saying which domain this target accepts.
        order = runtime_service.mail_order(config,
                                           provider_cls.mail_backends)
        mail = (TempMailClient(order=order)
                if provider_cls.needs_email else None)
        workers = int(options.get("workers") or 0) or DEFAULT_WORKERS
        sink.note("info", "start",
                  f"engine starting: target {task['count']}, "
                  f"up to {workers} workers", force=True)

        from reghub.store import run_lock

        out_file, _ = (provider_cls.output_paths()
                       if hasattr(provider_cls, "output_paths") else (None, None))
        with run_lock(out_file):
            code = run_parallel(
                task["count"], pool, mail, task["success_count"], workers,
                provider_slug=provider_slug, observer=sink,
                should_stop=lambda: db.is_stop_requested(task_id),
                options=options,
            )
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        sink.note("error", "worker", detail[:400],
                  {"trace": traceback.format_exc()[-1500:]}, force=True)
        db.finish_task(task_id, "failed", detail[:300])
        log_event("task.crashed", task_id=task_id, error=detail[:300])
        return
    finally:
        set_observer(None)
        sink.flush()

    fresh = db.get_task(task_id) or {}
    cancelled = bool(fresh.get("stop_requested")) or code == 130 \
        or fresh.get("status") in ("cancelling", "cancelled", "killed")

    if code in (0, 3) and not cancelled:
        db.finish_task(task_id, "done")
        db.add_event(task_id, "success", "done",
                     f"task finished: {fresh.get('success_count', 0)} accounts")
    elif cancelled:
        saved = int(fresh.get("success_count") or 0)
        db.mark_cancelled(task_id, "cancelled by operator")
        db.add_event(task_id, "warn", "cancel", "task cancelled by user",
                     {"saved": saved})
        if fresh.get("status") != "killed":
            from reghub.telegram import notify_cancelled_async

            notify_cancelled_async(task_id, saved)
    else:
        db.finish_task(task_id, "failed", f"engine exit {code}")
        db.add_event(task_id, "error", "done", f"task failed: engine exit {code}")
    log_event("task.finished", task_id=task_id, code=code,
              cancelled=cancelled)


def _pid_alive(pid: int) -> bool:
    """True when a process with this pid still exists.

    The heartbeat alone cannot tell a live worker from one that died a second
    ago, and 14 of them once polled the same queue because of exactly that gap.
    """
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,
                                      False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _another_worker_lives() -> int:
    """The pid of a live worker that is not this process, or 0."""
    info = db.get_worker_state() or {}
    other = int(info.get("pid") or 0)
    if not other or other == os.getpid():
        return 0
    return other if _pid_alive(other) else 0


def main() -> int:
    anchor_cwd()
    db.init_db()
    providers_service.seed_providers()
    other = _another_worker_lives()
    if other:
        # One queue, one claimer.  A second poller would race for the same row
        # and both would spend proxies on it.
        log_event("worker.duplicate", pid=os.getpid(), holder=other)
        return 0
    stale = db.recover_stale_tasks()
    if stale:
        log_event("worker.recovered_stale", count=stale)
    db.worker_heartbeat("sleep", pid=os.getpid())
    log_event("worker.start", pid=os.getpid())

    last_beat = 0.0
    while True:
        task = db.next_queued_task()
        if task is None:
            if time.time() - last_beat >= HEARTBEAT_SECONDS:
                db.worker_heartbeat("sleep", pid=os.getpid())
                last_beat = time.time()
            time.sleep(POLL_SECONDS)
            continue
        if not db.claim_task(task["id"], os.getpid()):
            continue
        log_event("worker.claim", task_id=task["id"])
        try:
            run_task(task)
        except Exception:
            log_event("worker.task_error", task_id=task["id"],
                      trace=traceback.format_exc()[-1500:])
        db.worker_heartbeat("sleep", pid=os.getpid())
        last_beat = time.time()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        db.worker_heartbeat("stopped", pid=os.getpid())
        raise SystemExit(130)