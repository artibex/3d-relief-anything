"""The API as a browser uses it: the normal flow and everything that must fail."""
from __future__ import annotations

import io  # zip content
import os  # ages
import time  # restart and cleanup
import zipfile  # archive download
from concurrent.futures import ThreadPoolExecutor  # overlapping requests
from contextlib import contextmanager  # running application
from pathlib import Path  # data folder

import pytest  # fixtures
from fastapi.testclient import TestClient  # in-process HTTP
from PIL import Image  # preview checks

from relief_anything.web.app import create_app
from relief_anything.web.settings import Settings

from .conftest import (
    FAKES,
    draw_logo,
    image_bytes,
    is_alive,
    recorded_pids,
    wait_until,
)

# The fake puts this folder into its error texts.
SECRET = "/srv/secret"  # noqa: S105 - a path, no password


@contextmanager
def running_app(data_dir: Path, **limits):
    """Serve the application with the fakes.

    Args:
        data_dir: Data folder.
        limits: Settings fields.

    Returns:
        Context with a test client.
    """
    limits.setdefault("rate_per_minute", 10_000)
    settings = Settings(data_dir=data_dir, **limits)
    with TestClient(create_app(settings, FAKES)) as client:
        # Entering the context runs the lifespan.
        yield client


@pytest.fixture
def client(tmp_path):
    """Client of an application with default limits."""
    with running_app(tmp_path / "data") as test_client:
        yield test_client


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
    assert status["models"] == ["two", "swap", "parts"]
    assert [f["variant"] for f in status["files"]][::2] == ["two", "swap", "parts"]
    first = client.get(f"/api/jobs/{job['job_id']}/files/0")
    # The download carries the image name.
    assert first.content and "My_Arms_v2_two_bambu_p2s.3mf" in (
        first.headers["content-disposition"]
    )
    archive = client.get(f"/api/jobs/{job['job_id']}/archive")
    names = zipfile.ZipFile(io.BytesIO(archive.content)).namelist()
    assert names == [entry["name"] for entry in status["files"]]
    # The simplified mesh of one variant.
    model = client.get(f"/api/jobs/{job['job_id']}/model/swap")
    assert model.content.startswith(b"RLF1")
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


@pytest.mark.parametrize(
    "name", ["../../../etc/passwd", "..\\..\\evil.png", "a\x00b/.png", "<svg>.png"]
)
def test_malicious_file_names_never_reach_the_disk(tmp_path, name):
    """The stored file has a fixed name, the download prefix is harmless."""
    with running_app(tmp_path / "data") as client:
        response = upload(client, name=name)
        assert response.status_code == 201, response.text
        # Nothing but letters, digits and separators.
        assert response.json()["name"].replace("_", "").replace("-", "").isalnum()
        stored = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
        files = [p.name for p in stored if (tmp_path / p).is_file()]
        assert sorted(files) == ["image.png", "upload.json"]


@pytest.mark.parametrize(
    ("content", "code", "status"),
    [
        (b"GIF89a" + bytes(40), "unsupported_type", 415),
        (b"%PDF-1.7 pretend", "unsupported_type", 415),
        (b"<html><svg/></html>", "unsupported_type", 415),
        (b"\x89PNG\r\n\x1a\n broken", "invalid_image", 422),
        (b'<svg xmlns="http://www.w3.org/2000/svg"><g></svg>', "invalid_image", 422),
    ],
)
def test_wrong_types_are_refused(client, content, code, status):
    """The content decides, not the name or the claimed type."""
    response = upload(client, content, "picture.png")
    assert (response.status_code, error_code(response)) == (status, code)


def svg(inner: str, prolog: str = "") -> bytes:
    """Wrap markup into an SVG document."""
    head = (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" width="400" height="400">'
    )
    body = '<rect width="300" height="300" fill="#102080"/>'
    return f"{prolog}{head}{body}{inner}</svg>".encode()


@pytest.mark.parametrize(
    "content",
    [
        svg('<image href="/etc/hostname" width="9" height="9"/>'),
        svg('<image xlink:href="file:///data/uploads/x/image.png"/>'),
        svg('<image href="&#47;etc&#47;passwd"/>'),
        svg('<image href="data:image/svg+xml;base64,PHN2Zy8+"/>'),
        svg("<style>@import 'x.css';</style>"),
        svg('<rect style="fill:url(http://example.org/a#b)" width="1" height="1"/>'),
        svg("", '<!DOCTYPE svg [<!ENTITY a "aaaaaaaaaa">]>'),
    ],
)
def test_svg_that_reaches_outside_is_refused(client, content):
    """File references and entities never reach the renderer."""
    response = upload(client, content, "arms.svg")
    assert error_code(response) == "svg_external_reference"


def test_plain_svg_is_accepted_and_never_served_back(client):
    """SVG with internal references works; the original has no download route."""
    content = svg(
        '<defs><circle id="c" r="50" cx="200" cy="200" fill="#ffcc00"/></defs>'
        '<use href="#c"/>',
        '<?xml version="1.0" encoding="UTF-8"?>\n<!-- drawn by hand -->\n',
    )
    response = upload(client, content, "arms.svg")
    assert response.status_code == 201, response.text
    # Neither a route nor a path trick returns the original.
    base = f"/api/uploads/{response.json()['id']}"
    for path in (base, f"{base}/image.svg", "/static/../image.svg"):
        assert client.get(path).status_code in (404, 405)


