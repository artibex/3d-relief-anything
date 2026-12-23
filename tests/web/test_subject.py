"""Subject cut-out of an upload through the API and the command line, with fakes."""
from __future__ import annotations

import io  # pictures in memory
import shutil  # nothing left behind
import time  # elapsed polling
from pathlib import Path  # data folder

import numpy as np  # pixel checks
import pytest  # fixtures and parameters
from PIL import Image, ImageDraw  # test photo

from relief_anything import cli
from relief_anything.web.subjects import QUEUE_LENGTH

from .conftest import FAKES, image_bytes, is_alive, recorded_pids, wait_until

# Helpers of the API tests.
from .test_api import error_code, finished, relief_request, running_app, upload


def photo_bytes() -> bytes:
    """Draw an opaque picture with a busy background and a red disc.

    Returns:
        PNG content.
    """
    image = Image.new("RGB", (400, 300), (40, 110, 60))
    pen = ImageDraw.Draw(image)
    # Stripes that no border colour can remove.
    for left in range(0, 400, 40):
        pen.rectangle((left, 0, left + 19, 299), (200, 200, 190))
    pen.ellipse((130, 80, 270, 220), (200, 30, 30))
    return image_bytes(image)


@pytest.fixture
def model_file(tmp_path: Path) -> str:
    """An existing file that switches the fake feature on."""
    path = tmp_path / "model.onnx"
    path.write_bytes(b"fake")
    return str(path)


@pytest.fixture
def ai_client(tmp_path, model_file):
    """Client of an application with the feature switched on."""
    with running_app(tmp_path / "data", photo_ai_model=model_file) as client:
        yield client


def upload_photo(client) -> dict:
    """Store the test photo.

    Args:
        client: Test client.

    Returns:
        Answer of the upload.
    """
    response = upload(client, photo_bytes(), "photo.png")
    assert response.status_code == 201, response.text
    return response.json()


def cut_out(client, upload_id: str) -> dict:
    """Ask for the subject and wait until the run has ended.

    Args:
        client: Test client.
        upload_id: Stored upload.

    Returns:
        Final status.
    """
    path = f"/api/uploads/{upload_id}/subject"
    response = client.post(path)
    assert response.status_code == 202, response.text
    # The page polls in the same way.
    wait_until(lambda: client.get(path).json()["state"] not in ("queued", "running"))
    return client.get(path).json()


def subject_body(uploaded: dict, **changes) -> dict:
    """Body of a preview or surface request for the subject.

    Args:
        uploaded: Answer of the upload.
        changes: Request fields.

    Returns:
        JSON data.
    """
    relief = relief_request(uploaded, background="subject", **changes)
    return {"request": relief, "variant": "swap"}


def transparent_share(png: bytes) -> float:
    """Measure how much of a picture is outside.

    Args:
        png: Picture.

    Returns:
        Share of transparent pixels.
    """
    alpha = np.asarray(Image.open(io.BytesIO(png)).convert("RGBA"))[..., 3]
    return float((alpha < 128).mean())


def test_config_tells_whether_the_feature_exists(tmp_path, ai_client):
    """The page shows the button only when the server can run the model."""
    assert ai_client.get("/api/config").json()["photo_ai"] is True
    with running_app(tmp_path / "plain") as client:
        assert client.get("/api/config").json()["photo_ai"] is False
    # A configured file that does not exist is the same as none.
    with running_app(tmp_path / "lost", photo_ai_model="/nowhere.onnx") as client:
        assert client.get("/api/config").json()["photo_ai"] is False


def test_without_the_feature_every_way_is_closed(tmp_path):
    """"subject" never falls back to another background silently."""
    with running_app(tmp_path / "data") as client:
        uploaded = upload_photo(client)
        path = f"/api/uploads/{uploaded['id']}"
        # Every route that accepts a background.
        relief = relief_request(uploaded, background="subject")
        answers = [
            client.post(f"{path}/subject"),
            client.post(f"{path}/analysis", json={"background": "subject"}),
            client.post(f"{path}/surface", json=subject_body(uploaded)),
            client.post(f"{path}/preview", json=subject_body(uploaded)),
            client.post(
                "/api/jobs", json={"upload_id": uploaded["id"], "request": relief}
            ),
            upload(client, photo_bytes(), background="subject"),
        ]
        for response in answers:
            # 503 like a missing engine.
            assert (response.status_code, error_code(response)) == (
                503,
                "ai_unavailable",
            ), response.request.url


