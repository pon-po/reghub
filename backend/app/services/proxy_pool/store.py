# language: Python, file: backend/app/services/proxy_pool/store.py
"""SQLite storage for the single proxy pool (`proxies` table in tasks.db).

Every row is one `host:port/protocol` triple.  The scheduler writes scraped
rows, validation updates status/latency, the worker lease manager updates
`fail_count`/`last_used`.  The page reads the same table, so UI and engine can
no longer disagree about which proxies exist.
"""

from __future__ import annotations

import time
from typing import Iterable, Optional

from ...core import db

STATUSES = ("unknown", "alive", "dead", "blocked")


def _row(row) -> dict:
    item = dict(row)
    item["host_port"] = f"{item['host']}:{item['port']}"
    item["scheme"] = item["protocol"]
    return item


def count_all() -> int:
    with db.connect() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM proxies").fetchone()[0])


def count_available() -> int:
    with db.connect() as conn:
        return int(conn.execute(
            "SELECT COUNT(*) FROM proxies WHERE status IN ('alive', 'unknown')"
        ).fetchone()[0])


def upsert(rows: Iterable[dict]) -> tuple[int, int, list[int]]:
    """Insert/refresh scraped rows; return (inserted, updated, inserted_ids)."""
    inserted = updated = 0
    inserted_ids: list[int] = []
    now = time.time()
    with db.connect() as conn:
        for row in rows:
            host = str(row["host"])
            port = int(row["port"])
            protocol = str(row["protocol"]).lower()
            source = str(row.get("source") or "")
            country = str(row.get("country") or "")
            username = str(row.get("user") or "")
            password = str(row.get("pw") or "")
            latency = row.get("latency_ms")
            existing = conn.execute(
                "SELECT id FROM proxies WHERE host = ? AND port = ? "
                "AND protocol = ?", (host, port, protocol)).fetchone()
            if existing:
                conn.execute(
                    "UPDATE proxies SET source = ?, "
                    "country = CASE WHEN ? <> '' THEN ? ELSE country END, "
                    "username = CASE WHEN ? <> '' THEN ? ELSE username END, "
                    "password = CASE WHEN ? <> '' THEN ? ELSE password END, "
                    "latency_ms = COALESCE(?, latency_ms) "
                    "WHERE id = ?",
                    (source, country, country, username, username,
                     password, password, latency, existing["id"]))
                updated += 1
            else:
                cursor = conn.execute(
                    "INSERT INTO proxies (host, port, protocol, source, status, "
                    "country, username, password, latency_ms, added_at) "
                    "VALUES (?, ?, ?, ?, 'unknown', ?, ?, ?, ?, ?)",
                    (host, port, protocol, source, country, username,
                     password, latency, now))
                inserted_ids.append(int(cursor.lastrowid))
                inserted += 1
    return inserted, updated, inserted_ids


def list_rows(status: Optional[str] = None, protocol: Optional[str] = None,
              source: Optional[str] = None, limit: int = 500,
              offset: int = 0) -> list[dict]:
    query = "SELECT * FROM proxies WHERE 1 = 1"
    params: list = []
    if status:
        query += " AND status = ?"
        params.append(status)
    if protocol:
        query += " AND protocol = ?"
        params.append(protocol)
    if source:
        query += " AND source = ?"
        params.append(source)
    query += (" ORDER BY (status = 'alive') DESC, "
              "COALESCE(latency_ms, 1e9) ASC, id ASC LIMIT ? OFFSET ?")
    params += [limit, offset]
    with db.connect() as conn:
        return [_row(row) for row in conn.execute(query, params).fetchall()]


def get(proxy_id: int) -> Optional[dict]:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM proxies WHERE id = ?",
                           (proxy_id,)).fetchone()
    return _row(row) if row else None


def rows_by_host_ports(host_ports: list[str]) -> list[dict]:
    if not host_ports:
        return []
    out: list[dict] = []
    with db.connect() as conn:
        for host_port in host_ports:
            host, _, port = host_port.partition(":")
            if not port.isdigit():
                continue
            for row in conn.execute(
                    "SELECT * FROM proxies WHERE host = ? AND port = ?",
                    (host, int(port))).fetchall():
                out.append(_row(row))
    return out


def all_ids() -> list[int]:
    with db.connect() as conn:
        return [int(r["id"]) for r in
                conn.execute("SELECT id FROM proxies").fetchall()]


