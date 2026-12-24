"""The log says how a worker ended and which job or upload it served."""
from __future__ import annotations

import logging  # record levels

# Helpers of the API tests.
from .test_api import finished, relief_request, running_app, upload


def lines_about(caplog, code: str) -> list[str]:
    """Collect log lines with an error code. Args: caplog, code. Returns: lines."""
    return [line for line in caplog.messages if code in line]


def test_a_crashed_build_is_logged_with_its_end_and_job(
    tmp_path, fault_file, caplog
):
    """Exit status, job id and step are enough to find the cause."""
    caplog.set_level(logging.WARNING, logger="relief_anything")
    with running_app(tmp_path / "data") as client:
        uploaded = upload(client).json()
        # The upload is analysed before the engine starts to crash.
        fault_file.write_text("crash")
        body = {"upload_id": uploaded["id"], "request": relief_request(uploaded)}
        job_id = client.post("/api/jobs", json=body).json()["job_id"]
        # The fake engine leaves with status 3.
        assert finished(client, job_id)["error"] == "worker_crashed"
    # Exactly one line reports it.
    (line,) = lines_about(caplog, "worker_crashed")
    assert "exit code 3" in line
    assert job_id in line
    assert "step " in line


def test_a_crashed_preview_is_logged_with_its_upload(tmp_path, fault_file, caplog):
    """Previews name the upload and the call, never a file name."""
    caplog.set_level(logging.WARNING, logger="relief_anything")
    with running_app(tmp_path / "data") as client:
        uploaded = upload(client, name="private-name.png").json()
        # From now on the warm worker dies at its next call.
        fault_file.write_text("crash")
        body = {"request": relief_request(uploaded), "variant": "two"}
        client.post(f"/api/uploads/{uploaded['id']}/preview", json=body)
    # The upload id stands for the file, whose name stays private.
    (line,) = lines_about(caplog, "worker_crashed")
    assert "exit code 3" in line
    assert uploaded["id"] in line
    # The name of the call and nothing of the file name.
    assert "preview" in line
    assert "private-name" not in line
