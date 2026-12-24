"""The queue bound holds while jobs are still being prepared."""
from __future__ import annotations

from pathlib import Path  # data folder

import pytest  # fixtures

from relief_anything.runtime.settings import Settings

# The queue under test and what it needs.
from relief_anything.web import jobs
from relief_anything.web.errors import ApiError
from relief_anything.web.storage import Storage

# Fake engine and export.
from .conftest import FAKES


@pytest.fixture
def manager(tmp_path: Path, logo_path: Path):
    """A queue with one place whose workers never start, and a way to submit.

    Returns:
        (manager, function that submits the logo).
    """
    settings = Settings(data_dir=tmp_path / "data", queue_length=0)
    queue = jobs.JobManager(settings, Storage(settings.data_dir), FAKES)

    def submit():
        """Queue the logo. Returns: the job."""
        return queue.submit(logo_path, "logo", request=None)

    return queue, submit


def test_a_job_in_preparation_takes_its_place(manager, monkeypatch):
    """A second request during the copy of the first one must be refused."""
    queue, submit = manager
    real_copy = jobs.shutil.copyfile
    refusals = []

    def copy_while_asking(source, target):
        """Submit again in the middle of a submit. Args: paths. Returns: path."""
        # The inner call copies normally, so it cannot recurse.
        monkeypatch.setattr(jobs.shutil, "copyfile", real_copy)
        with pytest.raises(ApiError) as refused:
            submit()
        refusals.append(refused.value.code)
        # Now the outer call goes on.
        return real_copy(source, target)

    monkeypatch.setattr(jobs.shutil, "copyfile", copy_while_asking)
    submit()
    # Exactly the one place was given away.
    assert refusals == ["queue_full"]
    assert len(queue.queue) == 1


def test_a_cancelled_waiting_job_is_finished_at_once(manager, monkeypatch):
    """No worker will ever end a job that only waited, so the cancel has to."""
    queue, submit = manager
    # A cancel that forgets this would wait; the test does not sit that out.
    monkeypatch.setattr(jobs, "CANCEL_WAIT_SECONDS", 0)
    job = submit()
    assert queue.cancel(job.job_id).state == "cancelled"
    # Cancel and delete wait for this event, and the cleanup asks it.
    assert job.finished.is_set()
    assert queue.active_folders() == set()
    # The place of the cancelled job is free again.
    assert submit().state == "queued"


def test_a_failed_preparation_frees_its_place(manager, monkeypatch):
    """Neither the place nor a half filled folder is left behind."""
    queue, submit = manager
    real_copy = jobs.shutil.copyfile

    def full_disk(_source, _target):
        """Fail like a full disk. Returns: never."""
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(jobs.shutil, "copyfile", full_disk)
    # The error reaches the caller, which answers 500.
    with pytest.raises(OSError):
        submit()
    # The folder of the failed job is gone.
    assert not list((queue.storage.root / "jobs").iterdir())
    # The next one gets the place.
    monkeypatch.setattr(jobs.shutil, "copyfile", real_copy)
    assert submit().state == "queued"
