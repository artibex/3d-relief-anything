"""Smoke test of a running server: the whole way from upload to download.

Usage: ``python3 docker/smoke.py http://127.0.0.1:8000/ examples/logo.svg``.
Standard library only; prints one "SMOKE-OK:" line per passed step.
"""
from __future__ import annotations

import io  # downloaded archive
import json  # API bodies
import sys  # arguments and exit status
import time  # waiting
import urllib.error  # refused requests
import urllib.request  # HTTP
import uuid  # multipart boundary
import zipfile  # archive check
from pathlib import Path  # test image

START_TIMEOUT_S = 60  # server start
BUILD_TIMEOUT_S = 900  # real engine on a small runner
VARIANTS = ("two", "swap", "parts")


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


def upload(base: str, image: Path) -> tuple[int, bytes]:
    """Post an image as multipart form.

    Args:
        base: Server address.
        image: File to send.

    Returns:
        (status, body).
    """
    boundary = uuid.uuid4().hex
    head = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
        f"filename=\"{image.name}\"\r\n\r\n"
    )
    body = head.encode() + image.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    # Body and header must name the same boundary.
    content_type = f"multipart/form-data; boundary={boundary}"
    return call(base, "api/uploads", body, {"Content-Type": content_type})


def build(base: str, upload_id: str, relief: dict) -> dict:
    """Run one job to its end.

    Args:
        base: Server address.
        upload_id: Stored image.
        relief: ReliefRequest as JSON data.

    Returns:
        Final job status.
    """
    body = json.dumps({"upload_id": upload_id, "request": relief}).encode()
    status, answer = call(base, "api/jobs", body, {"Content-Type": "application/json"})
    expect(status == 202, "job queued", answer)
    # The answer already describes the queued job.
    job = json.loads(answer)
    deadline = time.monotonic() + BUILD_TIMEOUT_S
    while job["state"] in ("queued", "running") and time.monotonic() < deadline:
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


def main(base: str, image: Path) -> int:
    """Run all steps.

    Args:
        base: Server address ending in "/".
        image: Test image.

    Returns:
        0; a failed step exits before.
    """
    health = wait_for_health(base)
    expect(health.get("status") == "ok", "health", health)
    expect(health["engine"] and health["export"], "engine and export present", health)
    # The page is static and must load without the API.
    status, page = call(base, "")
    expect(status == 200 and b"Relief Anything" in page, "page")
    status, answer = upload(base, image)
    expect(status == 201, "upload", answer)
    # The palette of the analysis drives the rest.
    uploaded = json.loads(answer)
    relief = {"palette": uploaded["analysis"]["palette"], "long_sides_mm": [60]}
    for variant in VARIANTS:
        body = json.dumps({"request": relief, "variant": variant}).encode()
        # A tiny plate keeps the run short on CI runners.
        headers = {"Content-Type": "application/json"}
        path = f"api/uploads/{uploaded['id']}/preview"
        status, picture = call(base, path, body, headers)
        expect(picture.startswith(b"\x89PNG"), f"preview {variant}", picture)
        # The live 3D view reads the same request from its own route.
        path = f"api/uploads/{uploaded['id']}/surface"
        status, surface = call(base, path, body, headers)
        expect(surface.startswith(b"RLS1"), f"3D surface {variant}", surface)
    # All three variants are built in one job.
    job = build(base, uploaded["id"], relief)
    expect(job["state"] == "done", "build finished", job)
    check_downloads(base, job)
    status, answer = call(base, "api/uploads", b"x", {"Origin": "https://evil.test"})
    # Cross-site requests are part of the contract too.
    expect(status == 403, "foreign origin refused", answer)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], Path(sys.argv[2])))
