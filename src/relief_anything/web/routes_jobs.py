"""Routes of build jobs: start, status, cancel and downloads.

Usage: ``app.include_router(router)``; documented in docs/api.md.
"""
from __future__ import annotations

from fastapi import APIRouter, Request  # routing
from fastapi.responses import FileResponse  # downloads

from relief_anything.contracts import VARIANTS
from relief_anything.web.errors import ApiError
from relief_anything.web.jobs import Job

# The 3D model route serves these files.
from relief_anything.web.model3d import viewer_path
from relief_anything.web.routes_uploads import checked_request, upload_image
from relief_anything.web.schemas import JobIn
from relief_anything.web.services import services_of

# Name of the archive the build writes.
from relief_anything.web.tasks import ARCHIVE_NAME

router = APIRouter(prefix="/api/jobs")
BINARY = "application/octet-stream"  # browsers save it, never run it


def _finished_job(request: Request, job_id: str) -> Job:
    """Get a job whose files can be downloaded.

    Args:
        request: Current request.
        job_id: Untrusted id.

    Returns:
        The finished job.

    Raises:
        ApiError: not_found or job_not_finished.
    """
    job = services_of(request).jobs.get(job_id)
    if job.state != "done":
        raise ApiError("job_not_finished")
    # Only complete results are downloadable.
    return job


@router.post("", status_code=202)
def create_job(request: Request, body: JobIn) -> dict:
    """Queue a build.

    Args:
        request: Current request.
        body: Upload id and settings.

    Returns:
        Job status.
    """
    services = services_of(request)
    image, name = upload_image(services, body.upload_id)
    relief = checked_request(services, body.request)
    # Refuse early, before anything is copied.
    services.jobs.check_capacity()
    services.ensure_space()
    job = services.jobs.submit(image, name, relief)
    return services.jobs.describe(job)


@router.get("/{job_id}")
def job_status(request: Request, job_id: str) -> dict:
    """Report state and progress.

    Args:
        request: Current request.
        job_id: Job id.

    Returns:
        Job status.
    """
    jobs = services_of(request).jobs
    return jobs.describe(jobs.get(job_id))


@router.post("/{job_id}/cancel")
def cancel_job(request: Request, job_id: str) -> dict:
    """Stop a job; its processes are ended before the answer.

    Args:
        request: Current request.
        job_id: Job id.

    Returns:
        Job status.
    """
    jobs = services_of(request).jobs
    return jobs.describe(jobs.cancel(job_id))


@router.delete("/{job_id}", status_code=204)
def delete_job(request: Request, job_id: str) -> None:
    """Cancel a job and remove its files.

    Args:
        request: Current request.
        job_id: Job id.

    Returns:
        Nothing.
    """
    services_of(request).jobs.delete(job_id)


@router.get("/{job_id}/files/{index}")
def download_file(request: Request, job_id: str, index: int) -> FileResponse:
    """Send one result file, chosen by its position in the list.

    Args:
        request: Current request.
        job_id: Job id.
        index: Position in "files".

    Returns:
        The file as attachment.
    """
    job = _finished_job(request, job_id)
    if not 0 <= index < len(job.files):
        raise ApiError("not_found")
    # The stored name comes from the server, never from the request.
    entry = job.files[index]
    path = job.folder / "out" / entry["file"]
    return FileResponse(path, filename=entry["name"], media_type=BINARY)


@router.get("/{job_id}/archive")
def download_archive(request: Request, job_id: str) -> FileResponse:
    """Send all files as one ZIP.

    Args:
        request: Current request.
        job_id: Job id.

    Returns:
        The archive as attachment.
    """
    job = _finished_job(request, job_id)
    return FileResponse(
        job.folder / ARCHIVE_NAME,
        filename=f"{job.slug}_all.zip",
        media_type="application/zip",
    )


@router.get("/{job_id}/model/{variant}")
def viewer_model(request: Request, job_id: str, variant: str) -> FileResponse:
    """Send the simplified mesh for the 3D view.

    Args:
        request: Current request.
        job_id: Job id.
        variant: Variant id.

    Returns:
        Binary model file.
    """
    job = _finished_job(request, job_id)
    # Only known ids become part of the file name.
    if variant not in VARIANTS or variant not in job.models:
        raise ApiError("not_found")
    return FileResponse(viewer_path(job.folder, variant), media_type=BINARY)
