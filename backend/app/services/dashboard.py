# language: Python, file: backend/app/services/dashboard.py
"""Assembles the ten dashboard widgets.

Each widget is self-describing (`id`, `title`, `kind`, `data`) so the frontend
renders whatever the API sends instead of hard-coding ten component calls.
"""

import time

from ..core import db, state
from . import accounts as accounts_service
from . import proxies as proxies_service
from . import providers as providers_service
from . import system as system_service


def _worker_card() -> dict:
    info = db.get_worker_state() or {}
    heartbeat = info.get("heartbeat") or 0
    alive = bool(heartbeat) and (time.time() - heartbeat) < 15
    status = info.get("status") or "offline"
    if not alive:
        status = "offline"
    current = info.get("current_task")
    task = db.get_task(current) if current else None
    return {
        "status": status,
        "pid": info.get("pid"),
        "heartbeat_age": round(time.time() - heartbeat, 1) if heartbeat else None,
        "current_task": current,
        # The Stop control has to know whether the row is already winding down;
        # the worker's own status says nothing about that.
        "current_task_status": (task or {}).get("status") or "",
        "current_task_count": (task or {}).get("count"),
        "current_task_success": (task or {}).get("success_count"),
        "current_step": info.get("current_step") or "",
        "current_proxy": info.get("current_proxy") or "",
    }


def widgets() -> list[dict]:
    items = accounts_service.all_accounts_any()
    counts = accounts_service.counts(items)
    agg = db.history_aggregates(7)
    queue = db.list_tasks(limit=6)
    active = [t for t in queue if t["status"] in ("queued", "running")]
    proxy_stats = proxies_service.summary()
    recent = list(reversed(items[-5:])) if items else []
    readiness = providers_service.readiness("tokenharbor")

    return [
        {"id": "accounts", "title": "Accounts", "kind": "stat",
         "data": {"value": counts["total"],
                  "label": "all providers"}},
        {"id": "success_rate", "title": "Success rate", "kind": "stat",
         "data": {"value": agg["success_rate"], "suffix": "%",
                  "label": f"{agg['accounts']} ok / {agg['failed']} failed, 7d"}},
        {"id": "queue", "title": "Queue", "kind": "stat",
         "data": {"value": len(active),
                  "label": f"{sum(1 for t in queue if t['status'] == 'running')} running"}},
        {"id": "proxies", "title": "Proxies", "kind": "stat",
         "data": {"value": proxy_stats["alive"],
                  "label": f"{proxy_stats['total']} total / "
                           f"{proxy_stats['dead']} dead"}},
        {"id": "activity", "title": "Activity", "kind": "chart",
         "data": {"series": db.activity_daily(7), "unit": "accounts"}},
        {"id": "recent", "title": "Recent accounts", "kind": "list",
         "data": {"items": [{"n": i["n"], "email": i["email"],
                             "key": i["api_key"][:16] + "...",
                             "state": i["key_valid"]} for i in recent]}},
        {"id": "task_queue", "title": "Task queue", "kind": "tasks",
         "data": {"items": [{"id": t["id"], "status": t["status"],
                             "count": t["count"],
                             "success": t["success_count"],
                             "fail": t["fail_count"]} for t in queue]}},
        {"id": "worker", "title": "Worker", "kind": "worker",
         "data": _worker_card()},
        {"id": "system", "title": "Host", "kind": "gauges",
         "data": system_service.snapshot()},
        {"id": "console", "title": "Console", "kind": "log",
         "data": {"items": system_service.tail_log(40)}},
    ]


def payload() -> dict:
    status = providers_service.provider_status_map()
    th = status.get("tokenharbor") or {}
    return {
        "widgets": widgets(),
        "provider_status": {
            "slug": "tokenharbor",
            "label": th.get("display_name", "TokenHarbor"),
            "enabled": bool(th.get("enabled", True)),
            "prepared": bool(th.get("prepared", False)),
            "tg_sent": state.tg_sent_count(),
        },
    }