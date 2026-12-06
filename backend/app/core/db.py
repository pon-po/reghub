# language: Python, file: backend/app/core/db.py
"""SQLite task queue and event log.

This database stores TASKS and their log events.  It never stores accounts:
the account record is still `output.txt`, append-only, per §13.  WAL mode keeps
the SSE poller from blocking the worker's writes.
"""

import json
import sqlite3
import time
import uuid
from typing import Optional

from ..paths import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    count INTEGER NOT NULL,
    options_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'queued',
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    success_count INTEGER NOT NULL DEFAULT 0,
    fail_count INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    stop_requested INTEGER NOT NULL DEFAULT 0,
    cancel_requested_at REAL,
    worker_pid INTEGER
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, created_at);

CREATE TABLE IF NOT EXISTS task_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    ts REAL NOT NULL,
    level TEXT NOT NULL DEFAULT 'info',
    step TEXT NOT NULL DEFAULT '',
    msg TEXT NOT NULL DEFAULT '',
    data_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_task ON task_events(task_id, id);

CREATE TABLE IF NOT EXISTS worker_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    status TEXT NOT NULL DEFAULT 'sleep',
    pid INTEGER,
    started_at REAL,
    heartbeat REAL,
    current_task TEXT,
    current_step TEXT,
    current_proxy TEXT
);

-- The provider catalog.  Rows are written by the registry at process start
-- (dev mode) and only ever read afterwards: the dashboard cannot edit a
-- provider, it can only choose one.  Secrets never live here.
CREATE TABLE IF NOT EXISTS providers (
    slug TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    base_url TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    needs_proxy INTEGER NOT NULL DEFAULT 0,
    needs_email INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    seeded_at REAL NOT NULL
);

-- Owner auth.  Password hashes and sessions live beside the task queue so a
-- single file remains the panel's state; `auth_settings` only holds a signing
-- key when config.local.toml is read-only and the key could not be persisted.
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash BLOB NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    jti TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    expires INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    signing_key TEXT NOT NULL
);

-- The single proxy pool.  Sources scrape into it, the scheduler validates it,
-- the worker leases from it.  `status` is one of unknown/alive/dead/blocked;
-- `fail_count` is reset by a successful lease and grows on failure until
-- `proxies.fail_threshold` retires the row.
CREATE TABLE IF NOT EXISTS proxies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    host TEXT NOT NULL,
    port INTEGER NOT NULL,
    protocol TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'unknown',
    country TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    password TEXT NOT NULL DEFAULT '',
    latency_ms REAL,
    last_checked REAL,
    last_used REAL,
    fail_count INTEGER NOT NULL DEFAULT 0,
    added_at REAL NOT NULL,
    UNIQUE (host, port, protocol)
);
CREATE INDEX IF NOT EXISTS idx_proxies_status ON proxies(status);
CREATE INDEX IF NOT EXISTS idx_proxies_source ON proxies(source);
"""

# Columns added after the first release.  `CREATE TABLE IF NOT EXISTS` does not
# touch an existing table, so these are applied by `_migrate` on every start.
MIGRATIONS = (
    ("cancel_requested_at", "REAL"),
    ("worker_pid", "INTEGER"),
)

TASK_FIELDS = {
    "status", "started_at", "finished_at", "success_count", "fail_count",
    "error", "stop_requested", "cancel_requested_at", "worker_pid",
}

# A task in one of these states will not do any more work.
TERMINAL_STATUSES = ("done", "failed", "cancelled", "killed", "stopped")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns that appeared after the table was first created."""
    have = {row["name"] for row in conn.execute("PRAGMA table_info(tasks)")}
    for column, sql_type in MIGRATIONS:
        if column in have:
            continue
        # safe: identifiers come from the MIGRATIONS whitelist above
        conn.execute(f"ALTER TABLE tasks ADD COLUMN {column} {sql_type}")
    # Indexes on migrated columns can only be created once the column exists,
    # which is why this one is not part of `SCHEMA`.
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_cancel "
                 "ON tasks(status, cancel_requested_at)")


def _row(row: Optional[sqlite3.Row]) -> Optional[dict]:
    if row is None:
        return None
    data = dict(row)
    if "options_json" in data:
        try:
            data["options"] = json.loads(data.pop("options_json") or "{}")
        except ValueError:
            data["options"] = {}
    return data


# ============================== PROVIDERS ==============================

PROVIDER_FIELDS = (
    "display_name", "base_url", "model", "needs_proxy", "needs_email",
    "enabled", "sort_order",
)