def test_previews_never_start_the_model(ai_client, pid_dir):
    """Without an explicit request "subject" is refused, not computed."""
    uploaded = upload_photo(ai_client)
    path = f"/api/uploads/{uploaded['id']}"
    for response in (
        ai_client.post(f"{path}/surface", json=subject_body(uploaded)),
        ai_client.post(f"{path}/analysis", json={"background": "subject"}),
    ):
        # 409: the request is fine, but too early.
        assert (response.status_code, error_code(response)) == (
            409,
            "subject_not_ready",
        )
    assert ai_client.get(f"{path}/subject").json()["state"] == "none"
    assert not recorded_pids(pid_dir, "cutout")


def test_one_run_serves_analysis_preview_and_build(ai_client, pid_dir):
    """The stored cut-out is what every later step reads."""
    uploaded = upload_photo(ai_client)
    path = f"/api/uploads/{uploaded['id']}"
    record = cut_out(ai_client, uploaded["id"])
    # A normal run ends without warnings.
    assert (record["state"], record["warnings"]) == ("done", [])
    folder = ai_client.app.state.services.storage.root / "uploads" / uploaded["id"]
    stored = (folder / "subject.png").read_bytes()
    # The analysis now reads the cut-out.
    analysis = ai_client.post(
        f"{path}/analysis", json={"background": "subject"}
    ).json()["analysis"]
    assert analysis["warnings"] == []
    plain = ai_client.post(f"{path}/preview", json={
        "request": relief_request(uploaded), "variant": "swap"
    })
    # The same settings with the subject.
    cut = ai_client.post(f"{path}/preview", json=subject_body(uploaded))
    # Only the cut-out has an outside.
    assert transparent_share(plain.content) == 0
    assert transparent_share(cut.content) > 0.5
    # Moving a slider asks again and again; the model stays asleep.
    for margin in (1.0, 2.0, 3.0):
        body = subject_body(uploaded, margin_mm=margin)
        assert ai_client.post(f"{path}/surface", json=body).status_code == 200
    assert ai_client.post(f"{path}/subject").json()["state"] == "done"
    # Still the one run of the start.
    assert len(recorded_pids(pid_dir, "cutout")) == 1
    body = {
        "upload_id": uploaded["id"],
        "request": relief_request(uploaded, background="subject"),
    }
    job = finished(ai_client, ai_client.post("/api/jobs", json=body).json()["job_id"])
    # The job built from the stored file.
    assert job["state"] == "done", job
    jobs = ai_client.app.state.services.storage.root / "jobs"
    # The job owns a copy, so it survives the upload.
    assert (jobs / job["job_id"] / "input.png").read_bytes() == stored


def test_no_subject_keeps_the_original(ai_client, monkeypatch):
    """A landscape is not cut to pieces; the warning says why."""
    monkeypatch.setenv("FAKE_PHOTO_AI_FAULT", "no_subject")
    uploaded = upload_photo(ai_client)
    path = f"/api/uploads/{uploaded['id']}"
    # Such a run is not a failure.
    record = cut_out(ai_client, uploaded["id"])
    assert record["warnings"] == ["no_subject_found"]
    analysis = ai_client.post(
        f"{path}/analysis", json={"background": "subject"}
    ).json()["analysis"]
    # The page shows this below the model.
    assert "no_subject_found" in analysis["warnings"]
    cut = ai_client.post(f"{path}/preview", json=subject_body(uploaded))
    assert transparent_share(cut.content) == 0
    # A job reports the reason as well.
    body = {
        "upload_id": uploaded["id"],
        "request": relief_request(uploaded, background="subject"),
    }
    job = finished(ai_client, ai_client.post("/api/jobs", json=body).json()["job_id"])
    assert "no_subject_found" in job["warnings"]


