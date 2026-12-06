# language: Python, file: backend/app/main.py
"""FastAPI entry point: `uvicorn backend.app.main:app --port 8000`.

The worker is a separate process.  This app only queues work and reads state,
so a crashed worker never takes the UI down with it.
"""

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .api import auth, deps
from .api.routes import public, router
from .core import db
from .core.config import load_config
from .core.logging import log_event
from .paths import FRONTEND_DIST, anchor_cwd
from .services import providers as providers_service
from .services import bot as bot_service
from .services import proxy_pool, runtime as runtime_service


async def start_proxy_scheduler(app: FastAPI) -> None:
    """Seed the pool from local stores, then start the background scheduler.

    Named at module scope so tests can replace it with a no-op and keep the
    suite off the network.
    """
    try:
        await proxy_pool.bootstrap(load_config())
    except Exception as exc:  # noqa: BLE001 - a bad pool must not kill the app
        log_event("proxy.bootstrap_error",
                  error=f"{type(exc).__name__}: {str(exc)[:200]}")
    scheduler = proxy_pool.ProxyScheduler()
    await scheduler.start()
    app.state.proxy_scheduler = scheduler


async def stop_proxy_scheduler(app: FastAPI) -> None:
    scheduler = getattr(app.state, "proxy_scheduler", None)
    if scheduler is not None:
        await scheduler.stop()
        app.state.proxy_scheduler = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    anchor_cwd()
    db.init_db()
    app.state.signing_key = auth.initialize()
    seeded = providers_service.seed_providers()
    stale = db.recover_stale_tasks()
    runtime_service.apply(load_config())
    await start_proxy_scheduler(app)
    # The Telegram control plane is optional: no token / no owner -> no bot,
    # and the panel still starts.  A crashed poll thread must not take the
    # API down either, which is why it is a daemon thread, not a task here.
    bot = bot_service.start_bot()
    log_event("app.start", stale_tasks=stale, providers=seeded)
    try:
        yield
    finally:
        await stop_proxy_scheduler(app)
        bot_service.stop_bot(bot)
        log_event("app.stop")


def create_app() -> FastAPI:
    # Read at construction, before lifespan: the schema routes are registered
    # by FastAPI itself and cannot be added later.
    expose_docs = load_config().security.expose_docs
    app = FastAPI(
        title="reghub API",
        version="2.0.0",
        description="Local API for the reghub dashboard.",
        lifespan=lifespan,
        docs_url="/docs" if expose_docs else None,
        redoc_url="/redoc" if expose_docs else None,
        openapi_url="/openapi.json" if expose_docs else None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173", "http://127.0.0.1:5173",
            "http://localhost:4173", "http://127.0.0.1:4173",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(public)
    app.include_router(auth.router)
    app.include_router(router, dependencies=[Depends(deps.get_current_user)])

    @app.get("/")
    def index() -> dict:
        return {"name": app.title, "docs": "/docs", "api": "/api"}

    # The production bundle is served here so the Telegram Mini App (which
    # opens /miniapp over HTTPS) works without a second web server.  In dev
    # there is no dist: Vite keeps serving the panel on :5173.  The SPA is a
    # single index.html, so unknown paths fall back to it instead of 404.
    if FRONTEND_DIST.is_dir():
        class SPAFiles(StaticFiles):
            def lookup_path(self, path: str):
                resolved, stat = super().lookup_path(path)
                if stat is not None:
                    return resolved, stat
                if path.startswith(("api/", "docs", "openapi.json")):
                    return resolved, None
                return super().lookup_path("index.html")

        app.mount("/", SPAFiles(directory=FRONTEND_DIST, html=True,
                                check_dir=False), name="frontend")

    return app


app = create_app()
