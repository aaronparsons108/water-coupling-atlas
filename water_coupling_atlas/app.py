"""The FastAPI application.

The JSON API lives under /api; the browser app is static files served from
water_coupling_atlas/static. Interactive API docs are at /api/docs.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api import parameters
from .settings import Settings
from .settings import settings as default_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or default_settings
    app = FastAPI(
        title="Water Coupling Atlas",
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )

    @app.get("/api/health", tags=["system"])
    def health() -> dict:
        """Liveness check, also used by the front end to show the server version."""
        return {
            "status": "ok",
            "version": __version__,
            "usgs_api_key": settings.usgs_api_key is not None,
        }

    app.include_router(parameters.router)
    app.mount("/static", StaticFiles(directory=settings.static_dir), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(settings.static_dir / "index.html")

    return app
