# language: Python, file: backend/app/api/routes.py
"""HTTP API.  Thin routers; all behaviour lives in `app.services`."""

import subprocess
import sys
import threading
import time
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ..core import db
from ..core.config import (
    apply_update, load_config, public_config, reset_local,
)
from ..core.logging import log_event
from ..models import (
    MailTestRequest, MailTestResult, PreparedOut, ProxyAdd,
    ProxyCheckRequest, ProxyList, ProxySourceInfo, ProxyStats,
    ProxyValidateRequest, SettingsUpdate, SystemOut, TaskCreate,
    TaskList, TelegramTestRequest, TelegramTestResult,
)
from ..paths import BACKEND_DIR, ROOT
from ..services import dashboard as dashboard_service
from ..services import mail as mail_service
from ..services import proxies as proxies_service
from ..services import providers as providers_service
from ..services import runtime as runtime_service
from ..services import system as system_service
from ..services import tasks as tasks_service
from reghub.providers.registry import get_provider
from .accounts import router as accounts_router

router = APIRouter(prefix="/api")
public = APIRouter(prefix="/api")
router.include_router(accounts_router)

# A heartbeat older than this is a dead worker, not a slow one.
WORKER_ALIVE_SECONDS = 15.0
_SPAWN_LOCK = threading.Lock()


# ============================== HEALTH ==============================

@public.get("/health")
def health() -> dict:
    return {"ok": True, "ts": time.time(), "version": "2.0.0"}


@router.get("/dashboard")
def dashboard() -> dict:
    return dashboard_service.payload()


# ============================== TASKS ==============================

@router.post("/tasks")
def create_task(payload: TaskCreate) -> dict:
    try:
        get_provider(payload.provider)
    except KeyError:
        raise HTTPException(400, f"unknown provider: {payload.provider}")
    readiness = providers_service.readiness(payload.provider)
    if not readiness["enabled"]:
        raise HTTPException(
            409, f"provider is disabled in the dev configuration: "
                 f"{payload.provider}")
    task = tasks_service.create(payload)
    spawned = spawn_worker()
    if not spawned.get("started"):
        db.add_event(task["id"], "info", "worker",
                     "worker already running")
    log_event("task.created", task_id=task["id"], provider=payload.provider,
              count=payload.count)
    return task


@router.get("/tasks")
def list_tasks(limit: int = Query(50, ge=1, le=500),
               status: str | None = None) -> TaskList:
    return TaskList(**tasks_service.listing(limit, status or None))


@router.get("/tasks/{task_id}")
def get_task(task_id: str) -> dict:
    task = tasks_service.get(task_id)
    if task is None:
        raise HTTPException(404, "task not found")
    return task


@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: str) -> JSONResponse:
    """Ask a task to stop.  Idempotent while it is still winding down."""
    outcome, status = tasks_service.cancel(task_id)
    if outcome == "missing":
        return JSONResponse({"error": "task not found"}, status_code=404)
    if outcome == "finished":
        return JSONResponse({"error": "task already finished"},
                            status_code=409)
    return JSONResponse({"status": status}, status_code=200)


@router.post("/tasks/{task_id}/kill")
def kill_task(task_id: str) -> JSONResponse:
    """Last resort when a cooperative stop has not landed in 30 s."""
    outcome, pid = tasks_service.kill(task_id)
    if outcome == "missing":
        return JSONResponse({"error": "task not found"}, status_code=404)
    if outcome == "finished":
        return JSONResponse({"error": "task already finished"},
                            status_code=409)
    return JSONResponse({"status": "killed", "pid": pid}, status_code=200)


@router.post("/tasks/{task_id}/stop")
def stop_task(task_id: str) -> dict:
    """Legacy alias kept for older clients; same soft stop as `/cancel`."""
    outcome, _status = tasks_service.cancel(task_id)
    if outcome != "ok":
        raise HTTPException(409, "task is not stoppable")
    return {"ok": True}


@router.get("/tasks/{task_id}/events")
def task_events(task_id: str, after: int = 0, limit: int = 500) -> dict:
    if tasks_service.get(task_id) is None:
        raise HTTPException(404, "task not found")
    return {"items": tasks_service.events(task_id, after, limit)}


@router.get("/tasks/{task_id}/stream")
async def stream_task(task_id: str, request: Request,
                      after: int = 0) -> StreamingResponse:
    if tasks_service.get(task_id) is None:
        raise HTTPException(404, "task not found")
    return StreamingResponse(
        tasks_service.stream(task_id, after, request.is_disconnected),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"},
    )


