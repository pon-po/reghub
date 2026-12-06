# language: Python, file: reghub/health.py
"""What each exit taught us, kept between runs.

The pool used to start every run blind: 250 corpses probed again, the same
three burned exits picked again, 40 seconds spent to learn what the previous
run already knew.  This store is that memory.

Three kinds of fact, each with its own clock:

  alive       last successful probe; ordering uses it, nothing expires it
  dead        the tunnel did not answer -- retried after `DEAD_TTL`
  blocked     the site answered "too many sign-ups from this network", which
              it says to mean "try again in an hour".  Recorded per exit AND
              per /24: the same box wearing a different port, or a neighbour in
              the same prefix, is the same opinion of the site.
"""

import os
import sqlite3
import threading
import time

DEAD_TTL = 6 * 3600      # a closed port may reopen; not worth a retry sooner
SLOW_TTL = 15 * 60       # spoke SOCKS5, then stalled on the page: throttled,
                         # not dead -- a slow exit opens the site 20 s later
BLOCK_TTL = 3600         # the site's own wording: "try again in an hour"
FAIL_RETIRE = 3          # three failed probes in a row -> poison, not noise

_SCHEMA = """
CREATE TABLE IF NOT EXISTS exit (
    host        TEXT PRIMARY KEY,
    ok          INTEGER NOT NULL DEFAULT 0,
    fails       INTEGER NOT NULL DEFAULT 0,
    latency     REAL    NOT NULL DEFAULT 0,
    last_ok     REAL    NOT NULL DEFAULT 0,
    last_fail   REAL    NOT NULL DEFAULT 0,
    dead_until  REAL    NOT NULL DEFAULT 0,
    reason      TEXT    NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS net (
    prefix        TEXT PRIMARY KEY,
    blocked_until REAL NOT NULL DEFAULT 0,
    reason        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS exit_last_ok ON exit(last_ok);
"""


def prefix_of(host: str) -> str:
    """/24 for IPv4, /48 for IPv6 -- the unit the site counts sign-ups in."""
    if ":" in host:
        return ":".join(host.split(":")[:3])
    parts = host.split(".")
    if len(parts) == 4:
        return ".".join(parts[:3])
    return host