@pytest.mark.parametrize(
    ("fault", "limits", "code"),
    [
        ("crash", {}, "worker_crashed"),
        ("kill", {}, "not_enough_memory"),
        ("memory", {"photo_ai_memory_mb": 600}, "not_enough_memory"),
        ("hang", {"photo_ai_timeout_s": 3}, "time_limit"),
        ("error", {}, "not_enough_memory"),
        ("bug", {}, "internal_error"),
    ],
)
def test_a_failed_run_is_a_code_and_the_server_lives(
    tmp_path, model_file, pid_dir, monkeypatch, fault, limits, code
):
    """Crash, kill, hang and hoarding end one process, never the service."""
    monkeypatch.setenv("FAKE_PHOTO_AI_FAULT", fault)
    with running_app(tmp_path / "data", photo_ai_model=model_file, **limits) as client:
        uploaded = upload_photo(client)
        record = cut_out(client, uploaded["id"])
        assert (record["state"], record["error"]) == ("failed", code)
        # Codes only, never paths of the server.
        assert "/srv" not in str(record)
        assert not is_alive(recorded_pids(pid_dir, "cutout")[0])
        assert client.get("/api/health").json()["status"] == "ok"
        # A failed run may be tried again.
        monkeypatch.setenv("FAKE_PHOTO_AI_FAULT", "")
        assert cut_out(client, uploaded["id"])["state"] == "done"


@pytest.mark.parametrize("way", ["cancel", "delete"])
def test_cancel_and_delete_end_the_process(ai_client, pid_dir, monkeypatch, way):
    """No model keeps running for somebody who no longer waits."""
    monkeypatch.setenv("FAKE_PHOTO_AI_FAULT", "hang")
    uploaded = upload_photo(ai_client)
    path = f"/api/uploads/{uploaded['id']}"
    # Accepted before it is finished.
    assert ai_client.post(f"{path}/subject").status_code == 202
    wait_until(lambda: recorded_pids(pid_dir, "cutout"))
    started = time.monotonic()
    # Both ways must free the memory.
    if way == "cancel":
        assert ai_client.post(f"{path}/subject/cancel").json()["state"] == "cancelled"
    else:
        assert ai_client.delete(path).status_code == 204
        # Folder and state are gone together.
        assert ai_client.get(f"{path}/subject").status_code == 404
    assert time.monotonic() - started < 8
    assert not is_alive(recorded_pids(pid_dir, "cutout")[0])


def test_asking_again_during_a_cancel_starts_anew(ai_client, monkeypatch, pid_dir):
    """A quick second click must not get the run that is being stopped."""
    monkeypatch.setenv("FAKE_PHOTO_AI_DELAY", "2")
    uploaded = upload_photo(ai_client)
    path = f"/api/uploads/{uploaded['id']}/subject"
    # Starts the run that the next call hits mid-cancel.
    ai_client.post(path)
    wait_until(lambda: recorded_pids(pid_dir, "cutout"))
    # The cancel has been asked for but has not finished yet.
    ai_client.app.state.services.subjects.runs[uploaded["id"]].cancel_requested.set()
    assert cut_out(ai_client, uploaded["id"])["state"] == "done"
    assert len(recorded_pids(pid_dir, "cutout")) == 2


def test_shutdown_ends_the_process(tmp_path, model_file, pid_dir, monkeypatch):
    """A stopping server leaves no model process behind."""
    monkeypatch.setenv("FAKE_PHOTO_AI_FAULT", "hang")
    with running_app(tmp_path / "data", photo_ai_model=model_file) as client:
        uploaded = upload_photo(client)
        # Leaving the context stops the server.
        client.post(f"/api/uploads/{uploaded['id']}/subject")
        wait_until(lambda: recorded_pids(pid_dir, "cutout"))
    assert not is_alive(recorded_pids(pid_dir, "cutout")[0])


