# language: Python, file: backend/app/services/tasks.py
"""Task queue service and the SSE event generator.

The worker is a separate process (`python -m backend.app.worker.runner`); this
module only writes the queue row and reads events back out.
"""

import json
import os
import signal
import sys
import time
from typing import AsyncIterator, Optional

from ..core import db
from ..models import TaskCreate

TERMINAL = {"done", "failed", "stopped", "cancelled", "killed"}

# A cooperative stop checks in at every provider step; this long means the
# worker is stuck inside a single blocking call (DNS, TLS, a hung socket).
KILL_AFTER_SECONDS = 30.0


def create(payload: TaskCreate) -> dict:
    options = {
        "workers": payload.workers,
        "source": payload.source,
        "email": payload.email,
        "password": payload.password,
        "proxy": payload.proxy,
    }
    task = db.create_task(payload.provider, payload.count, options)
    db.add_event(task["id"], "info", "queue",
                 f"task queued: {payload.count} x {payload.provider}")
    return task


def get(task_id: str) -> Optional[dict]:
    return db.get_task(task_id)


def listing(limit: int = 100, status: Optional[str] = None) -> dict:
    items = db.list_tasks(limit, status)
    return {"items": items, "total": len(items)}


def stop(task_id: str) -> bool:
    ok, _status = cancel(task_id)
    return ok == "ok"


def cancel(task_id: str) -> tuple[str, str]:
    """Soft stop; see `db.request_cancel` for the outcome vocabulary."""
    outcome, status = db.request_cancel(task_id)
    if outcome == "ok":
        db.add_event(task_id, "warn", "cancel", "cancel requested by operator",
                     {"status": status})
    return outcome, status


def kill(task_id: str) -> tuple[str, Optional[int]]:
    """Hard stop after the cooperative path failed to land in 30 s."""
    outcome, pid = db.kill_task(task_id)
    if outcome != "ok":
        return outcome, pid
    db.add_event(task_id, "error", "cancel",
                 f"task killed: worker pid {pid or 'unknown'} signalled")
    _signal_pid(pid)
    return outcome, pid


def _signal_pid(pid: Optional[int]) -> None:
    """SIGTERM the worker that claimed the task.

    Never the API's own process: a misconfigured row must not take the server
    down with it.  A dead PID is fine -- the DB row already says "killed".
    """
    if not pid or pid == os.getpid():
        return
    try:
        if sys.platform == "win32":
            os.kill(pid, signal.SIGTERM)
        else:
            os.kill(pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        pass


def events(task_id: str, after_id: int = 0, limit: int = 400) -> list[dict]:
    return db.events_after(task_id, after_id, limit)


async def stream(task_id: str, after_id: int = 0,
                 is_disconnected=None) -> AsyncIterator[str]:
    """SSE: poll the task and its events every 500 ms.

    Frames:

      hello          once, on connect
      event          every new `task_events` row
      task           the row itself, every tick
      status_change  when `status` actually moved (drives the Stop button)
      cancel_timeout when a `cancelling` row overstays its 30 s grace
      done           terminal state, cursor at the tail

    The last two exist so the UI never has to reason about elapsed time
    itself: the server says "this stop is taking too long", and the console
    reveals the hard kill.
    """
    import asyncio

    cursor = after_id
    idle_ticks = 0
    last_status = None
    kill_hinted = False

    yield _frame("hello", {"task_id": task_id})
    while True:
        # A tab that closed must release this generator: a live SSE never ends
        # on its own, and uvicorn waits for open connections before a reload.
        if is_disconnected is not None and await is_disconnected():
            return
        task = db.get_task(task_id)
        if task is None:
            yield _frame("error", {"message": "task vanished"})
            return

        # A run mirrors every progress line, so the backlog can be deep: one
        # tick should drain a burst instead of dribbling 200 rows per 500 ms.
        batch = db.events_after(task_id, cursor, 500)
        for event in batch:
            cursor = event["id"]
            yield _frame("event", event)

        status = task["status"]
        if last_status is not None and status != last_status:
            yield _frame("status_change", {
                "id": task["id"],
                "from": last_status,
                "status": status,
                "success_count": task["success_count"],
                "fail_count": task["fail_count"],
            })
        last_status = status

        requested_at = task.get("cancel_requested_at") or 0
        if status == "cancelling" and not kill_hinted \
                and time.time() - requested_at >= KILL_AFTER_SECONDS:
            kill_hinted = True
            yield _frame("cancel_timeout", {
                "id": task["id"],
                "waited": round(time.time() - requested_at, 1),
            })

        yield _frame("task", {
            "id": task["id"],
            "status": status,
            "success_count": task["success_count"],
            "fail_count": task["fail_count"],
            "count": task["count"],
            "stop_requested": task["stop_requested"],
            "cancel_requested_at": requested_at,
            "worker_pid": task.get("worker_pid"),
        })

        if status in TERMINAL and not batch:
            idle_ticks += 1
            if idle_ticks >= 2:
                yield _frame("done", {"status": status})
                return
        else:
            idle_ticks = 0
        await asyncio.sleep(0.5)


def _frame(event: str, data: dict, event_id: int | None = None) -> str:
    body = json.dumps(data, ensure_ascii=False, default=str)
    cursor = "" if event_id is None else f"id: {event_id}\n"
    return f"{cursor}event: {event}\ndata: {body}\n\n"


async def stream_global(after_ts: float | None = None,
                        is_disconnected=None, *,
                        after_id: int = 0) -> AsyncIterator[str]:
    """Everything that happens, for the dashboard console widget."""
    import asyncio

    cursor = after_id
    page_size = 500
    yield _frame("hello", {"ts": time.time()})
    while True:
        if is_disconnected is not None and await is_disconnected():
            return
        batch = await asyncio.to_thread(db.global_events_after, cursor, after_ts, page_size)
        for event in batch:
            cursor = event["id"]
            yield _frame("event", event, cursor)
        if len(batch) < page_size:
            yield _frame("tick", {"ts": time.time()})
            await asyncio.sleep(0.5)
