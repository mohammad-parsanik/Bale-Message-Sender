"""FastAPI application factory."""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .auth import bootstrap_admin
from .auth import router as auth_router
from .bale_settings import bootstrap_bale_settings
from .config import WebConfig, load_web_config
from .db import init_db
from .retention import start_retention_thread
from .routes.health import router as health_router
from .routes.lists import router as lists_router
from .routes.reports import router as reports_router
from .routes.runs import router as runs_router
from .routes.settings import router as settings_router
from .routes.settings import test_numbers_router
from .routes.uploads import router as uploads_router
from .worker import RunManager

FRONTEND_DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"


def create_app(config: WebConfig | None = None) -> FastAPI:
    config = config or load_web_config()
    config.upload_dir.mkdir(parents=True, exist_ok=True)
    config.log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # Explicit, independent of whether basicConfig was a no-op (e.g. under
    # pytest, which configures the root logger itself) — core.* logs must
    # always reach DbLogHandler at INFO level so run_events never misses one.
    logging.getLogger("bale_message_sender").setLevel(logging.INFO)

    session_factory = init_db(config)
    with session_factory() as session:
        bootstrap_admin(session, config)
        bootstrap_bale_settings(session, config)

    run_manager = RunManager(session_factory, config)
    start_retention_thread(session_factory, config)

    app = FastAPI(title="Bale Message Sender")
    app.add_middleware(
        SessionMiddleware,
        secret_key=config.session_secret,
        same_site="lax",
        https_only=config.cookie_secure,
    )

    @app.middleware("http")
    async def attach_db(request: Request, call_next):
        request.state.web_config = config
        request.state.session_factory = session_factory
        request.state.run_manager = run_manager
        request.state.db = session_factory()
        try:
            return await call_next(request)
        finally:
            request.state.db.close()

    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(settings_router)
    app.include_router(test_numbers_router)
    app.include_router(uploads_router)
    app.include_router(lists_router)
    app.include_router(runs_router)
    app.include_router(reports_router)

    if FRONTEND_DIST.is_dir():
        app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

        @app.get("/{full_path:path}")
        async def spa(full_path: str) -> FileResponse:
            candidate = FRONTEND_DIST / full_path
            if full_path and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(FRONTEND_DIST / "index.html")

    return app