def pick(strategy: str, exclude_ids: set[int]) -> Optional[dict]:
    """The next row for a lease, honouring the configured rotation strategy."""
    orders = {
        "least_failures": ("fail_count ASC, COALESCE(latency_ms, 1e9) ASC, "
                           "COALESCE(last_used, 0) ASC"),
        "lru": "COALESCE(last_used, 0) ASC",
        "random": "RANDOM()",
    }
    order = orders.get(strategy, orders["least_failures"])
    query = ("SELECT * FROM proxies WHERE status IN ('alive', 'unknown')")
    params: list = []
    if exclude_ids:
        placeholders = ", ".join("?" for _ in exclude_ids)
        query += f" AND id NOT IN ({placeholders})"  # safe: placeholders only
        params.extend(sorted(exclude_ids))
    query += f" ORDER BY {order} LIMIT 1"  # safe: order from the dict above
    with db.connect() as conn:
        row = conn.execute(query, params).fetchone()
    return _row(row) if row else None


def mark_used(proxy_id: int) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE proxies SET last_used = ? WHERE id = ?",
                     (time.time(), proxy_id))


def record_result(proxy_id: int, success: bool, fail_threshold: int,
                  latency_ms: Optional[float] = None) -> dict:
    """Apply one lease verdict; returns the row after the update."""
    now = time.time()
    with db.connect() as conn:
        row = conn.execute("SELECT fail_count FROM proxies WHERE id = ?",
                           (proxy_id,)).fetchone()
        if row is None:
            return {}
        if success:
            conn.execute(
                "UPDATE proxies SET status = 'alive', fail_count = 0, "
                "last_checked = ?, latency_ms = COALESCE(?, latency_ms) "
                "WHERE id = ?", (now, latency_ms, proxy_id))
        else:
            fails = int(row["fail_count"]) + 1
            status = "dead" if fails >= max(1, fail_threshold) else None
            if status:
                conn.execute(
                    "UPDATE proxies SET fail_count = ?, status = ?, "
                    "last_checked = ? WHERE id = ?",
                    (fails, status, now, proxy_id))
            else:
                conn.execute(
                    "UPDATE proxies SET fail_count = ?, last_checked = ? "
                    "WHERE id = ?", (fails, now, proxy_id))
    return get(proxy_id) or {}


def set_check(proxy_id: int, ok: bool, latency_ms: Optional[float],
              error: str = "") -> None:
    with db.connect() as conn:
        conn.execute(
            "UPDATE proxies SET status = ?, latency_ms = COALESCE(?, latency_ms), "
            "last_checked = ?, fail_count = CASE WHEN ? THEN 0 ELSE fail_count END "
            "WHERE id = ?",
            ("alive" if ok else "dead", latency_ms, time.time(), 1 if ok else 0,
             proxy_id))


def set_status(proxy_id: int, status: str) -> None:
    if status not in STATUSES:
        return
    with db.connect() as conn:
        conn.execute("UPDATE proxies SET status = ? WHERE id = ?",
                     (status, proxy_id))


def delete_ids(ids: list[int]) -> int:
    if not ids:
        return 0
    placeholders = ", ".join("?" for _ in ids)
    with db.connect() as conn:
        cur = conn.execute(
            f"DELETE FROM proxies WHERE id IN ({placeholders})",  # safe: placeholders
            ids)
    return cur.rowcount


def delete_status(status: str) -> int:
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM proxies WHERE status = ?", (status,))
    return cur.rowcount


def prune_dead(days: int) -> int:
    cutoff = time.time() - max(1, days) * 86400
    with db.connect() as conn:
        cur = conn.execute(
            "DELETE FROM proxies WHERE status = 'dead' "
            "AND COALESCE(last_checked, added_at) < ?", (cutoff,))
    return cur.rowcount


def stats(series_days: int = 7) -> dict:
    now = time.time()
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n, AVG(latency_ms) AS lat "
            "FROM proxies GROUP BY status").fetchall()
        sources = conn.execute(
            "SELECT source, COUNT(*) AS total, "
            "SUM(CASE WHEN status = 'alive' THEN 1 ELSE 0 END) AS alive "
            "FROM proxies GROUP BY source ORDER BY total DESC").fetchall()
        series = []
        for offset in range(series_days - 1, -1, -1):
            start = now - (offset + 1) * 86400
            end = now - offset * 86400
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM proxies WHERE status = 'alive' "
                "AND last_checked >= ? AND last_checked < ?",
                (start, end)).fetchone()
            series.append({"day": offset, "alive": int(row["n"])})
    by_status = {r["status"]: int(r["n"]) for r in rows}
    alive_lat = [r["lat"] for r in rows if r["status"] == "alive"
                 and r["lat"] is not None]
    return {
        "total": sum(by_status.values()),
        "alive": by_status.get("alive", 0),
        "dead": by_status.get("dead", 0),
        "unknown": by_status.get("unknown", 0),
        "blocked": by_status.get("blocked", 0),
        "avg_latency_ms": round(sum(alive_lat) / len(alive_lat), 1)
        if alive_lat else None,
        "by_source": [{"source": r["source"] or "-",
                       "total": int(r["total"]),
                       "alive": int(r["alive"] or 0)} for r in sources],
        "series": series,
    }
