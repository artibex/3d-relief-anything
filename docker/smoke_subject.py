"""Smoke test of the subject cut-out: present in the photo AI image only.

Usage: imported by ``smoke.py``; ``check_subject`` for the image with the
model, ``check_without_ai`` for the standard image.
"""
from __future__ import annotations

import json  # API bodies
import struct  # header of the 3D surface
import time  # waiting

from smoke_client import (
    ACTIVE_STATES,
    build,
    call,
    check_downloads,
    expect,
    is_refused,
    post_json,
    upload,
)
from smoke_photo import vase_photo  # the test photo, next to this file

SUBJECT_TIMEOUT_S = 600  # one model run on a small runner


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
