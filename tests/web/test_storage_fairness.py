"""Who has to give way when the data folder fills up, driven through the API.

Behind a container network all users may share one address, so the single owner
must never be stopped by his own share, and two addresses must not block each other.
"""
from __future__ import annotations

import io  # picture in memory
import json  # records of the published version
import os  # age folders
import random  # pictures that do not compress
import time  # current time
from pathlib import Path  # folders

from fastapi.testclient import TestClient  # in-process HTTP
from PIL import Image  # pictures

from relief_anything.units import MEGABYTE

# Helpers of the API tests.
from .conftest import running_app
from .test_api import finished, relief_request, upload

QUOTA_MB = 1  # the whole data folder of these tests
SHARE = QUOTA_MB * MEGABYTE // 2  # what one client may keep
EDGE = 200  # pixels; one stored picture is then about 120 KB
MINUTE = 60  # seconds


def noise(seed: int = 0) -> bytes:
    """Draw a picture that stays large as PNG.

    Args:
        seed: Makes the pixels repeatable.

    Returns:
        File content of about 120 KB.
    """
    pixels = random.Random(seed).randbytes(EDGE * EDGE * 3)  # noqa: S311 - no secret
    buffer = io.BytesIO()
    Image.frombytes("RGB", (EDGE, EDGE), pixels).save(buffer, "PNG")
    return buffer.getvalue()


def visitor(client: TestClient, address: str) -> TestClient:
    """Reach the running application from another address.

    Args:
        client: Client of the running application.
        address: Peer address.

    Returns:
        Test client.
    """
    return TestClient(client.app, client=(address, 50000))


def post(client: TestClient, count: int) -> list[str]:
    """Upload several pictures, each of which must be accepted.

    Args:
        client: Uploading client.
        count: Number of pictures.

    Returns:
        Upload ids, the oldest first.
    """
    ids = []
    # A different picture each time.
    for number in range(count):
        response = upload(client, noise(number))
        assert response.status_code == 201, response.text
        # The id is what the tests follow up.
        ids.append(response.json()["id"])
    return ids


def kept(data: Path, ids: list[str]) -> list[bool]:
    """Say which uploads still exist. Args: data, ids. Returns: one flag per id."""
    return [(data / "uploads" / upload_id).is_dir() for upload_id in ids]


def bytes_of(data: Path, ids: list[str]) -> int:
    """Add up the files of uploads. Args: data, ids. Returns: bytes."""
    return sum(
        path.stat().st_size
        for upload_id in ids
        for path in (data / "uploads" / upload_id).glob("*")
    )


def age(folder: Path, minutes: float) -> None:
    """Make a folder and its files look older. Args: folder, minutes. Returns: none."""
    then = time.time() - minutes * MINUTE
    for path in [*folder.rglob("*"), folder]:
        os.utime(path, (then, then))


def test_a_single_owner_is_never_stopped_by_his_share(tmp_path):
    """His oldest uploads make way, so every new one is accepted."""
    data = tmp_path / "data"
    with running_app(data, data_max_mb=QUOTA_MB) as client:
        ids = post(client, 14)
        flags = kept(data, ids)
        # The oldest went, without a gap, and the newest are all there.
        assert flags == sorted(flags) and not flags[0] and flags[-1]
        # Never more than the whole folder and the upload that was just stored.
        assert bytes_of(data, ids) <= QUOTA_MB * MEGABYTE + bytes_of(data, ids[-1:])


def test_the_share_counts_only_when_space_is_needed(tmp_path):
    """N3: free space is used, and a full folder gives up no more than needed."""
    data = tmp_path / "data"
    with running_app(data, data_max_mb=QUOTA_MB) as client:
        # Far above half of the folder, yet there is room for all of them.
        ids = post(client, 9)
        assert all(kept(data, ids))
        # Now the folder is over its limit: one old upload is enough.
        ids += post(client, 1)
        assert kept(data, ids) == [False] + [True] * 9


def test_the_age_of_a_job_counts_from_its_end(tmp_path):
    """N3: a build that ran long is not old when its result appears."""
    data = tmp_path / "data"
    with running_app(data) as client:
        # A real job, so that its files are the ones the server writes.
        uploaded = upload(client, noise()).json()
        body = {"upload_id": uploaded["id"], "request": relief_request(uploaded)}
        job_id = client.post("/api/jobs", json=body).json()["job_id"]
        assert finished(client, job_id)["state"] == "done"
        # Its folder holds the copy of the input, the outputs and the record.
        job = data / "jobs" / job_id
        # As if the job had been queued half an hour ago and had only now ended.
        record_times = (job / "job.json").stat()
        age(job, 30)
        os.utime(job / "job.json", (record_times.st_atime, record_times.st_mtime))
        storage = client.app.state.services.storage
        # No share applies to folders without an owner, only the age.
        storage.owners.clear()
        storage.cleanup(10**6, 1, set(), min_age_s=15 * MINUTE)
        assert job.is_dir()
        # A quarter of an hour after its end it may go.
        later = time.time() + 16 * MINUTE
        storage.cleanup(10**6, 1, set(), now=later, min_age_s=15 * MINUTE)
        assert not job.exists()


