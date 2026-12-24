"""Routes around an uploaded image: upload, analysis, preview, removal.

Usage: ``app.include_router(router)``; documented in docs/api.md.
"""
from __future__ import annotations

import gzip  # the surface compresses very well
from dataclasses import asdict, replace  # analysis as JSON, swapped background
from pathlib import Path  # stored image
from typing import Annotated  # parameter metadata

from fastapi import APIRouter, Query, Request, UploadFile  # routing
from fastapi.concurrency import run_in_threadpool  # file work off the loop
from fastapi.responses import Response  # PNG answer

# The build and the names it gives, then the parts of the web layer.
from relief_anything.build import load_backend
from relief_anything.contracts import AnalyzeOptions, ReliefError
from relief_anything.runtime.names import slug_of

# Refusals and the client key of the guard.
from relief_anything.web.errors import ApiError
from relief_anything.web.middleware import CLIENT_SCOPE_KEY

# Bodies and shared services.
from relief_anything.web.schemas import AnalysisIn, PreviewIn, ReliefRequestIn
from relief_anything.web.services import Services, services_of
from relief_anything.web.storage import read_json, write_json
from relief_anything.web.tasks import analyse_task, preview_task, surface_task

# Validation of the uploaded file.
from relief_anything.web.uploads import store_upload

router = APIRouter(prefix="/api/uploads")
RECORD_FILE = "upload.json"  # name of the upload for the downloads
GZIP_LEVEL = 1  # fast; the level map still shrinks by far more than 90 %


def client_of(request: Request) -> str:
    """Read the budget key the middleware stored. Args: request. Returns: key."""
    # Empty only without the middleware, which the application always installs.
    return request.scope.get(CLIENT_SCOPE_KEY, "")


def find_upload(services: Services, upload_id: str) -> tuple[Path, str]:
    """Locate a stored upload and mark it as used.

    Args:
        services: Running services.
        upload_id: Untrusted id.

    Returns:
        (image path, harmless image name).

    Raises:
        ApiError: not_found.
    """
    folder = services.storage.find("uploads", upload_id)
    record = read_json(folder / RECORD_FILE)
    images = sorted(folder.glob("image.*"))
    # A half-finished or emptied folder counts as unknown.
    if not record or not images:
        raise ApiError("not_found")
    services.storage.touch(folder)
    return images[0], record["name"]


def checked_request(services: Services, body: ReliefRequestIn):
    """Convert a request and verify its printer.

    Args:
        services: Running services.
        body: Validated input.

    Returns:
        The ReliefRequest.

    Raises:
        ReliefError: Unknown printer or a bed outside the limits.
    """
    request = body.to_contract()
    export = load_backend(services.backends.export)
    export.get_printer(request.printer_id, request.bed_mm)
    # Unknown printers fail here, not inside a worker.
    return request


def engine_input(services: Services, image: Path, choices):
    """Give the engine the stored cut-out when the subject was asked for.

    Args:
        services: Running services.
        image: Stored upload.
        choices: AnalyzeOptions or ReliefRequest.

    Returns:
        (image, choices, warnings) as the engine shall see them.

    Raises:
        ReliefError: ai_unavailable or subject_not_ready.
    """
    chosen, background, warnings = services.subjects.resolve(
        image.parent, image, choices.background
    )
    return chosen, replace(choices, background=background), warnings


async def _analyse(
    services: Services,
    image: Path,
    options: AnalyzeOptions,
    client: str,
    key: tuple | None = None,
) -> dict:
    """Run the analysis in a worker process.

    Args:
        services: Running services.
        image: Stored upload.
        options: Choices of the user.
        client: Budget key of the caller.
        key: Newer requests with this key replace waiting ones.

    Returns:
        The analysis as JSON data.
    """
    image, options, extra = engine_input(services, image, options)
    arguments = (services.backends, image, options)
    # Counts against the caller's share of the preview workers.
    result = await services.previews.run(analyse_task, arguments, key, client)
    analysis = asdict(result)
    # Says why the original is shown although the subject was asked for.
    analysis["warnings"] = [*analysis["warnings"], *extra]
    return analysis