def test_size_and_pixel_limits(tmp_path):
    """Both the bytes and the decoded size are bounded."""
    with running_app(tmp_path / "data", max_upload_mb=1, max_pixels=10_000) as client:
        big = upload(client, b"\x89PNG\r\n\x1a\n" + bytes(2 * 1024 * 1024))
        assert (big.status_code, error_code(big)) == (413, "file_too_large")
        # Few bytes, but too many pixels.
        wide = upload(client, image_bytes(Image.new("RGB", (200, 200))))
        assert error_code(wide) == "too_many_pixels"
        assert not list((tmp_path / "data" / "uploads").iterdir())
        huge_json = client.post("/api/jobs", content=b"x" * 100_000)
        # Settings bodies have a much smaller limit than uploads.
        assert error_code(huge_json) == "file_too_large"


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site", "Origin": "http://testserver"},
    ],
)
def test_foreign_pages_cannot_change_anything(client, headers):
    """Changing routes refuse requests that another page started."""
    response = upload(client, headers=headers)
    assert (response.status_code, error_code(response)) == (403, "forbidden_origin")
    cancel = client.post("/api/jobs/" + "A" * 22 + "/cancel", headers=headers)
    # Cancel is a changing route too.
    assert cancel.status_code == 403
    delete = client.delete("/api/uploads/" + "A" * 22, headers=headers)
    assert delete.status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://testserver"},
        {"Sec-Fetch-Site": "same-origin", "Origin": "https://proxy.example"},
    ],
)
def test_own_page_may_change(client, headers):
    """The own origin passes, also behind a proxy that renames the host."""
    assert upload(client, headers=headers).status_code == 201


def test_ids_and_fields_are_checked(client):
    """Unknown ids, traversal attempts and wrong values get clear codes."""
    for job_id in ("A" * 22, "..%2F..%2Fetc", "short"):
        assert error_code(client.get(f"/api/jobs/{job_id}")) == "not_found"
    uploaded = upload(client).json()
    # A value outside its range.
    body = {"upload_id": uploaded["id"], "request": relief_request(uploaded)}
    body["request"]["margin_mm"] = 500
    wrong = client.post("/api/jobs", json=body)
    assert wrong.json()["error"] == {
        "code": "invalid_request",
        "field": "request.margin_mm",
    }
    # Unknown printers are refused before queueing.
    body["request"] = relief_request(uploaded, printer_id="no_such_printer")
    assert error_code(client.post("/api/jobs", json=body)) == "unknown_printer"
    body["request"] = relief_request(uploaded, printer_id="custom")
    assert error_code(client.post("/api/jobs", json=body)) == "bed_required"


@pytest.mark.parametrize(
    ("fault", "code"),
    [
        ("error", "image_too_small"),
        ("bug", "internal_error"),
        ("crash", "worker_crashed"),
    ],
)
def test_failures_show_codes_without_paths(client, monkeypatch, fault, code):
    """A crashing or failing engine never takes the server or leaks a path."""
    uploaded = upload(client).json()
    monkeypatch.setenv("FAKE_ENGINE_FAULT", fault)
    failed_upload = upload(client)
    # Upload works first, the fault hits the next calls.
    body = {"upload_id": uploaded["id"], "request": relief_request(uploaded)}
    job = client.post("/api/jobs", json=body).json()
    status = finished(client, job["job_id"])
    assert error_code(failed_upload) == code and SECRET not in failed_upload.text
    # The job ends with the code of the failure.
    assert (status["state"], status["error"]) == ("failed", code)
    assert SECRET not in client.get(f"/api/jobs/{job['job_id']}").text
    assert client.get("/api/health").status_code == 200
    result = client.get(f"/api/jobs/{job['job_id']}/archive")
    # No files of a failed job.
    assert error_code(result) == "job_not_finished"


def test_cancel_ends_the_whole_process_tree(client, pid_dir, monkeypatch):
    """Cancel kills the build process and what it started."""
    uploaded = upload(client).json()
    monkeypatch.setenv("FAKE_ENGINE_FAULT", "tree")
    body = {"upload_id": uploaded["id"], "request": relief_request(uploaded)}
    # The fake now starts a grandchild and hangs.
    job = client.post("/api/jobs", json=body).json()
    wait_until(lambda: recorded_pids(pid_dir, "grandchild"))
    pids = recorded_pids(pid_dir, "grandchild") + recorded_pids(pid_dir, "worker")[1:]
    assert any(map(is_alive, pids))
    # The answer comes after the kill.
    cancelled = client.post(f"/api/jobs/{job['job_id']}/cancel").json()
    assert cancelled["state"] == "cancelled" and cancelled["error"] == ""
    wait_until(lambda: not any(map(is_alive, pids)), 5)