class Health:
    def __init__(self, path: str = ""):
        from .config import PROXY_HEALTH_FILE

        self.path = path or PROXY_HEALTH_FILE
        self._local = threading.local()
        self._lock = threading.Lock()
        self._init_schema()

    # ----- storage -------------------------------------------------------

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=15)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._conn()
            conn.executescript(_SCHEMA)
            conn.commit()

    # ----- reads ---------------------------------------------------------

    def usable(self, host_port: str) -> bool:
        host, _, _ = host_port.rpartition(":")
        now = time.time()
        try:
            conn = self._conn()
            row = conn.execute(
                "SELECT dead_until FROM exit WHERE host=?", (host_port,)
            ).fetchone()
            if row and row[0] > now:
                return False
            net = conn.execute(
                "SELECT blocked_until FROM net WHERE prefix=?",
                (prefix_of(host),),
            ).fetchone()
            if net and net[0] > now:
                return False
        except sqlite3.Error:
            return True     # an unreadable store must not starve the pool
        return True

    def blocked_for(self, host_port: str) -> float:
        """Seconds until this exit may be tried again; 0 when it may now."""
        host, _, _ = host_port.rpartition(":")
        now = time.time()
        try:
            conn = self._conn()
            row = conn.execute(
                "SELECT dead_until FROM exit WHERE host=?", (host_port,)
            ).fetchone()
            net = conn.execute(
                "SELECT blocked_until FROM net WHERE prefix=?",
                (prefix_of(host),),
            ).fetchone()
        except sqlite3.Error:
            return 0.0
        until = max(row[0] if row else 0.0, net[0] if net else 0.0)
        return max(0.0, until - now)

    def stats(self) -> str:
        now = time.time()
        try:
            conn = self._conn()
            alive = conn.execute(
                "SELECT COUNT(*) FROM exit WHERE last_ok > last_fail"
            ).fetchone()[0]
            blocked = conn.execute(
                "SELECT COUNT(*) FROM net WHERE blocked_until > ?", (now,)
            ).fetchone()[0]
            known = conn.execute("SELECT COUNT(*) FROM exit").fetchone()[0]
        except sqlite3.Error:
            return "health: unreadable"
        return f"health: {alive} alive / {known} known, {blocked} networks cooling"

    # ----- writes --------------------------------------------------------

    def mark_alive(self, host_port: str, latency: float) -> None:
        now = time.time()
        try:
            with self._lock:
                conn = self._conn()
                conn.execute(
                    "INSERT INTO exit(host, ok, fails, latency, last_ok, "
                    "dead_until, reason) VALUES(?,1,0,?,?,0,'') "
                    "ON CONFLICT(host) DO UPDATE SET ok=1, fails=0, "
                    "latency=excluded.latency, last_ok=excluded.last_ok, "
                    "dead_until=0, reason=''",
                    (host_port, float(latency), now),
                )
                conn.commit()
        except sqlite3.Error:
            pass

    def mark_dead(self, host_port: str, reason: str = "",
                  ttl: float = DEAD_TTL) -> None:
        now = time.time()
        try:
            with self._lock:
                conn = self._conn()
                conn.execute(
                    "INSERT INTO exit(host, ok, fails, last_fail, dead_until, "
                    "reason) VALUES(?,0,1,?,?,?) "
                    "ON CONFLICT(host) DO UPDATE SET fails=fails+1, "
                    "last_fail=excluded.last_fail, "
                    "dead_until=MAX(dead_until, excluded.dead_until), "
                    "reason=excluded.reason",
                    (host_port, now, now + ttl, reason[:160]),
                )
                conn.commit()
        except sqlite3.Error:
            pass

    def mark_blocked(self, host_port: str, reason: str = "",
                     ttl: float = BLOCK_TTL) -> None:
        """The site refused this network: rest the exit and its prefix."""
        host, _, _ = host_port.rpartition(":")
        until = time.time() + ttl
        try:
            with self._lock:
                conn = self._conn()
                conn.execute(
                    "INSERT INTO exit(host, ok, fails, last_fail, dead_until, "
                    "reason) VALUES(?,0,1,?,?,?) "
                    "ON CONFLICT(host) DO UPDATE SET fails=fails+1, "
                    "last_fail=excluded.last_fail, "
                    "dead_until=MAX(dead_until, excluded.dead_until), "
                    "reason=excluded.reason",
                    (host_port, time.time(), until, reason[:160]),
                )
                conn.execute(
                    "INSERT INTO net(prefix, blocked_until, reason) VALUES(?,?,?)"
                    " ON CONFLICT(prefix) DO UPDATE SET "
                    "blocked_until=MAX(blocked_until, excluded.blocked_until),"
                    " reason=excluded.reason",
                    (prefix_of(host), until, reason[:160]),
                )
                conn.commit()
        except sqlite3.Error:
            pass

    def sweep(self) -> int:
        """Drop cooling rows that already expired; returns how many went."""
        now = time.time()
        try:
            with self._lock:
                conn = self._conn()
                a = conn.execute(
                    "DELETE FROM net WHERE blocked_until < ? AND blocked_until > 0",
                    (now,),
                ).rowcount
                b = conn.execute(
                    "DELETE FROM exit WHERE dead_until > 0 AND dead_until < ? "
                    "AND fails >= ?", (now, FAIL_RETIRE),
                ).rowcount
                conn.commit()
                return a + b
        except sqlite3.Error:
            return 0


_STORE: "Health | None" = None
_STORE_LOCK = threading.Lock()


def store() -> Health:
    """One store per process."""
    global _STORE
    if _STORE is None:
        with _STORE_LOCK:
            if _STORE is None:
                _STORE = Health()
    return _STORE