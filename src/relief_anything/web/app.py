"""Application factory: routes, error answers, static page, housekeeping.

Usage: ``uvicorn.run(create_app())``; tests pass their own settings and backends.
"""
from __future__ import annotations

import asyncio  # periodic cleanup
import contextlib  # cancelled task at shutdown
import importlib.util  # is the engine installed?
import logging  # server log
from contextlib import asynccontextmanager  # start and stop
from dataclasses import asdict  # printers as JSON
from importlib.metadata import version  # own version
from pathlib import Path  # static folder

from fastapi import APIRouter, FastAPI, Request  # application
from fastapi.exceptions import RequestValidationError  # bad input
from fastapi.responses import FileResponse  # the page
from fastapi.staticfiles import StaticFiles  # scripts and styles
from starlette.exceptions import HTTPException  # 404 and friends

from relief_anything.build import Backends, load_backend
from relief_anything.contracts import LIMITS, ReliefError

# Settings come from the shared runtime, the routes and their parts from here.
from relief_anything.runtime.settings import Settings
from relief_anything.web import routes_jobs, routes_subject, routes_uploads
from relief_anything.web.errors import ApiError, error_response
from relief_anything.web.jobs import JobManager

# The guard around all routes and the shared state behind them.
from relief_anything.web.middleware import GuardMiddleware
from relief_anything.web.services import Services, services_of

# Data folder, cut-outs and preview workers.
from relief_anything.web.storage import Storage
from relief_anything.web.subjects import SubjectManager
from relief_anything.web.warm import PreviewPool

LOG = logging.getLogger("relief_anything")  # server log
STATIC_DIR = Path(__file__).parent / "static"  # page, scripts, styles
# Codes for errors raised by the framework itself.
CODE_BY_STATUS = {404: "not_found", 405: "invalid_request", 400: "invalid_request"}

meta_router = APIRouter()


def _is_installed(module_name: str) -> bool:
    """Tell whether a package can be found without importing it.

    Args:
        module_name: Full module name.

    Returns:
        True when it exists.
    """
    try:
        return importlib.util.find_spec(module_name) is not None
    except ModuleNotFoundError:
        return False


@meta_router.get("/api/health")
def health(request: Request) -> dict:
    """Liveness check.

    Args:
        request: Current request.

    Returns:
        Status, version and which packages are present.
    """
    backends = services_of(request).backends
    return {
        "status": "ok",
        "version": version("relief-anything"),
        "engine": _is_installed(backends.engine),
        "export": _is_installed(backends.export),
    }


@meta_router.get("/api/config")
def config(request: Request) -> dict:
    """Limits the page shows to the user.

    Args:
        request: Current request.

    Returns:
        Upload, pixel and storage limits, whether subjects can be cut out, and the
        range of every setting.
    """
    services = services_of(request)
    settings = services.settings
    return {
        "photo_ai": services.subjects.available(),
        "max_upload_mb": settings.max_upload_mb,
        "max_pixels": settings.max_pixels,
        "retention_hours": settings.retention_hours,
        "limits": dict(LIMITS),
    }


@meta_router.get("/api/printers")
def printers(request: Request) -> dict:
    """List the printers of the export package.

    Args:
        request: Current request.

    Returns:
        {"printers": [...]}.
    """
    export = load_backend(services_of(request).backends.export)
    return {"printers": [asdict(printer) for printer in export.list_printers()]}


@meta_router.get("/")
def index() -> FileResponse:
    """Serve the page.

    Returns:
        index.html.
    """
    return FileResponse(STATIC_DIR / "index.html")


def _register_errors(app: FastAPI) -> None:
    """Give every failure the same JSON shape.

    Args:
        app: Application.

    Returns:
        Nothing.
    """

    @app.exception_handler(HTTPException)
    async def on_http_error(_request: Request, error: HTTPException):
        """Answer ApiError and framework errors.

        Args:
            _request: Current request.
            error: The exception.

        Returns:
            JSON error.
        """
        if isinstance(error, ApiError):
            code, field = error.code, error.field
        else:
            code = CODE_BY_STATUS.get(error.status_code, "internal_error")
            # Framework errors carry no field.
            field = None
        return error_response(code, error.status_code, field, error.headers)

    @app.exception_handler(ReliefError)
    async def on_relief_error(request: Request, error: ReliefError):
        """Answer expected failures of engine, export and workers.

        Args:
            request: Current request.
            error: The exception; its detail only goes to the log.

        Returns:
            JSON error.
        """
        # The route name and the id; a path could carry a file name.
        step = getattr(request.scope.get("endpoint"), "__name__", "-")
        ids = request.path_params
        # Uploading has no id yet, so a dash stands in for it.
        item_id = ids.get("upload_id") or ids.get("job_id") or "-"
        LOG.warning("request refused in %s of %s: %s", step, item_id, error)
        return error_response(error.code)

    @app.exception_handler(RequestValidationError)
    async def on_invalid(_request: Request, error: RequestValidationError):
        """Name the first wrong field without echoing the input.

        Args:
            _request: Current request.
            error: Validation result.

        Returns:
            JSON error.
        """
        location = error.errors()[0].get("loc", ())
        field = ".".join(str(part) for part in location[1:])
        return error_response("invalid_request", field=field)


async def _clean_periodically(services: Services) -> None:
    """Run the cleanup now and then every few minutes.

    Args:
        services: Running services.

    Returns:
        Never; cancelled at shutdown.
    """
    while True:
        try:
            await asyncio.to_thread(services.cleanup)
        except Exception:  # a failed round must not end the housekeeping
            LOG.exception("cleanup failed")
        await asyncio.sleep(services.settings.cleanup_interval_s)


@asynccontextmanager
async def _lifespan(app: FastAPI):
    """Start queue and housekeeping, stop every process at the end.

    Args:
        app: Application.

    Returns:
        Context of the running application.
    """
    services: Services = app.state.services
    services.jobs.start()
    services.subjects.start()
    # Old uploads and results leave in the background.
    cleaner = asyncio.create_task(_clean_periodically(services))
    # Serve requests until the server stops.
    try:
        yield
    finally:
        cleaner.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            # The cancelled cleanup task ends quietly.
            await cleaner
        await asyncio.to_thread(services.jobs.shutdown)
        await asyncio.to_thread(services.subjects.shutdown)
        await asyncio.to_thread(services.quick.shutdown)


def create_app(
    settings: Settings | None = None, backends: Backends | None = None
) -> FastAPI:
    """Build the web application.

    Args:
        settings: Limits and paths, default from RELIEF_* variables.
        backends: Engine and export module names, default the real ones.

    Returns:
        ASGI application.
    """
    settings = settings or Settings.from_env()
    backends = backends or Backends()
    # No generated documentation pages: they would load scripts from a CDN.
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
    storage = Storage(settings.data_dir)
    app.state.services = Services(
        settings,
        backends,
        storage,
        JobManager(settings, storage, backends),
        PreviewPool(settings),
        SubjectManager(settings, backends),
    )
    app.add_middleware(GuardMiddleware, settings=settings)
    # Same JSON error shape for all routes.
    _register_errors(app)
    app.include_router(meta_router)
    app.include_router(routes_uploads.router)
    app.include_router(routes_jobs.router)
    # The optional cut-out has routes of its own.
    app.include_router(routes_subject.router)
    # Scripts, styles and the vendored library.
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app
