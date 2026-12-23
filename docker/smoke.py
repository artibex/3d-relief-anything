"""Smoke test of a running server: the whole way from upload to download.

Usage: ``python3 docker/smoke.py http://127.0.0.1:8000/ examples/logo.svg
[photo-ai]``. With ``photo-ai`` the server must cut out the subject of a drawn
photo; without it the feature must be reported missing and refused.
Standard library only; prints one "SMOKE-OK:" line per passed step.
"""
from __future__ import annotations

import io  # downloaded archive
import json  # API bodies
import struct  # header of the 3D surface
import sys  # arguments and exit status
import time  # waiting
import urllib.error  # refused requests
import urllib.request  # HTTP
import uuid  # multipart boundary
import zipfile  # archive check
from pathlib import Path  # test image

from smoke_photo import vase_photo  # the test photo, next to this file

START_TIMEOUT_S = 60  # server start
BUILD_TIMEOUT_S = 900  # real engine on a small runner
SUBJECT_TIMEOUT_S = 600  # one model run on a small runner
VARIANTS = ("two", "swap", "parts")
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


def check_without_ai(base: str, uploaded: dict) -> None:
    """The standard image: the feature is absent and every way to it is closed.

    Args:
        base: Server address.
        uploaded: Answer of the upload.

    Returns:
        Nothing.
    """
    config = json.loads(call(base, "api/config")[1])
    expect(config.get("photo_ai") is False, "photo AI reported missing", config)
    # The route that would start the model is the first door.
    path = f"api/uploads/{uploaded['id']}"
    answer = call(base, f"{path}/subject", b"")
    expect(is_refused(answer, "ai_unavailable"), "cut-out refused", answer)
    # Asking the analysis for the subject is refused in the same words.
    answer = post_json(base, f"{path}/analysis", {"background": "subject"})
    expect(is_refused(answer, "ai_unavailable"), "background subject refused", answer)
    # A job must not sneak past with the same wish.
    relief = {"palette": uploaded["analysis"]["palette"], "background": "subject"}
    answer = post_json(
        base, "api/jobs", {"upload_id": uploaded["id"], "request": relief}
    )
    expect(is_refused(answer, "ai_unavailable"), "subject job refused", answer)


def cut_out(base: str, upload_id: str) -> dict:
    """Ask for the subject of an upload and wait for the model.

    Args:
        base: Server address.
        upload_id: Stored photo.

    Returns:
        Final status of the cut-out.
    """
    path = f"api/uploads/{upload_id}/subject"
    status, answer = call(base, path, b"")
    expect(status == 202, "cut-out queued", answer)
    # The first answer is the queued state.
    record = json.loads(answer)
    deadline = time.monotonic() + SUBJECT_TIMEOUT_S
    while record["state"] in ACTIVE_STATES and time.monotonic() < deadline:
        time.sleep(1)
        # Poll until the model run has ended.
        record = json.loads(call(base, path)[1])
    return record


def plate_size(surface: bytes) -> list[float]:
    """Read the plate size from the header of a 3D surface.

    Args:
        surface: Answer of the surface route.

    Returns:
        [width, height] in mm.
    """
    length = struct.unpack_from("<I", surface, 4)[0]
    return json.loads(surface[8 : 8 + length])["size_mm"]


def check_subject(base: str) -> None:
    """The photo AI image: cut out a drawn photo and build it.

    Args:
        base: Server address.

    Returns:
        Nothing.
    """
    config = json.loads(call(base, "api/config")[1])
    expect(config.get("photo_ai") is True, "photo AI reported", config)
    # A photo with a busy background; the engine alone cannot free it.
    status, answer = upload(base, "vase.png", vase_photo())
    expect(status == 201, "photo upload", answer)
    path = f"api/uploads/{json.loads(answer)['id']}"
    # The time goes into the log of the CI run.
    started = time.monotonic()
    record = cut_out(base, json.loads(answer)["id"])
    # A warning would mean that the original picture is used instead.
    seconds = f"{time.monotonic() - started:.0f} s"
    expect(
        record["state"] == "done" and not record["warnings"],
        f"subject cut out in {seconds}",
        record,
    )
    # Every later step asks for the cut-out by its name.
    status, answer = post_json(base, f"{path}/analysis", {"background": "subject"})
    analysis = json.loads(answer).get("analysis", {})
    # Removed background is the sign that the cut-out was read.
    expect(bool(analysis.get("background_removed")), "background removed", answer)
    # The palette of the cut-out drives the build.
    relief = {
        "palette": analysis["palette"],
        "long_sides_mm": [60],
        "background": "subject",
    }
    body = {"request": relief, "variant": "two"}
    status, surface = post_json(base, f"{path}/surface", body)
    expect(surface.startswith(b"RLS1"), "3D surface of the subject", surface)
    # The photo is wide, the vase is tall: so must the plate be.
    width, height = plate_size(surface)
    expect(height > width, "plate follows the subject", (width, height))
    # All three variants are built from the cut-out.
    job = build(base, path.rsplit("/", 1)[1], relief)
    expect(job["state"] == "done", "build of the subject finished", job)
    check_downloads(base, job)


def main(base: str, image: Path, photo_ai: bool) -> int:
    """Run all steps.

    Args:
        base: Server address ending in "/".
        image: Test image.
        photo_ai: Whether the server must offer the subject cut-out.

    Returns:
        0; a failed step exits before.
    """
    health = wait_for_health(base)
    expect(health.get("status") == "ok", "health", health)
    expect(health["engine"] and health["export"], "engine and export present", health)
    # The page is static and must load without the API.
    status, page = call(base, "")
    expect(status == 200 and b"Relief Anything" in page, "page")
    status, answer = upload(base, image.name, image.read_bytes())
    expect(status == 201, "upload", answer)
    # The palette of the analysis drives the rest.
    uploaded = json.loads(answer)
    relief = {"palette": uploaded["analysis"]["palette"], "long_sides_mm": [60]}
    for variant in VARIANTS:
        # A tiny plate keeps the run short on CI runners.
        body = {"request": relief, "variant": variant}
        path = f"api/uploads/{uploaded['id']}/preview"
        status, picture = post_json(base, path, body)
        expect(picture.startswith(b"\x89PNG"), f"preview {variant}", picture)
        # The live 3D view reads the same request from its own route.
        path = f"api/uploads/{uploaded['id']}/surface"
        status, surface = post_json(base, path, body)
        expect(surface.startswith(b"RLS1"), f"3D surface {variant}", surface)
    # All three variants are built in one job.
    job = build(base, uploaded["id"], relief)
    expect(job["state"] == "done", "build finished", job)
    check_downloads(base, job)
    status, answer = call(base, "api/uploads", b"x", {"Origin": "https://evil.test"})
    # Cross-site requests are part of the contract too.
    expect(status == 403, "foreign origin refused", answer)
    # What must follow depends on the image under test.
    if photo_ai:
        check_subject(base)
    else:
        # The logo upload serves as the target of the refused requests.
        check_without_ai(base, uploaded)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], Path(sys.argv[2]), sys.argv[3:] == ["photo-ai"]))