def sync_providers(rows: list[dict]) -> int:
    """Replace the catalog with what the registry currently offers.

    Runs at every process start, so a plugin added or removed in dev mode is
    reflected without a migration.  The dashboard has no write path here.
    """
    now = time.time()
    with connect() as conn:
        for row in rows:
            values = {key: row.get(key) for key in PROVIDER_FIELDS}
            values["needs_proxy"] = int(bool(values.get("needs_proxy")))
            values["needs_email"] = int(bool(values.get("needs_email")))
            values["enabled"] = int(bool(values.get("enabled", True)))
            assignments = ", ".join(f"{key} = excluded.{key}"
                                    for key in PROVIDER_FIELDS)
            # safe: identifiers come from PROVIDER_FIELDS; values are bound
            conn.execute(
                f"INSERT INTO providers (slug, {', '.join(PROVIDER_FIELDS)}, "
                f"seeded_at) VALUES (?, {', '.join('?' for _ in PROVIDER_FIELDS)}, ?) "
                f"ON CONFLICT(slug) DO UPDATE SET {assignments}, "
                f"seeded_at = excluded.seeded_at",
                (row["slug"], *(values[key] for key in PROVIDER_FIELDS), now),
            )
        slugs = [row["slug"] for row in rows]
        if slugs:
            placeholders = ", ".join("?" for _ in slugs)
            # safe: placeholders only; the slugs themselves are bound
            conn.execute(f"DELETE FROM providers WHERE slug NOT IN ({placeholders})",
                         slugs)
        else:
            conn.execute("DELETE FROM providers")
    return len(rows)


def list_providers() -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM providers ORDER BY sort_order ASC, slug ASC").fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["needs_proxy"] = bool(item["needs_proxy"])
        item["needs_email"] = bool(item["needs_email"])
        item["enabled"] = bool(item["enabled"])
        out.append(item)
    return out


# ============================== TASKS ==============================

def create_task(provider: str, count: int, options: dict) -> dict:
    task_id = uuid.uuid4().hex[:12]
    now = time.time()
    with connect() as conn:
        conn.execute(
            "INSERT INTO tasks (id, provider, count, options_json, status, "
            "created_at) VALUES (?, ?, ?, ?, 'queued', ?)",
            (task_id, provider, count, json.dumps(options), now),
        )
    return get_task(task_id)


def get_task(task_id: str) -> Optional[dict]:
    with connect() as conn:
        return _row(conn.execute(
            "SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())


def list_tasks(limit: int = 100, status: Optional[str] = None) -> list[dict]:
    with connect() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE status = ? ORDER BY created_at DESC "
                "LIMIT ?", (status, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?",
                (limit,)).fetchall()
    return [_row(r) for r in rows]


def mark_cancelled(task_id: str, reason: str = "cancelled by operator") -> None:
    """Settle a row the worker has already stopped working on.

    Only called by the worker once the engine has returned, so the row cannot
    still be `cancelling` afterwards: the terminal write is unconditional on
    anything that is not already terminal.
    """
    with connect() as conn:
        conn.execute(
            "UPDATE tasks SET status = 'cancelled', finished_at = ?, "
            "error = ?, stop_requested = 1 "
            "WHERE id = ? AND status NOT IN ('done', 'failed', 'cancelled', "
            "'killed', 'stopped')",
            (time.time(), reason, task_id))


def next_queued_task() -> Optional[dict]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM tasks WHERE status = 'queued' "
            "ORDER BY created_at ASC LIMIT 1").fetchone()
    return _row(row)


def claim_task(task_id: str, worker_pid: Optional[int] = None) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE tasks SET status = 'running', started_at = ?, "
            "worker_pid = ? WHERE id = ? AND status = 'queued'",
            (time.time(), worker_pid, task_id))
    return cur.rowcount == 1


def update_task(task_id: str, **fields) -> None:
    clean = {k: v for k, v in fields.items() if k in TASK_FIELDS}
    if not clean:
        return
    assignments = ", ".join(f"{key} = ?" for key in clean)
    with connect() as conn:
        # safe: keys were filtered through TASK_FIELDS above
        conn.execute(f"UPDATE tasks SET {assignments} WHERE id = ?",
                     (*clean.values(), task_id))


def finish_task(task_id: str, status: str, error: str = "") -> None:
    update_task(task_id, status=status, finished_at=time.time(), error=error)


