"""A failing disk or an unexpected error must not stop the queues."""
from __future__ import annotations

import errno  # "no space left on device"
from pathlib import Path  # state files

import pytest  # fixtures and parameters

from relief_anything.runtime import resources

from .conftest import wait_until

# Helpers of the API tests.
from .test_api import finished, relief_request, running_app, upload
from .test_subject import cut_out, model_file, upload_photo  # noqa: F401 - fixture


def break_writes(monkeypatch, file_name: str, *states: str, times: int = 1_000):
    """Let writing a state file fail like a full disk.

    Args:
        monkeypatch: Fixture that restores the method.
        file_name: "job.json" or "subject.json".
        states: Fail only for records in these states, none means all.
        times: Number of failures before writing works again.

    Returns:
        List that collects the failed records.
    """
    real_write = Path.write_text
    failed: list[str] = []
    # State files are written to a draft first and then renamed.
    draft_name = Path(file_name).with_suffix(".tmp").name

    def write_text(path, data, *args, **options):
        """Raise for the chosen records. Args: as Path.write_text. Returns: int."""
        # The record is the JSON text, so its state can be read from it.
        chosen = not states or any(f'"state": "{state}"' in data for state in states)
        if path.name == draft_name and chosen and len(failed) < times:
            failed.append(data)
            raise OSError(errno.ENOSPC, "No space left on device", str(path))
        # Every other write works as usual.
        return real_write(path, data, *args, **options)

    monkeypatch.setattr(Path, "write_text", write_text)
    return failed


def two_jobs(client) -> list[dict]:
    """Queue two builds and wait for both.

    Args:
        client: Test client.

    Returns:
        Their final states.
    """
    uploaded = upload(client).json()
    body = {"upload_id": uploaded["id"], "request": relief_request(uploaded)}
    answers = [client.post("/api/jobs", json=body) for _ in range(2)]
    # A queued job must not be lost because its record could not be written.
    assert [answer.status_code for answer in answers] == [202, 202]
    return [finished(client, answer.json()["job_id"]) for answer in answers]


@pytest.mark.parametrize(
    "states", [("running",), ("done",), ()], ids=["start", "end", "always"]
)
def test_builds_go_on_when_the_state_cannot_be_written(tmp_path, monkeypatch, states):
    """The outcome stays visible in memory and the next job runs."""
    with running_app(tmp_path / "data") as client:
        failed = break_writes(monkeypatch, "job.json", *states)
        outcomes = two_jobs(client)
        assert [job["state"] for job in outcomes] == ["done", "done"]
        # The fault really happened.
        assert failed
        jobs = client.app.state.services.jobs
        # Cancel and delete rely on this event.
        wait_until(lambda: all(job.finished.is_set() for job in jobs.jobs.values()))
        assert jobs.running == 0 and all(thread.is_alive() for thread in jobs.threads)


def test_an_unexpected_error_fails_only_that_job(tmp_path, monkeypatch):
    """Also outside the build process the thread survives."""
    real_count = resources.worker_count
    calls = []

    def worker_count(configured):
        """Fail once. Args: configured. Returns: cores."""
        calls.append(configured)
        if len(calls) == 1:
            raise RuntimeError("unexpected")
        # Later calls get the real figure.
        return real_count(configured)

    with running_app(tmp_path / "data") as client:
        # Only the queue thread asks after the application has started.
        monkeypatch.setattr(resources, "worker_count", worker_count)
        first, second = two_jobs(client)
    # The broken job ends visibly, the next one is untouched.
    assert (first["state"], first["error"]) == ("failed", "internal_error")
    assert second["state"] == "done"


@pytest.mark.parametrize(
    "states", [("queued",), ("running",), ("done",), ()],
    ids=["request", "start", "end", "always"],
)
def test_cut_outs_go_on_when_the_state_cannot_be_written(
    tmp_path, model_file, monkeypatch, states  # noqa: F811 - the fixture
):
    """A finished cut-out counts even when its record is only in memory."""
    with running_app(tmp_path / "data", photo_ai_model=model_file) as client:
        failed = break_writes(monkeypatch, "subject.json", *states)
        first, second = upload_photo(client), upload_photo(client)
        # The second run needs the same thread as the first.
        for uploaded in (first, second):
            assert cut_out(client, uploaded["id"])["state"] == "done"
        assert failed
        # The build finds the cut-out, too.
        body = {
            "upload_id": first["id"],
            "request": relief_request(first, background="subject"),
        }
        assert client.post("/api/jobs", json=body).status_code == 202
        assert client.app.state.services.subjects.thread.is_alive()