@router.get("/stream")
async def stream_global(request: Request,
                        after_ts: float | None = None) -> StreamingResponse:
    try:
        after_id = int(request.headers.get("last-event-id", "0"))
    except ValueError:
        after_id = 0
    if not 0 <= after_id <= 2**63 - 1:
        after_id = 0
    return StreamingResponse(
        tasks_service.stream_global(after_ts, request.is_disconnected,
                                    after_id=after_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"},
    )


# ============================== PROVIDERS ==============================

@router.get("/providers")
def list_providers() -> dict:
    return {"items": providers_service.list_providers()}


@router.get("/providers/{slug}/readiness", response_model=PreparedOut)
def provider_readiness(slug: str) -> PreparedOut:
    return PreparedOut(**providers_service.readiness(slug))


# ============================== PROXIES ==============================

@router.get("/proxies", response_model=ProxyList)
def list_proxies(
    status: Optional[str] = Query(None),
    protocol: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    limit: int = Query(500, ge=1, le=5000),
    offset: int = Query(0, ge=0),
) -> ProxyList:
    items = proxies_service.list_proxies(status=status, protocol=protocol,
                                         source=source, limit=limit,
                                         offset=offset)
    stats = proxies_service.summary()
    return ProxyList(items=items, **stats)


@router.get("/proxies/stats", response_model=ProxyStats)
def proxy_stats(days: int = Query(7, ge=1, le=30)) -> ProxyStats:
    return ProxyStats(**proxies_service.stats(days))


@router.get("/proxies/sources", response_model=list[ProxySourceInfo])
def proxy_sources() -> list[ProxySourceInfo]:
    return [ProxySourceInfo(**item) for item in proxies_service.sources()]


async def _scrape_and_log() -> None:
    """Background scrape: the request returns immediately, this logs the rest."""
    try:
        result = await proxies_service.scrape()
        log_event("proxies.scraped",
                  **{k: v for k, v in result.items() if k != "errors"})
    except Exception as exc:  # noqa: BLE001 - a background task must not crash
        log_event("proxies.scrape_error",
                  error=f"{type(exc).__name__}: {str(exc)[:200]}")


@router.post("/proxies/scrape", status_code=202)
async def scrape_proxies(background: BackgroundTasks) -> dict:
    background.add_task(_scrape_and_log)
    return {"accepted": True}


@router.post("/proxies/validate")
async def validate_proxies(payload: ProxyValidateRequest) -> dict:
    ids = [] if payload.all else payload.ids
    if not payload.all and not ids:
        raise HTTPException(400, "no proxies to validate")
    result = await proxies_service.validate(ids or None)
    log_event("proxies.validated", **result)
    return result


@router.delete("/proxies/{proxy_id}")
def delete_proxy(proxy_id: int) -> dict:
    removed = proxies_service.delete([proxy_id])
    log_event("proxies.deleted", removed=removed)
    return {"removed": removed, **proxies_service.summary()}


@router.delete("/proxies")
def delete_proxies(
    ids: list[int] = Query(default_factory=list),
    status: Optional[str] = Query(None),
) -> dict:
    if status == "dead":
        removed = proxies_service.delete_dead()
    else:
        removed = proxies_service.delete(ids)
    log_event("proxies.deleted", removed=removed)
    return {"removed": removed, **proxies_service.summary()}


# ---- legacy aliases -------------------------------------------------

@router.post("/proxies/add")
def add_proxies(payload: ProxyAdd) -> dict:
    added = proxies_service.append_lines(payload.lines)
    log_event("proxies.added", count=added)
    return {"added": added, **proxies_service.summary()}


@router.post("/proxies/check")
def check_proxies(payload: ProxyCheckRequest) -> dict:
    if payload.all:
        targets = [i["host_port"]
                   for i in proxies_service.list_proxies(limit=5000)]
    else:
        targets = payload.host_ports
    if not targets:
        raise HTTPException(400, "no proxies to check")
    results = proxies_service.check_many(targets, payload.timeout_sec,
                                         budget_sec=payload.budget_sec)
    timed_out = sum(1 for item in results if item.get("status") == "timeout")
    log_event("proxies.checked", count=len(results), timed_out=timed_out)
    return {"items": results, "timed_out": timed_out,
            **proxies_service.summary()}


@router.post("/proxies/build")
async def build_pool(limit: int = Query(1200, ge=50, le=5000)) -> dict:
    result = await proxies_service.build_pool(limit)
    log_event("proxies.pool_built",
              **{k: v for k, v in result.items() if k != "errors"})
    return result


@router.post("/proxies/reload")
def reload_proxies() -> dict:
    return proxies_service.reload_from_disk()


# ============================== MAIL ==============================

@router.post("/mail/test", response_model=MailTestResult)
def mail_test(payload: MailTestRequest) -> MailTestResult:
    result = mail_service.smoke_test(payload.proxy)
    log_event("mail.tested", ok=result["ok"], address=result["address"])
    return MailTestResult(**result)


# ============================== TELEGRAM ==============================

@router.post("/telegram/test", response_model=TelegramTestResult)
def telegram_test(payload: TelegramTestRequest) -> TelegramTestResult:
    from reghub.telegram import tg_send

    cfg = load_config()
    if not cfg.telegram.bot_token or not cfg.telegram.owner_id:
        return TelegramTestResult(ok=False, error="bot token or owner id is empty")
    text = payload.text.strip() or "✅ reghub test message"
    try:
        tg_send(cfg.telegram.owner_id, text)
    except Exception as exc:
        return TelegramTestResult(ok=False,
                                  error=f"{type(exc).__name__}: {str(exc)[:160]}")
    sent = 1
    if cfg.telegram.group_chat_id:
        try:
            tg_send(cfg.telegram.group_chat_id, text)
            sent = 2
        except Exception:
            pass
    log_event("telegram.tested", sent=sent)
    return TelegramTestResult(ok=True, sent_count=sent)


# ============================== SETTINGS ==============================

@router.get("/settings")
def get_settings() -> dict:
    return providers_service.settings_snapshot()


@router.put("/settings")
def put_settings(payload: SettingsUpdate) -> dict:
    try:
        cfg = apply_update(payload.config)
    except Exception as exc:
        raise HTTPException(400, f"invalid configuration: {exc}")
    # Row templates take effect for the next run without an API restart.
    runtime_service.apply(cfg)
    log_event("settings.updated")
    return {"config": public_config(cfg),
            "providers": providers_service.list_providers()}


@router.post("/settings/reset")
def reset_settings() -> dict:
    cfg = reset_local()
    runtime_service.apply(cfg)
    log_event("settings.reset")
    return {"config": public_config(cfg),
            "providers": providers_service.list_providers()}


def _worker_alive() -> bool:
    info = db.get_worker_state() or {}
    heartbeat = info.get("heartbeat") or 0
    return bool(heartbeat) and (time.time() - heartbeat) < WORKER_ALIVE_SECONDS


def spawn_worker() -> dict:
    """Start the worker process unless one is already heartbeating.

    Queueing a task calls this too: a queue row used to sit in `queued` forever
    when nobody had pressed "start worker", which reads as a broken console in
    the UI.  The worker's own stdout goes to a file, because a crash on startup
    was previously swallowed by DEVNULL.
    """
    with _SPAWN_LOCK:
        if _worker_alive():
            return {"started": False, "reason": "worker already alive"}
        log_dir = BACKEND_DIR / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        sink = open(log_dir / "worker.out.log", "ab", buffering=0)
        try:
            subprocess.Popen(
                [sys.executable, "-m", "backend.app.worker.runner"],
                cwd=str(ROOT), stdout=sink, stderr=subprocess.STDOUT,
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
        finally:
            sink.close()
        log_event("worker.spawned")
        return {"started": True}


# ============================== WORKER ==============================

@router.get("/worker")
def worker_state() -> dict:
    info = db.get_worker_state() or {}
    heartbeat = info.get("heartbeat") or 0
    return {**info, "alive": _worker_alive(),
            "heartbeat_age": round(time.time() - heartbeat, 1) if heartbeat else None}


@router.post("/worker/start")
def start_worker() -> dict:
    return spawn_worker()


# ============================== SYSTEM ==============================

@router.get("/system", response_model=SystemOut)
def system_info() -> SystemOut:
    return SystemOut(**system_service.snapshot())


@router.get("/system/logs")
def system_logs(limit: int = Query(200, ge=1, le=2000)) -> dict:
    items = system_service.tail_log(limit)
    return {"items": items, "total": len(items)}


@router.get("/system/env")
def env_info() -> dict:
    return {
        "interpreter": system_service.interpreter(),
        "root": str(ROOT),
        "db": str(db.DB_PATH) if hasattr(db, "DB_PATH") else "",
    }
