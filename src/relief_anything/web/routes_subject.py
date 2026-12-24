"""Routes of the subject cut-out: start, status and cancel.

Usage: ``app.include_router(router)``; documented in docs/api.md. The result is
used by sending ``background="subject"`` to the other routes of the upload.
"""
from __future__ import annotations

from fastapi import APIRouter, Request  # routing

from relief_anything.web.errors import ApiError
from relief_anything.web.routes_uploads import client_of, find_upload
from relief_anything.web.services import services_of

# One cut-out per upload, so it is a sub resource of the upload.
router = APIRouter(prefix="/api/uploads/{upload_id}/subject")


@router.post("", status_code=202)
def start_subject(request: Request, upload_id: str) -> dict:
    """Cut out the subject; a finished cut-out is not computed again.

    Args:
        request: Current request.
        upload_id: Stored upload.

    Returns:
        Status of the cut-out.

    Raises:
        ApiError: ai_unavailable, not_found, queue_full or storage_full.
    """
    services = services_of(request)
    if not services.subjects.available():
        raise ApiError("ai_unavailable")
    # Unknown ids are refused before anything is queued.
    image, _ = find_upload(services, upload_id)
    # The cut-out is one more file in the data folder; its upload has to stay.
    with services.storage.held(image.parent):
        services.ensure_space(client_of(request))
        return services.subjects.request(upload_id, image.parent, image)


@router.get("")
def subject_status(request: Request, upload_id: str) -> dict:
    """Report state and progress for polling.

    Args:
        request: Current request.
        upload_id: Stored upload.

    Returns:
        Status of the cut-out.
    """
    services = services_of(request)
    folder = services.storage.find("uploads", upload_id)
    return services.subjects.status(upload_id, folder)


@router.post("/cancel")
def cancel_subject(request: Request, upload_id: str) -> dict:
    """Stop the model run; its process has ended before the answer.

    Args:
        request: Current request.
        upload_id: Stored upload.

    Returns:
        Status of the cut-out.
    """
    services = services_of(request)
    folder = services.storage.find("uploads", upload_id)
    services.subjects.cancel(upload_id)
    # The answer is the state after the process has ended.
    return services.subjects.status(upload_id, folder)
