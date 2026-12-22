"""Routes around an uploaded image: upload, analysis, preview, removal.

Usage: ``app.include_router(router)``; documented in docs/api.md.
"""
from __future__ import annotations

from dataclasses import asdict  # analysis as JSON
from pathlib import Path  # stored image
from typing import Annotated  # parameter metadata

from fastapi import APIRouter, Query, Request, UploadFile  # routing
from fastapi.concurrency import run_in_threadpool  # file work off the loop
from fastapi.responses import Response  # PNG answer

from relief_anything.build import load_backend
from relief_anything.contracts import AnalyzeOptions
from relief_anything.web.errors import ApiError

# Bodies and shared services.
from relief_anything.web.schemas import AnalysisIn, PreviewIn, ReliefRequestIn
from relief_anything.web.services import Services, services_of
from relief_anything.web.storage import read_json, write_json
from relief_anything.web.tasks import analyse_task, preview_task

# Validation of the uploaded file.
from relief_anything.web.uploads import slug_of, store_upload

router = APIRouter(prefix="/api/uploads")
RECORD_FILE = "upload.json"  # name of the upload for the downloads


def upload_image(services: Services, upload_id: str) -> tuple[Path, str]:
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
        ReliefError: Unknown printer or missing bed size.
    """
    request = body.to_contract()
    export = load_backend(services.backends.export)
    export.get_printer(request.printer_id, request.bed_mm)
    # Unknown printers fail here, not inside a worker.
    return request


async def _analyse(services: Services, image: Path, options: AnalyzeOptions) -> dict:
    """Run the analysis in a worker process.

    Args:
        services: Running services.
        image: Stored upload.
        options: Choices of the user.

    Returns:
        The analysis as JSON data.
    """
    arguments = (services.backends, image, options)
    return asdict(await services.quick.run(analyse_task, arguments))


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
    await run_in_threadpool(services.ensure_space)
    upload_id, folder = services.storage.create("uploads")
    try:
        image = await run_in_threadpool(
            store_upload, file.file, folder, services.settings
        )
        analysis = await _analyse(services, image, options.to_contract())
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
    image, _ = upload_image(services, upload_id)
    return {"analysis": await _analyse(services, image, body.to_contract())}


@router.post("/{upload_id}/preview")
async def preview(request: Request, upload_id: str, body: PreviewIn) -> Response:
    """Draw the top view of one variant.

    Args:
        request: Current request.
        upload_id: Stored upload.
        body: Settings and variant.

    Returns:
        PNG image.
    """
    services = services_of(request)
    image, _ = upload_image(services, upload_id)
    relief = checked_request(services, body.request)
    # Previews run in their own limited processes.
    arguments = (services.backends, image, relief, body.variant)
    picture = await services.quick.run(preview_task, arguments)
    return Response(picture, media_type="image/png")


@router.delete("/{upload_id}", status_code=204)
def delete_upload(request: Request, upload_id: str) -> None:
    """Remove an upload at once.

    Args:
        request: Current request.
        upload_id: Stored upload.

    Returns:
        Nothing.
    """
    storage = services_of(request).storage
    storage.remove(storage.find("uploads", upload_id))