@router.post("", status_code=201)
async def create_upload(
    request: Request,
    file: UploadFile,
    options: Annotated[AnalysisIn, Query()],
) -> dict:
    """Store an image and suggest its palette.

    Args:
        request: Current request.
        file: Multipart image.
        options: Analysis options as query parameters.

    Returns:
        {"id", "name", "analysis"}.
    """
    services = services_of(request)
    # A new upload has no cut-out yet, so nothing needs to be stored.
    if options.background == "subject":
        available = services.subjects.available()
        raise ReliefError("subject_not_ready" if available else "ai_unavailable")
    client = client_of(request)
    # A client above its share gives up old uploads first.
    await run_in_threadpool(services.ensure_space, client)
    # Every upload gets a folder under a random id.
    upload_id, folder = services.storage.create("uploads", client)
    try:
        # Other requests of the client must not remove an unfinished upload.
        with services.storage.held(folder):
            image = await run_in_threadpool(
                store_upload, file.file, folder, services.settings
            )
            analysis = await _analyse(services, image, options.to_contract(), client)
            name = slug_of(file.filename)
            # Only the harmless slug of the file name is kept.
            write_json(folder / RECORD_FILE, {"name": name})
    except BaseException:
        # A refused image must not stay on the disk.
        services.storage.remove(folder)
        raise
    return {"id": upload_id, "name": name, "analysis": analysis}


@router.post("/{upload_id}/analysis")
async def repeat_analysis(request: Request, upload_id: str, body: AnalysisIn) -> dict:
    """Suggest a palette again with other options.

    Args:
        request: Current request.
        upload_id: Stored upload.
        body: Options.

    Returns:
        {"analysis"}.
    """
    services = services_of(request)
    image, _ = find_upload(services, upload_id)
    key = (upload_id, "analysis")
    # Moving the colour slider replaces the waiting analysis.
    analysis = await _analyse(
        services, image, body.to_contract(), client_of(request), key
    )
    return {"analysis": analysis}


async def _draw(request: Request, upload_id: str, body: PreviewIn, task) -> bytes:
    """Run a picture task of one variant in a warm worker.

    Args:
        request: Current request.
        upload_id: Stored upload.
        body: Settings and variant.
        task: preview_task or surface_task.

    Returns:
        The bytes made by the task.
    """
    services = services_of(request)
    image, _ = find_upload(services, upload_id)
    relief = checked_request(services, body.request)
    # For the subject this is the stored cut-out; nothing is computed here.
    image, relief, _warnings = engine_input(services, image, relief)
    # Everything the spawned worker needs travels with the call.
    arguments = (services.backends, image, relief, body.variant)
    # A newer request of the same upload replaces a waiting one.
    key = (upload_id, task.__name__)
    return await services.previews.run(task, arguments, key, client_of(request))


@router.post("/{upload_id}/preview")
async def preview(request: Request, upload_id: str, body: PreviewIn) -> Response:
    """Draw the top view of one variant, for browsers without 3D.

    Args:
        request: Current request.
        upload_id: Stored upload.
        body: Settings and variant.

    Returns:
        PNG image.
    """
    picture = await _draw(request, upload_id, body, preview_task)
    return Response(picture, media_type="image/png")


@router.post("/{upload_id}/surface")
async def surface(request: Request, upload_id: str, body: PreviewIn) -> Response:
    """Deliver the height picture of one variant for the live 3D view.

    Args:
        request: Current request.
        upload_id: Stored upload.
        body: Settings and variant.

    Returns:
        Binary surface, gzip-compressed when the client accepts it.
    """
    content = await _draw(request, upload_id, body, surface_task)
    headers = {"Vary": "Accept-Encoding"}
    if "gzip" in request.headers.get("accept-encoding", ""):
        # Level maps are large but very repetitive.
        content = await run_in_threadpool(gzip.compress, content, GZIP_LEVEL)
        headers["Content-Encoding"] = "gzip"
    return Response(content, media_type="application/octet-stream", headers=headers)


@router.delete("/{upload_id}", status_code=204)
def delete_upload(request: Request, upload_id: str) -> None:
    """Remove an upload at once.

    Args:
        request: Current request.
        upload_id: Stored upload.

    Returns:
        Nothing.
    """
    services = services_of(request)
    folder = services.storage.find("uploads", upload_id)
    # A running model must not write into the removed folder.
    services.subjects.cancel(upload_id)
    services.storage.remove(folder)
