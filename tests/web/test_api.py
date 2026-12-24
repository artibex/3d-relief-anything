"""The API as a browser uses it: the normal flow and the life of the data.

The helpers here are shared with the other API tests.
"""
from __future__ import annotations

import io  # zip content
import os  # ages
import time  # restart and cleanup
import zipfile  # archive download

from fastapi.testclient import TestClient  # in-process HTTP
from PIL import Image  # preview checks

from relief_anything.runtime.settings import Settings
from relief_anything.web.app import create_app

# Application with the fakes, test pictures and waiting.
from .conftest import draw_logo, image_bytes, running_app, wait_until


def upload(client, content: bytes | None = None, name: str = "logo.png", **options):
    """Post an image.

    Args:
        client: Test client.
        content: File bytes, default the test logo.
        name: Claimed file name.
        options: Query parameters and headers.

    Returns:
        The response.
    """
    content = image_bytes(draw_logo()) if content is None else content
    return client.post(
        "/api/uploads",
        files={"file": (name, content, "application/octet-stream")},
        headers=options.pop("headers", {}),
        params=options,
    )


def relief_request(uploaded: dict, **changes) -> dict:
    """Request body from the suggested palette.

    Args:
        uploaded: Answer of the upload.
        changes: Fields to set.

    Returns:
        ReliefRequest as JSON data.
    """
    return {"palette": uploaded["analysis"]["palette"], **changes}


def start_job(client, **changes) -> dict:
    """Upload the logo and queue a build.

    Args:
        client: Test client.
        changes: Request fields.

    Returns:
        Job status.
    """
    uploaded = upload(client).json()
    body = {"upload_id": uploaded["id"], "request": relief_request(uploaded, **changes)}
    response = client.post("/api/jobs", json=body)
    # A refused job would make the rest meaningless.
    assert response.status_code == 202, response.text
    return response.json()


def finished(client, job_id: str) -> dict:
    """Wait for a job to leave the queue and finish.

    Args:
        client: Test client.
        job_id: Job id.

    Returns:
        Final status.
    """
    status = {}

    def done() -> bool:
        """Refresh the status and tell whether the job has ended."""
        status.update(client.get(f"/api/jobs/{job_id}").json())
        return status["state"] not in ("queued", "running")

    wait_until(done, 40)
    # The last status seen.
    return status


def error_code(response) -> str:
    """Read the code of an error answer."""
    return response.json()["error"]["code"]


def test_upload_preview_build_and_download(client):
    """The three steps of the page, seen from the server."""
    uploaded = upload(client, name="My Arms (v2).png").json()
    palette = uploaded["analysis"]["palette"]
    assert uploaded["name"] == "My_Arms_v2" and len(palette) >= 3
    # Preview of one variant.
    picture = client.post(
        f"/api/uploads/{uploaded['id']}/preview",
        json={"request": relief_request(uploaded), "variant": "swap"},
    )
    assert picture.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(picture.content)).getpixel((0, 0))[3] == 0
    again = client.post(
        f"/api/uploads/{uploaded['id']}/analysis", json={"max_colours": 2}
    )
    # Fewer colours on request.
    assert len(again.json()["analysis"]["palette"]) == 2
    body = {"upload_id": uploaded["id"], "request": relief_request(uploaded)}
    job = client.post("/api/jobs", json=body).json()
    status = finished(client, job["job_id"])
    # All three variants were built.
    assert status["state"] == "done" and status["progress"] == 1.0
    assert [f["variant"] for f in status["files"]][::2] == ["two", "swap", "parts"]
    first = client.get(f"/api/jobs/{job['job_id']}/files/0")
    # The download carries the image name.
    assert first.content and "My_Arms_v2_two_bambu_p2s.3mf" in (
        first.headers["content-disposition"]
    )
    archive = client.get(f"/api/jobs/{job['job_id']}/archive")
    names = zipfile.ZipFile(io.BytesIO(archive.content)).namelist()
    assert names == [entry["name"] for entry in status["files"]]
    # A removed job is gone for good.
    assert client.delete(f"/api/jobs/{job['job_id']}").status_code == 204
    assert client.get(f"/api/jobs/{job['job_id']}").status_code == 404