def test_one_model_at_a_time_with_a_short_queue(ai_client, pid_dir, monkeypatch):
    """Further uploads wait in line; a full line is refused."""
    monkeypatch.setenv("FAKE_PHOTO_AI_FAULT", "hang")
    paths = [
        f"/api/uploads/{upload_photo(ai_client)['id']}/subject"
        for _ in range(QUEUE_LENGTH + 2)
    ]
    assert ai_client.post(paths[0]).status_code == 202
    # The first run is busy before the others arrive.
    wait_until(lambda: recorded_pids(pid_dir, "cutout"))
    positions = [ai_client.post(path).json()["queue_position"] for path in paths[1:-1]]
    assert positions == list(range(1, QUEUE_LENGTH + 1))
    # One more than the line holds.
    full = ai_client.post(paths[-1])
    assert (error_code(full), "retry-after" in full.headers) == ("queue_full", True)
    # Waiting never means running: one process only.
    assert len(recorded_pids(pid_dir, "cutout")) == 1
    # A repeated wish keeps its place instead of joining twice.
    assert ai_client.post(paths[1]).json()["queue_position"] == 1
    assert ai_client.post(f"{paths[1]}/cancel").json()["state"] == "cancelled"
    assert ai_client.get(paths[2]).json()["queue_position"] == 1
    for path in paths[:-1]:
        # Leave no hanging run behind.
        ai_client.post(f"{path}/cancel")


def test_cleanup_counts_the_cut_out_and_spares_running_ones(
    ai_client, pid_dir, monkeypatch
):
    """The extra file uses up space like any other; a running upload stays."""
    uploaded = upload_photo(ai_client)
    services = ai_client.app.state.services
    before = services.storage.total_bytes()
    # An idle upload with a stored cut-out.
    cut_out(ai_client, uploaded["id"])
    folder = services.storage.root / "uploads" / uploaded["id"]
    assert services.storage.total_bytes() > before + (folder / "subject.png").stat(
    ).st_size - 1
    # The second run stays active during the cleanup.
    monkeypatch.setenv("FAKE_PHOTO_AI_FAULT", "hang")
    busy = upload_photo(ai_client)
    ai_client.post(f"/api/uploads/{busy['id']}/subject")
    # Its process has started.
    wait_until(lambda: len(recorded_pids(pid_dir, "cutout")) == 2)
    services.storage.cleanup(0, 0, services.subjects.active_folders())
    assert not folder.exists()
    # Zero age and zero size spare only protected folders.
    assert (services.storage.root / "uploads" / busy["id"]).is_dir()
    ai_client.post(f"/api/uploads/{busy['id']}/subject/cancel")


def test_outcome_survives_a_restart(tmp_path, model_file):
    """A stored cut-out is reused; an interrupted run is reported as failed."""
    data = tmp_path / "data"
    with running_app(data, photo_ai_model=model_file) as client:
        done = upload_photo(client)["id"]
        # A finished cut-out, whose record is reused below.
        cut_out(client, done)
        lost = upload_photo(client)["id"]
        shutil.copy(
            data / "uploads" / done / "subject.json",
            data / "uploads" / lost / "subject.json",
        )
    # What a killed server leaves behind.
    (data / "uploads" / lost / "subject.json").write_text(
        '{"state": "running", "error": "", "warnings": []}'
    )
    with running_app(data, photo_ai_model=model_file) as client:
        assert client.get(f"/api/uploads/{done}/subject").json()["state"] == "done"
        record = client.get(f"/api/uploads/{lost}/subject").json()
        # The page offers a new attempt then.
        assert (record["state"], record["error"]) == ("failed", "server_restarted")


def test_command_line_builds_the_subject(
    tmp_path, model_file, monkeypatch, capsys, pid_dir
):
    """``--background subject`` cuts out first and keeps the photo's name."""
    photo = tmp_path / "vase.png"
    photo.write_bytes(photo_bytes())
    arguments = ["build", str(photo), "--out", str(tmp_path / "out")]
    # One variant keeps the test quick.
    arguments += ["--background", "subject", "--variant", "swap"]
    assert cli.main(arguments, backends=FAKES) == 1
    assert "ai_unavailable" in capsys.readouterr().err
    # The same variable as for the server.
    monkeypatch.setenv("RELIEF_PHOTO_AI_MODEL", model_file)
    assert cli.main(arguments, backends=FAKES) == 0
    assert "vase_swap" in capsys.readouterr().out
    # Exactly one run for one command.
    assert len(recorded_pids(pid_dir, "cutout")) == 1
    monkeypatch.setenv("FAKE_PHOTO_AI_FAULT", "kill")
    assert cli.main(arguments, backends=FAKES) == 1
    # A killed run ends the command with its code.
    assert "not_enough_memory" in capsys.readouterr().err
