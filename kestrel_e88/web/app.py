from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from nicegui import ui

from kestrel_e88.config import Settings
from kestrel_e88.logging_config import configure_logging
from kestrel_e88.runtime import build_core, set_core
from kestrel_e88.web.api import router
from kestrel_e88.web.ui import index  # noqa: F401  # registers the NiceGUI page

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings.load()
    configure_logging(settings.log_level)
    core = build_core(settings)
    set_core(core)
    core.start()
    try:
        yield
    finally:
        core.stop()
        set_core(None)


def create_app() -> FastAPI:
    app = FastAPI(title="Kestrel E88", lifespan=lifespan)
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    ui.run_with(app, title="Kestrel E88", dark=True, show_welcome_message=False)
    return app


app = create_app()