def bump_task(task_id: str, field: str) -> None:
    if field not in ("success_count", "fail_count"):
        return
    with connect() as conn:
        # safe: `field` was checked against the two counters above
        conn.execute(f"UPDATE tasks SET {field} = {field} + 1 WHERE id = ?",
                     (task_id,))


def request_cancel(task_id: str) -> tuple[str, str]:
    """Ask a task to stop and report what actually happened.

    Returns `(outcome, status)` where outcome is one of:

      missing    no such task
      finished   terminal already; nothing to cancel
      ok         `status` is the state to show the operator

    A queued task has no worker to cooperate, so it is finished on the spot; a
    running one becomes `cancelling` and the worker turns it into `cancelled`
    at its next step checkpoint.
    """
    now = time.time()
    with connect() as conn:
        row = conn.execute("SELECT status FROM tasks WHERE id = ?",
                           (task_id,)).fetchone()
        if row is None:
            return "missing", ""
        status = row["status"]
        if status in TERMINAL_STATUSES:
            return "finished", status
        if status == "cancelling":
            return "ok", "cancelling"
        if status == "queued":
            cur = conn.execute(
                "UPDATE tasks SET status = 'cancelled', cancel_requested_at = ?, "
                "finished_at = ?, stop_requested = 1 "
                "WHERE id = ? AND status = 'queued'", (now, now, task_id))
            if cur.rowcount == 1:
                return "ok", "cancelled"
        else:
            cur = conn.execute(
                "UPDATE tasks SET status = 'cancelling', "
                "cancel_requested_at = ?, stop_requested = 1 "
                "WHERE id = ? AND status IN ('running', 'cancelling')",
                (now, task_id))
            if cur.rowcount == 1:
                return "ok", "cancelling"
        # The row moved between the SELECT and the UPDATE; report what it is
        # now instead of guessing.
        fresh = conn.execute("SELECT status FROM tasks WHERE id = ?",
                             (task_id,)).fetchone()
        if fresh is None:
            return "missing", ""
        return ("finished" if fresh["status"] in TERMINAL_STATUSES
                else "ok"), fresh["status"]


def is_cancel_requested(task_id: str) -> bool:
    """The worker's stop predicate.

    A missing row counts as cancelled: nothing can be recorded any more, and
    running on would produce accounts nobody asked for.
    """
    with connect() as conn:
        row = conn.execute(
            "SELECT status, stop_requested FROM tasks WHERE id = ?",
            (task_id,)).fetchone()
    if row is None:
        return True
    return bool(row["stop_requested"]) or row["status"] in (
        "cancelling", "cancelled", "killed") or row["status"] in TERMINAL_STATUSES


def is_stop_requested(task_id: str) -> bool:
    """Kept for callers written before cancellation existed."""
    return is_cancel_requested(task_id)


def kill_task(task_id: str) -> tuple[str, Optional[int]]:
    """Force-stop: mark the row killed and hand back the worker PID to signal.

    The worker owns its own exit; this only records the verdict and returns the
    target.  A PID that is gone is not an error -- the row is already terminal.
    """
    with connect() as conn:
        row = conn.execute(
            "SELECT status, worker_pid FROM tasks WHERE id = ?",
            (task_id,)).fetchone()
        if row is None:
            return "missing", None
        if row["status"] in TERMINAL_STATUSES:
            return "finished", row["worker_pid"]
        conn.execute(
            "UPDATE tasks SET status = 'killed', finished_at = ?, "
            "cancel_requested_at = COALESCE(cancel_requested_at, ?), "
            "stop_requested = 1 WHERE id = ?",
            (time.time(), time.time(), task_id))
    return "ok", row["worker_pid"]


def recover_stale_tasks() -> int:
    """A worker restart must not leave tasks 'running' forever.

    A row that was already `cancelling` when the worker died keeps the
    operator's intent: it becomes `cancelled`, not `failed`.  Anything still
    `running` never stopped, so it is an honest failure.
    """
    now = time.time()
    with connect() as conn:
        cancelled = conn.execute(
            "UPDATE tasks SET status = 'cancelled', finished_at = ?, "
            "error = 'worker restarted while cancelling' "
            "WHERE status = 'cancelling'", (now,)).rowcount
        failed = conn.execute(
            "UPDATE tasks SET status = 'failed', finished_at = ?, "
            "error = 'worker restarted while task was running' "
            "WHERE status = 'running'", (now,)).rowcount
    return cancelled + failed


# ============================== EVENTS ==============================

