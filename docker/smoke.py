"""Smoke test of a running server: the whole way from upload to download.

Usage: ``python3 docker/smoke.py http://127.0.0.1:8000/ examples/logo.svg
[photo-ai]``. With ``photo-ai`` the server must cut out the subject of a drawn
photo; without it the feature must be reported missing and refused.
Standard library only; prints one "SMOKE-OK:" line per passed step.
"""
from __future__ import annotations

import json  # API bodies
import sys  # arguments and exit status
from pathlib import Path  # test image

# The client and the steps of the photo AI, next to this file.
from smoke_client import (
    build,
    call,
    check_downloads,
    expect,
    post_json,
    upload,
    wait_for_health,
)
from smoke_subject import check_subject, check_without_ai

VARIANTS = ("two", "swap", "parts")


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
