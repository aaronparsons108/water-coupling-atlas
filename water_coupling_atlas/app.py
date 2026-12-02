"""The FastAPI application.

The JSON API lives under /api; the browser app is static files served from
water_coupling_atlas/static. Interactive API docs are at /api/docs.

One USGS client is shared by every request, so the hourly request budget and a rate-limit
stop apply to the whole server, as they do at USGS.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api import discover, parameters, studies, variables
from .data.cache import DailyCache
from .settings import Settings
from .settings import settings as default_settings
from .studies.jobs import Builder, JobManager
from .studies.store import StudyNotFound, StudyStore
from .usgs.client import RateLimited, UsgsError, UsgsUnavailable, WaterDataClient
from .usgs.locations import LocationStore
from .usgs.series import SeriesCatalog

# The browser keeps the app's files but asks the server before each use; an unchanged
# file costs a 304. Without this, Chrome reuses cached scripts on its own schedule, so
# after an update the page could run yesterday's JavaScript against today's API.
REVALIDATE = {"Cache-Control": "no-cache"}


class AppFiles(StaticFiles):
    """The static files, always revalidated (see REVALIDATE)."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(REVALIDATE)
        return response


def create_app(
    settings: Settings | None = None, *, usgs_client: WaterDataClient | None = None
) -> FastAPI:
    """Build the app. ``usgs_client`` lets tests swap in a client with a fake transport."""
    settings = settings or default_settings
    client = usgs_client or WaterDataClient(api_key=settings.usgs_api_key)
    cache = settings.data_dir / "cache"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        app.state.jobs.shutdown()
        client.close()

    app = FastAPI(
        title="Water Coupling Atlas",
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.usgs = client
    app.state.series = SeriesCatalog(client, cache / "series-metadata")
    app.state.locations = LocationStore(client, cache / "locations.parquet")
    app.state.daily = DailyCache(cache / "daily")
    app.state.store = StudyStore(settings.data_dir / "studies")
    app.state.jobs = JobManager(
        Builder(
            app.state.store,
            app.state.series,
            app.state.locations,
            app.state.daily,
            client,
            workers=settings.build_workers,
        )
    )
    app.add_middleware(GZipMiddleware, minimum_size=2048)

    @app.exception_handler(RateLimited)
    def rate_limited(request: Request, exc: RateLimited) -> JSONResponse:
        return JSONResponse(
            status_code=429,
            content={"detail": str(exc), "resume_at": exc.resume_at.isoformat()},
            headers={"Retry-After": str(int(exc.retry_after_seconds) + 1)},
        )

    @app.exception_handler(UsgsUnavailable)
    def unavailable(request: Request, exc: UsgsUnavailable) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(StudyNotFound)
    def study_not_found(request: Request, exc: StudyNotFound) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": f"No study {exc.args[0]!r}."})

    @app.exception_handler(UsgsError)  # includes PageFull
    def usgs_error(request: Request, exc: UsgsError) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @app.get("/api/health", tags=["system"])
    def health() -> dict:
        """Liveness check, also used by the front end to show the server version."""
        return {
            "status": "ok",
            "version": __version__,
            "usgs_api_key": settings.usgs_api_key is not None,
            "usgs_requests": client.stats.requests,
        }

    app.include_router(parameters.router)
    app.include_router(discover.router)
    app.include_router(variables.router)
    app.include_router(studies.router)
    app.mount("/static", AppFiles(directory=settings.static_dir), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(settings.static_dir / "index.html", headers=REVALIDATE)

    return app
