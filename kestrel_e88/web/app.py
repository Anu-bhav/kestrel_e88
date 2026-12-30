from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from nicegui import ui

from kestrel_e88.config import Settings
from kestrel_e88.logging_config import configure_logging
from kestrel_e88.runtime import build_core
from kestrel_e88.web.api import router
from kestrel_e88.web.security import SecurityMiddleware
from kestrel_e88.web.ui import register_ui

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Only reuse settings explicitly bound at create_app() time. Otherwise
    # reload from the environment on every startup so separate runs (and
    # tests with different env vars) never inherit a previous run's paths.
    override = getattr(app.state, "settings_override", None)
    settings = override if override is not None else Settings.load()
    configure_logging(settings.log_level)
    core = build_core(settings)
    app.state.settings = settings
    app.state.core = core
    try:
        core.start()
        yield
    finally:
        core.stop()
        app.state.core = None
        app.state.settings = override


def create_app(settings: Settings | None = None, *, ui_enabled: bool = True) -> FastAPI:
    """Build a FastAPI application bound to its own ``AppState``.

    ``ui_enabled=False`` creates an API-only app. NiceGUI owns a process-wide
    singleton application, so a second UI-enabled app cannot be mounted once
    the first one has started serving; tests and headless tools that only need
    the HTTP/WebSocket API can disable it.
    """
    app = FastAPI(title="Kestrel E88", lifespan=lifespan)
    app.state.settings_override = settings
    app.state.settings = settings
    app.state.core = None
    app.add_middleware(
        SecurityMiddleware,
        settings_getter=lambda: getattr(app.state, "settings", None),
    )
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    if ui_enabled:
        register_ui(app)
        ui.run_with(app, title="Kestrel E88", dark=True, show_welcome_message=False)
    return app


app = create_app()
