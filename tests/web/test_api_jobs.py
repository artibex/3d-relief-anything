"""Builds and previews that fail, are cancelled, run too long or queue up."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor  # overlapping requests

import pytest  # parameters

# Application with the fakes and process checks.
from .conftest import is_alive, recorded_pids, release, running_app, wait_until
from .test_api import (
    error_code,
    finished,
    relief_request,
    start_job,
    upload,
)

# The fake puts this folder into its error texts.
SECRET = "/srv/secret"  # noqa: S105 - a path, no password


@pytest.mark.parametrize(
    ("fault", "code"),
    [
        ("error", "image_too_small"),
        ("bug", "internal_error"),
        ("crash", "worker_crashed"),
    ],
)
def test_failures_show_codes_without_paths(client, fault_file, fault, code):
    """A crashing or failing engine never takes the server or leaks a path."""
    uploaded = upload(client).json()
    fault_file.write_text(fault)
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
    # The warm analysis worker stays; folders list files in no fixed order.
    warm = set(recorded_pids(pid_dir, "worker"))
    monkeypatch.setenv("FAKE_ENGINE_FAULT", "tree")
    body = {"upload_id": uploaded["id"], "request": relief_request(uploaded)}
    # The fake now starts a grandchild and hangs.
    job = client.post("/api/jobs", json=body).json()
    wait_until(lambda: recorded_pids(pid_dir, "grandchild"))

    def build_pids() -> set[int]:
        """Processes of the build. Returns: variant workers and grandchildren."""
        workers = recorded_pids(pid_dir, "worker")
        return {*workers, *recorded_pids(pid_dir, "grandchild")} - warm

    assert any(map(is_alive, build_pids()))
    # The answer comes after the kill.
    cancelled = client.post(f"/api/jobs/{job['job_id']}/cancel").json()
    assert cancelled["state"] == "cancelled" and cancelled["error"] == ""
    # Read again: the variants start side by side, some after the first look.
    wait_until(lambda: not any(map(is_alive, build_pids())), 5)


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
        # The warm analysis worker stays; only the build's processes must end.
        warm = set(recorded_pids(pid_dir, "worker"))
        monkeypatch.setenv("FAKE_ENGINE_FAULT", fault)
        # The build runs into the limit.
        body = {"upload_id": uploaded["id"], "request": relief_request(uploaded)}
        job = client.post("/api/jobs", json=body).json()
        status = finished(client, job["job_id"])
        assert (status["state"], status["error"]) == ("failed", code)
        # Workers and grandchildren must all be gone.
        pids = recorded_pids(pid_dir, "worker") + recorded_pids(pid_dir, "grandchild")
        wait_until(lambda: not any(is_alive(p) for p in pids if p not in warm), 5)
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
        # Upload runs the analysis, which hangs until the limit stops it.
        response = upload(client)
        assert error_code(response) == "time_limit"


def test_more_previews_than_slots_are_refused(tmp_path, fault_file, pid_dir):
    """A second preview gets "busy" while the only slot is taken."""
    limits = {"parallel_previews": 1, "preview_queue": 0}
    with running_app(tmp_path / "data", **limits) as client:
        uploaded = upload(client).json()
        base = f"/api/uploads/{uploaded['id']}/preview"
        body = {"request": relief_request(uploaded), "variant": "two"}
        # From now on a file in pid_dir means: a worker has the call.
        for record in pid_dir.iterdir():
            record.unlink()
        # The first preview keeps the only slot until it is released.
        fault_file.write_text("wait")
        with ThreadPoolExecutor() as pool:
            slow = pool.submit(client.post, base, json=body)
            wait_until(lambda: any(pid_dir.iterdir()))
            # No slot and no waiting place left.
            second = client.post(base, json=body)
            # The event loop stays free while the preview computes.
            assert client.get("/api/health").status_code == 200
            assert (second.status_code, error_code(second)) == (503, "busy")
            assert second.headers["retry-after"] == "2"
            # The held preview was not harmed by the refusal.
            release(fault_file)
            assert slow.result().status_code == 200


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