@pytest.mark.parametrize(
    ("fault", "limits", "code"),
    [
        ("hang", {"build_timeout_s": 2}, "time_limit"),
        ("tree", {"build_timeout_s": 3}, "time_limit"),
        ("memory", {"build_memory_mb": 600}, "memory_limit"),
    ],
)
def test_limits_end_the_build(tmp_path, pid_dir, monkeypatch, fault, limits, code):
    """Endless or greedy builds are killed; the server stays."""
    with running_app(tmp_path / "data", **limits) as client:
        uploaded = upload(client).json()
        monkeypatch.setenv("FAKE_ENGINE_FAULT", fault)
        # The build runs into the limit.
        body = {"upload_id": uploaded["id"], "request": relief_request(uploaded)}
        job = client.post("/api/jobs", json=body).json()
        status = finished(client, job["job_id"])
        assert (status["state"], status["error"]) == ("failed", code)
        # Workers and grandchildren must all be gone.
        pids = recorded_pids(pid_dir, "worker") + recorded_pids(pid_dir, "grandchild")
        wait_until(lambda: not any(is_alive(p) for p in pids if p != os.getpid()), 5)
        assert client.get("/api/health").status_code == 200


def test_preview_time_limit_and_busy(tmp_path, monkeypatch):
    """Previews are limited in time and in number."""
    with running_app(
        tmp_path / "data",
        preview_timeout_s=2,
        parallel_previews=1,
        preview_queue=0,
    ) as client:
        monkeypatch.setenv("FAKE_ENGINE_FAULT", "hang")
        started = time.monotonic()
        # Upload runs the analysis, which hangs.
        response = upload(client)
        assert error_code(response) == "time_limit"
        assert time.monotonic() - started < 15


def test_more_previews_than_slots_are_refused(tmp_path, monkeypatch):
    """A second preview gets "busy" while the only slot is taken."""
    with running_app(
        tmp_path / "data",
        preview_timeout_s=8,
        parallel_previews=1,
        preview_queue=0,
    ) as client:
        uploaded = upload(client).json()
        base = f"/api/uploads/{uploaded['id']}/preview"
        body = {"request": relief_request(uploaded), "variant": "two"}
        # The first preview keeps the only slot busy.
        monkeypatch.setenv("FAKE_ENGINE_FAULT", "hang")
        with ThreadPoolExecutor() as pool:
            slow = pool.submit(client.post, base, json=body)
            wait_until(lambda: client.get("/api/health").is_success and slow.running())
            time.sleep(1)
            # No slot and no waiting place left.
            second = client.post(base, json=body)
            # The event loop stays free while the preview computes.
            assert client.get("/api/health").status_code == 200
            assert (second.status_code, error_code(second)) == (503, "busy")
            assert second.headers["retry-after"] == "5"
            assert error_code(slow.result()) == "time_limit"


def test_queue_length_and_positions(tmp_path, monkeypatch):
    """A full queue refuses further jobs; waiting jobs know their place."""
    with running_app(tmp_path / "data", queue_length=1) as client:
        monkeypatch.setenv("FAKE_ENGINE_DELAY", "20")
        first = start_job(client)
        # The first job blocks the single build slot.
        wait_until(
            lambda: client.get(f"/api/jobs/{first['job_id']}").json()["state"]
            == "running"
        )
        second = start_job(client)
        assert second["queue_position"] == 1
        uploaded = upload(client).json()
        # One more than the queue holds.
        body = {"upload_id": uploaded["id"], "request": relief_request(uploaded)}
        third = client.post("/api/jobs", json=body)
        assert (third.status_code, error_code(third)) == (503, "queue_full")
        cancelled = client.post(f"/api/jobs/{second['job_id']}/cancel").json()
        # A waiting job is cancelled without a process.
        assert cancelled["state"] == "cancelled"
        client.post(f"/api/jobs/{first['job_id']}/cancel")


def test_rate_limit_and_forwarded_addresses(tmp_path):
    """Too many changes get 429; forged addresses do not help."""
    with running_app(tmp_path / "data", rate_per_minute=2) as client:
        codes = [
            client.delete(
                "/api/uploads/" + "A" * 22, headers={"X-Forwarded-For": f"10.0.0.{n}"}
            ).status_code
            for n in range(4)
        ]
        assert codes == [404, 404, 429, 429]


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
        os.utime(filler, (time.time() - 60,) * 2)
    # Restart with a 1 MB budget.
    with running_app(data, data_max_mb=1) as client:
        wait_until(lambda: not filler.exists(), 10)
        assert (data / "uploads" / kept).is_dir()


@pytest.mark.parametrize("proxy_strips", [True, False])
def test_works_under_a_sub_path(tmp_path, proxy_strips):
    """With RELIEF_ROOT_PATH both kinds of proxy work."""
    with running_app(tmp_path / "data", root_path="/relief") as client:
        prefix = "" if proxy_strips else "/relief"
        assert client.get(f"{prefix}/api/health").status_code == 200
        # Static files are reachable under the prefix too.
        assert client.get(f"{prefix}/static/index.html").status_code == 200
        redirect = client.get("/relief", follow_redirects=False)
        assert redirect.headers["location"] == "/relief/"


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
