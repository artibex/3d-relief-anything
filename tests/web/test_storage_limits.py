"""The size limit never takes away what somebody has only just made."""
from __future__ import annotations

import os  # age a folder
import time  # current time
from pathlib import Path  # folders

from relief_anything.web.storage import Storage

# Helpers of the API tests.
from .test_api import error_code, running_app, upload

QUARTER_HOUR = 15 * 60  # results stay at least this long


def test_a_full_store_refuses_instead_of_deleting_young_results(tmp_path):
    """New data does not push out results younger than the minimum age."""
    with running_app(tmp_path / "data", data_max_mb=1) as client:
        storage = client.app.state.services.storage
        _, result = storage.create("jobs")
        (result / "model.stl").write_bytes(b"0" * 2 * 1024 * 1024)
        # The folder was made a moment ago.
        refused = upload(client)
        assert (refused.status_code, error_code(refused)) == (507, "storage_full")
        assert result.is_dir()
        # Once it is old enough it makes room as before.
        aged = time.time() - QUARTER_HOUR - 1
        os.utime(result, (aged, aged))
        assert upload(client).status_code == 201
        assert not result.exists()


def others_may_read(folder: Path) -> bool:
    """Say whether other accounts get into a folder. Args: folder. Returns: bool."""
    return bool(folder.stat().st_mode & 0o077)


def test_other_accounts_cannot_look_into_the_data_folder(tmp_path):
    """Uploads and results of a local run stay private, also in old folders."""
    data = tmp_path / "data"
    # A folder left by an earlier version, open to everybody.
    (data / "uploads").mkdir(parents=True)
    (data / "uploads").chmod(0o755)
    # The usual mask, under which new folders would be readable by all.
    previous = os.umask(0o022)
    # The mask belongs to the whole test process and is put back at once.
    try:
        storage = Storage(data)
        _, job = storage.create("jobs")
    finally:
        os.umask(previous)
    # The area that existed, the new area and the new job folder.
    for folder in (data / "uploads", data / "jobs", job):
        assert not others_may_read(folder), folder


def test_expired_folders_go_whatever_the_minimum_age(tmp_path):
    """The retention time still decides how long anything is kept."""
    with running_app(tmp_path / "data") as client:
        storage = client.app.state.services.storage
        _, result = storage.create("jobs")
        # Retention below the minimum age: expiry wins.
        later = time.time() + 2
        removed = storage.cleanup(1, 10**9, set(), now=later, min_age_s=QUARTER_HOUR)
        assert (removed, result.exists()) == (1, False)