def add_event(task_id: str, level: str, step: str, msg: str,
              data: Optional[dict] = None) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO task_events (task_id, ts, level, step, msg, data_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (task_id, time.time(), level, step or "", msg or "",
             json.dumps(data or {}, ensure_ascii=False, default=str)),
        )
    return int(cur.lastrowid)


def add_events(task_id: str, rows: list[dict]) -> int:
    """Insert a batch of events in one transaction.

    The worker mirrors every progress line into the console, so a run produces
    hundreds of rows per account.  One connection per line would turn the log
    stream into the run's bottleneck; this writes the whole batch at once.
    Returns the number of rows written.
    """
    if not rows:
        return 0
    now = time.time()
    payload = [
        (task_id, now, str(row.get("level") or "info"),
         str(row.get("step") or ""), str(row.get("msg") or ""),
         json.dumps(row.get("data") or {}, ensure_ascii=False, default=str))
        for row in rows
    ]
    with connect() as conn:
        conn.executemany(
            "INSERT INTO task_events (task_id, ts, level, step, msg, data_json) "
            "VALUES (?, ?, ?, ?, ?, ?)", payload)
    return len(payload)


def events_after(task_id: str, after_id: int = 0, limit: int = 500
                 ) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM task_events WHERE task_id = ? AND id > ? "
            "ORDER BY id ASC LIMIT ?", (task_id, after_id, limit)).fetchall()
    return _decode_events(rows)


def global_events_after(after_id: int, after_ts: float | None,
                        limit: int = 500) -> list[dict]:
    """Page by ID; an optional timestamp is a fixed filter, not a cursor."""
    query = "SELECT * FROM task_events WHERE id > ?"
    params = (after_id,)
    if after_ts is not None:
        query += " AND ts > ?"
        params += (after_ts,)
    with connect() as conn:
        rows = conn.execute(query + " ORDER BY id ASC LIMIT ?",
                            (*params, limit)).fetchall()
    return _decode_events(rows)


def _decode_events(rows: list[sqlite3.Row]) -> list[dict]:
    out = []
    for row in rows:
        item = dict(row)
        try:
            item["data"] = json.loads(item.pop("data_json") or "{}")
        except ValueError:
            item["data"] = {}
        out.append(item)
    return out


# ============================== WORKER ==============================

def worker_heartbeat(status: str = "sleep", current_task: Optional[str] = None,
                     current_step: str = "", current_proxy: str = "",
                     pid: Optional[int] = None) -> None:
    now = time.time()
    with connect() as conn:
        existing = conn.execute(
            "SELECT id FROM worker_state WHERE id = 1").fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO worker_state (id, status, pid, started_at, "
                "heartbeat, current_task, current_step, current_proxy) "
                "VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
                (status, pid, now, now, current_task, current_step,
                 current_proxy))
        else:
            conn.execute(
                "UPDATE worker_state SET status = ?, pid = COALESCE(?, pid), "
                "heartbeat = ?, current_task = ?, current_step = ?, "
                "current_proxy = ? WHERE id = 1",
                (status, pid, now, current_task, current_step, current_proxy))


def get_worker_state() -> Optional[dict]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM worker_state WHERE id = 1").fetchone()
    return dict(row) if row else None


# ============================== HISTORY ==============================

def history_aggregates(days: int = 7) -> dict:
    since = time.time() - days * 86400
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS tasks, COALESCE(SUM(success_count), 0) AS ok, "
            "COALESCE(SUM(fail_count), 0) AS fail FROM tasks "
            "WHERE created_at >= ? AND status != 'queued'", (since,)).fetchone()
    total = int(row["ok"]) + int(row["fail"]) if row else 0
    return {
        "days": days,
        "tasks": int(row["tasks"]) if row else 0,
        "accounts": int(row["ok"]) if row else 0,
        "failed": int(row["fail"]) if row else 0,
        "success_rate": round(100.0 * int(row["ok"]) / total, 1) if total else 0.0,
    }


def activity_daily(days: int = 7) -> list[dict]:
    """Successful accounts per day, oldest first."""
    now = time.time()
    out = []
    with connect() as conn:
        for offset in range(days - 1, -1, -1):
            start = now - (offset + 1) * 86400
            end = now - offset * 86400
            row = conn.execute(
                "SELECT COALESCE(SUM(success_count), 0) AS ok FROM tasks "
                "WHERE finished_at IS NOT NULL AND finished_at >= ? "
                "AND finished_at < ?", (start, end)).fetchone()
            out.append({"day": offset, "count": int(row["ok"]) if row else 0})
    return out