def test_one_client_cannot_lock_out_another(tmp_path):
    """Young uploads of one address, refreshed or not, leave half to the others."""
    data = tmp_path / "data"
    with running_app(data, data_max_mb=QUOTA_MB) as client:
        hog = visitor(client, "10.0.0.7")
        hogged = post(hog, 14)
        # Using every folder keeps none of them young.
        for upload_id in hogged:
            hog.post(f"/api/uploads/{upload_id}/analysis", json={})
        # The second address needs the room the first one holds.
        others = post(visitor(client, "10.0.0.8"), 5)
        assert all(kept(data, others[-4:]))
        assert bytes_of(data, hogged) <= SHARE + bytes_of(data, hogged[-1:])
        # The owner of a folder is remembered in memory only.
        for path in data.rglob("*"):
            assert path.is_dir() or b"10.0.0." not in path.read_bytes(), path


def test_running_jobs_stay_above_the_share(tmp_path, monkeypatch):
    """Making room never removes the folder of a running job."""
    data = tmp_path / "data"
    # Builds take far longer than this test; analyses are not delayed.
    monkeypatch.setenv("FAKE_ENGINE_DELAY", "600")
    with running_app(data, data_max_mb=QUOTA_MB) as client:
        first = upload(client, noise()).json()
        body = {"upload_id": first["id"], "request": relief_request(first)}
        running = client.post("/api/jobs", json=body).json()["job_id"]
        # The job is now the second oldest folder of a client far above its share.
        post(client, 12)
        assert kept(data, [first["id"]]) == [False]
        # The job folder would have been next in line.
        state = client.get(f"/api/jobs/{running}").json()["state"]
        assert state in ("queued", "running")
        assert (data / "jobs" / running / "input.png").is_file()


def test_the_upload_of_a_job_is_not_removed_to_make_room_for_it(tmp_path):
    """The oldest upload of a full folder still gives its job."""
    data = tmp_path / "data"
    with running_app(data, data_max_mb=QUOTA_MB) as client:
        first = upload(client, noise()).json()
        # Nine uploads fill the folder; nothing is removed yet.
        post(client, 8)
        assert kept(data, [first["id"]]) == [True]
        # Asking for the job makes room, and the source is the oldest folder.
        body = {"upload_id": first["id"], "request": relief_request(first)}
        response = client.post("/api/jobs", json=body)
        assert response.status_code == 202, response.text
        assert finished(client, response.json()["job_id"])["state"] == "done"


def test_after_a_restart_age_counts_from_creation(tmp_path):
    """Old folders have no owner; the oldest one goes first, however it was used."""
    data = tmp_path / "data"
    with running_app(data, data_max_mb=QUOTA_MB) as client:
        before = post(client, 5)
    for number, upload_id in enumerate(before):
        # All older than the minimum age, the first one the oldest.
        age(data / "uploads" / upload_id, 30 - number)
    # The restart forgets who made what.
    with running_app(data, data_max_mb=QUOTA_MB) as client:
        assert client.app.state.services.storage.owners == {}
        # Using the oldest one renews its expiry, not its age.
        used = client.post(f"/api/uploads/{before[0]}/analysis", json={})
        assert used.status_code == 200
        # Together with the old ones this is more than the whole folder holds.
        after = post(client, 5)
        assert kept(data, before) == [False, True, True, True, True]
        assert all(kept(data, after))


def test_young_folders_of_an_earlier_run_still_count(tmp_path):
    """Without an owner only the age rule applies: full and young means 507."""
    data = tmp_path / "data"
    with running_app(data) as client:
        before = post(client, 9)
    # The same data, now with a limit that is already exceeded.
    with running_app(data, data_max_mb=QUOTA_MB) as client:
        refused = upload(client, noise())
        assert refused.status_code == 507
        assert all(kept(data, before))


def published_data(data: Path) -> tuple[str, str]:
    """Write a data folder as the published version ca03051 left it.

    Args:
        data: Empty data folder.

    Returns:
        (upload id, job id) of a finished job.
    """
    upload_id, job_id = "A" * 22, "B" * 22
    source = data / "uploads" / upload_id
    result = data / "jobs" / job_id
    # The layout of that version: one folder per upload and per job.
    (result / "out").mkdir(parents=True)
    source.mkdir(parents=True)
    # That version left its folders readable for everybody.
    for folder in (data, source.parent, source, result.parent, result):
        folder.chmod(0o755)
    # An upload is its image and its name.
    (source / "image.png").write_bytes(noise())
    (source / "upload.json").write_text(json.dumps({"name": "logo"}))
    # A finished job is its input, its output and its record.
    (result / "input.png").write_bytes(noise())
    (result / "out" / "model.stl").write_bytes(b"solid model")
    # The job record as that version wrote it.
    entry = {"file": "model.stl", "name": "logo.stl", "kind": "stl"}
    record = {"job_id": job_id, "slug": "logo", "state": "done", "progress": 1.0}
    record |= {"step": "done", "error": "", "warnings": []}
    # Its one result file, as the download route reads it.
    record["files"] = [{**entry, "variant": "two", "size": 11}]
    (result / "job.json").write_text(json.dumps(record))
    return upload_id, job_id


def test_data_of_the_published_version_still_works(tmp_path):
    """Downloads and uploads of ca03051 are served and make way when old."""
    data = tmp_path / "data"
    upload_id, job_id = published_data(data)
    with running_app(data, data_max_mb=QUOTA_MB) as client:
        assert client.get(f"/api/jobs/{job_id}/files/0").content == b"solid model"
        analysis = client.post(f"/api/uploads/{upload_id}/analysis", json={})
        assert analysis.status_code == 200
        # A day of use is simulated by moving both folders into the past.
        age(data / "uploads" / upload_id, 30)
        age(data / "jobs" / job_id, 20)
        # Two clients at their share fill the folder; the old one gives way first.
        post(client, 7)
        post(visitor(client, "10.0.0.8"), 7)
        assert not (data / "uploads" / upload_id).exists()
