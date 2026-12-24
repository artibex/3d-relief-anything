"""Error answers of the API: stable codes, never paths or internal texts.

Usage: ``raise ApiError("queue_full")``. The body is always
``{"error": {"code": "...", "field": "..."}}``; the user interface translates it.
"""
from __future__ import annotations

from starlette.exceptions import HTTPException  # passes FastAPI's body parser
from starlette.responses import JSONResponse  # answer format

# HTTP status of every code; unknown codes of the engine count as bad input.
STATUS_BY_CODE = {
    "not_found": 404,
    "forbidden_origin": 403,
    "unknown_host": 421,  # a name this server was not told about
    "job_not_finished": 409,
    "superseded": 409,  # a newer preview request replaced this one
    "subject_not_ready": 409,  # the cut-out must be requested first
    "ai_unavailable": 503,  # no model in this installation
    "file_too_large": 413,
    "too_many_pixels": 413,
    "unsupported_type": 415,
    "rate_limited": 429,
    "internal_error": 500,
    "worker_crashed": 500,
    "busy": 503,
    "queue_full": 503,
    "engine_unavailable": 503,
    "storage_full": 507,
}
DEFAULT_STATUS = 422  # the request was understood but cannot be done


class ApiError(HTTPException):
    """An expected failure with its translation code."""

    def __init__(
        self, code: str, field: str | None = None, retry_after: int | None = None
    ) -> None:
        """Remember what to answer.

        Args:
            code: Stable snake_case code.
            field: Input field that is wrong, if any.
            retry_after: Seconds after which a retry makes sense.

        Returns:
            Nothing.
        """
        status = STATUS_BY_CODE.get(code, DEFAULT_STATUS)
        headers = {"Retry-After": str(retry_after)} if retry_after else None
        super().__init__(status_code=status, detail=code, headers=headers)
        # Read again by the exception handler.
        self.code = code
        self.field = field


def error_response(
    code: str,
    status: int | None = None,
    field: str | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Build the JSON answer of a failure.

    Args:
        code: Stable code.
        status: HTTP status, default from the code.
        field: Wrong input field, if any.
        headers: Extra response headers.

    Returns:
        The response.
    """
    status = status or STATUS_BY_CODE.get(code, DEFAULT_STATUS)
    body = {"code": code}
    if field:
        # Only invalid input names a field.
        body["field"] = field
    return JSONResponse({"error": body}, status_code=status, headers=headers)
