"""HTTP client of the smoke test: send requests, report steps, run one job.

Usage: imported by ``smoke.py`` and ``smoke_subject.py``. Standard library
only; prints one "SMOKE-OK:" line per passed step.
"""
from __future__ import annotations

import io  # downloaded archive
import json  # API bodies
import time  # waiting
import urllib.error  # refused requests
import urllib.request  # HTTP
import uuid  # multipart boundary
import zipfile  # archive check

START_TIMEOUT_S = 60  # server start
BUILD_TIMEOUT_S = 900  # real engine on a small runner
JSON_HEADERS = {"Content-Type": "application/json"}
ACTIVE_STATES = ("queued", "running")  # of jobs and cut-outs


def call(
    base: str,
    path: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    """Send one request.

    Args:
        base: Server address ending in "/".
        path: Relative path.
        body: POST data, None for GET.
        headers: Request headers.

    Returns:
        (status, body), also for refused requests.
    """
    request = urllib.request.Request(base + path, body, headers or {})  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=120) as answer:  # noqa: S310
            return answer.status, answer.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def expect(condition: bool, step: str, detail: object = "") -> None:
    """Report a step and stop at the first failure.

    Args:
        condition: Whether the step worked.
        step: What was checked.
        detail: Shown on failure.

    Returns:
        Nothing.

    Raises:
        SystemExit: The step failed.
    """
    if not condition:
        raise SystemExit(f"SMOKE-FAIL: {step}: {str(detail)[:500]}")
    print(f"SMOKE-OK: {step}", flush=True)


def wait_for_health(base: str) -> dict:
    """Wait until the server answers.

    Args:
        base: Server address.

    Returns:
        The health record, empty when it never came up.
    """
    deadline = time.monotonic() + START_TIMEOUT_S
    while time.monotonic() < deadline:
        try:
            # A server that is still starting refuses the connection.
            status, body = call(base, "api/health")
            if status == 200:
                return json.loads(body)
        except OSError:
            pass
        # Ask again shortly.
        time.sleep(0.5)
    return {}


def post_json(base: str, path: str, data: dict) -> tuple[int, bytes]:
    """Post one JSON body.

    Args:
        base: Server address.
        path: Relative path.
        data: Body as JSON data.

    Returns:
        (status, body).
    """
    return call(base, path, json.dumps(data).encode(), JSON_HEADERS)


def upload(base: str, name: str, content: bytes, query: str = "") -> tuple[int, bytes]:
    """Post an image as multipart form.

    Args:
        base: Server address.
        name: File name to send.
        content: File content.
        query: Analysis options as query string, with its "?".

    Returns:
        (status, body).
    """
    boundary = uuid.uuid4().hex
    head = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
        f"filename=\"{name}\"\r\n\r\n"
    )
    body = head.encode() + content + f"\r\n--{boundary}--\r\n".encode()
    # Body and header must name the same boundary.
    content_type = f"multipart/form-data; boundary={boundary}"
    return call(base, f"api/uploads{query}", body, {"Content-Type": content_type})


def build(base: str, upload_id: str, relief: dict) -> dict:
    """Run one job to its end.

    Args:
        base: Server address.
        upload_id: Stored image.
        relief: ReliefRequest as JSON data.

    Returns:
        Final job status.
    """
    status, answer = post_json(
        base, "api/jobs", {"upload_id": upload_id, "request": relief}
    )
    expect(status == 202, "job queued", answer)
    # The answer already describes the queued job.
    job = json.loads(answer)
    deadline = time.monotonic() + BUILD_TIMEOUT_S
    while job["state"] in ACTIVE_STATES and time.monotonic() < deadline:
        time.sleep(1)
        # Poll until the job leaves the queue and finishes.
        job = json.loads(call(base, f"api/jobs/{job['job_id']}")[1])
    return job


def check_downloads(base: str, job: dict) -> None:
    """Fetch every file and the archive.

    Args:
        base: Server address.
        job: Finished job.

    Returns:
        Nothing.
    """
    prefix = f"api/jobs/{job['job_id']}"
    for index, entry in enumerate(job["files"]):
        status, content = call(base, f"{prefix}/files/{index}")
        # The archive must list one entry per file.
        expect(
            status == 200 and len(content) == entry["size"] > 0,
            f"download {entry['name']}",
            status,
        )
    status, content = call(base, f"{prefix}/archive")
    names = zipfile.ZipFile(io.BytesIO(content)).namelist() if status == 200 else []
    expect(len(names) == len(job["files"]), "archive holds every file", names)


def is_refused(answer: tuple[int, bytes], code: str) -> bool:
    """Tell whether a request was refused with one error code.

    Args:
        answer: (status, body) of the request.
        code: Expected error code.

    Returns:
        True for an error answer with exactly this code.
    """
    status, body = answer
    return status >= 400 and f'"{code}"'.encode() in body