def test_analysis_options_arrive_as_query_text(client):
    """The page sends the options with the upload, as text."""
    response = upload(client, max_colours="2", mode="flat", background="auto")
    assert response.status_code == 201, response.text
    assert len(response.json()["analysis"]["palette"]) == 2
    # One colour cannot make a relief.
    assert error_code(upload(client, max_colours="1")) == "invalid_request"


def test_health_config_printers_and_headers(client):
    """Meta routes answer; no documentation pages; strict headers everywhere."""
    assert client.get("/api/health").json()["engine"] is True
    assert client.get("/api/config").json()["max_upload_mb"] == 20
    printers = client.get("/api/printers").json()["printers"]
    # Own bed size is always offered.
    assert printers[-1]["printer_id"] == "custom"
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
    page = client.get("/")
    # No inline script or style is allowed.
    policy = page.headers["content-security-policy"]
    assert "script-src 'self'" in policy and "unsafe" not in policy
    assert page.headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/health").headers["cache-control"] == "no-store"


def test_restart_keeps_results_and_fails_unfinished_jobs(tmp_path, monkeypatch):
    """After a restart finished files stay, running jobs are marked failed."""
    data = tmp_path / "data"
    with running_app(data) as client:
        done = start_job(client)
        # Complete one job before the restart.
        finished(client, done["job_id"])
    record = data / "jobs" / done["job_id"] / "job.json"
    stale = data / "jobs" / ("B" * 22)
    stale.mkdir()
    # A second record that looks like an interrupted build.
    copied = record.read_text().replace(done["job_id"], "B" * 22)
    (stale / "job.json").write_text(copied.replace('"done"', '"running"'))
    with running_app(data) as client:
        assert client.get(f"/api/jobs/{done['job_id']}/files/0").status_code == 200
        # It has no process any more.
        status = client.get(f"/api/jobs/{'B' * 22}").json()
        assert (status["state"], status["error"]) == ("failed", "server_restarted")


def test_cleanup_by_age_and_size(tmp_path):
    """Old data goes first, on start and when the folder grows too large."""
    data = tmp_path / "data"
    with running_app(data) as client:
        old_job = start_job(client)
        # Something old to remove.
        finished(client, old_job["job_id"])
    two_days_ago = time.time() - 48 * 3600
    for folder in [*(data / "jobs").iterdir(), *(data / "uploads").iterdir()]:
        os.utime(folder, (two_days_ago, two_days_ago))
    # The start of the server cleans up.
    with running_app(data) as client:
        wait_until(lambda: not list((data / "jobs").iterdir()), 10)
        assert client.get(f"/api/jobs/{old_job['job_id']}").status_code == 404
        kept = upload(client).json()["id"]
        # An older folder that alone exceeds the limit.
        filler = data / "uploads" / ("C" * 22)
        filler.mkdir()
        (filler / "big").write_bytes(bytes(2 * 1024 * 1024))
        # Past the minimum age that the size limit respects.
        an_hour_ago = time.time() - 3600
        os.utime(filler, (an_hour_ago, an_hour_ago))
    # Restart with a 1 MB budget.
    with running_app(data, data_max_mb=1) as client:
        wait_until(lambda: not filler.exists(), 10)
        assert (data / "uploads" / kept).is_dir()


def test_app_starts_without_engine_and_export(tmp_path):
    """Missing packages give a clear answer instead of a crash."""
    from relief_anything.build import Backends

    missing = Backends(engine="no_engine", export="no_export")
    settings = Settings(data_dir=tmp_path / "data")
    # The health route says what is missing.
    with TestClient(create_app(settings, missing)) as client:
        assert client.get("/api/health").json()["engine"] is False
        assert error_code(client.get("/api/printers")) == "engine_unavailable"
        assert error_code(upload(client)) == "engine_unavailable"
