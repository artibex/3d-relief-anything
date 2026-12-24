"""The surface route behind the live 3D view and the warm workers that serve it."""
from __future__ import annotations

import gzip  # compressed answer
import json  # header of the binary form
import struct  # header length
from concurrent.futures import ThreadPoolExecutor  # overlapping requests

import numpy as np  # pixel arrays
import pytest  # parameters

from relief_anything.web import warm

from .conftest import is_alive, recorded_pids, release, wait_until
from .test_api import error_code, relief_request, running_app, upload


def decode(body: bytes) -> tuple[dict, np.ndarray, np.ndarray]:
    """Read the binary surface like the page does.

    Args:
        body: Answer of the route.

    Returns:
        (header, levels, texture).
    """
    assert body[:4] == b"RLS1"
    length = struct.unpack("<I", body[4:8])[0]
    header = json.loads(body[8 : 8 + length])
    # The header tells the shape of both arrays.
    shape = (header["height"], header["width"])
    pixels = np.frombuffer(body, np.uint8, offset=8 + length)
    # Levels first, then the texture, and nothing after them.
    assert pixels.size == 2 * shape[0] * shape[1] and (8 + length) % 4 == 0
    levels, texture = np.split(pixels, 2)
    return header, levels.reshape(shape), texture.reshape(shape)


def surface(client, uploaded: dict, **changes):
    """Ask for the surface of the "swap" variant.

    Args:
        client: Test client.
        uploaded: Answer of the upload.
        changes: Request fields.

    Returns:
        The response.
    """
    body = {"request": relief_request(uploaded, **changes), "variant": "swap"}
    return client.post(f"/api/uploads/{uploaded['id']}/surface", json=body)


def workers(pid_dir) -> set[int]:
    """Processes that ran a task of the fake engine.

    Args:
        pid_dir: Folder of the recorded ids.

    Returns:
        Process ids.
    """
    return set(recorded_pids(pid_dir, "worker"))


def test_surface_has_header_and_arrays(tmp_path):
    """Heights, colours and both pixel arrays arrive, compressed on the wire."""
    with running_app(tmp_path / "data") as client:
        uploaded = upload(client).json()
        response = surface(client, uploaded, long_sides_mm=[100], relief_scale=2)
        # A successful, compressed answer.
        assert response.status_code == 200, response.text
        assert response.headers["content-encoding"] == "gzip"
        header, levels, texture = decode(response.content)
    assert max(header["size_mm"]) == pytest.approx(100)
    # Levels are sorted from the base upwards.
    assert header["tops_mm"] == sorted(header["tops_mm"])
    assert len(header["level_filaments"]) == len(header["tops_mm"])
    # Outside pixels are marked, inside pixels name a level.
    assert set(np.unique(levels)) <= {*range(len(header["tops_mm"])), 255}
    assert texture.max() > 0 and len(header["filament_hexes"]) >= 3


def test_surface_without_gzip(tmp_path):
    """A client that does not accept gzip gets the plain body."""
    with running_app(tmp_path / "data") as client:
        uploaded = upload(client).json()
        body = {"request": relief_request(uploaded), "variant": "two"}
        # Ask without accepting compression.
        response = client.post(
            f"/api/uploads/{uploaded['id']}/surface",
            json=body,
            headers={"accept-encoding": "identity"},
        )
    assert "content-encoding" not in response.headers
    assert decode(response.content)[0]["level_filaments"] == [0, 1]
    assert gzip.compress(response.content)


@pytest.mark.parametrize(
    "changes",
    [
        {"relief_scale": 0.5},
        {"relief_scale": 3.5},
        {"texture_mm": 2},
        {"texture_mm": -0.1},
        {"texture": True},
    ],
)
def test_surface_bounds(tmp_path, changes):
    """The new fields have limits and the old switch is gone."""
    with running_app(tmp_path / "data") as client:
        uploaded = upload(client).json()
        assert error_code(surface(client, uploaded, **changes)) == "invalid_request"


def test_worker_is_reused_and_recycled(tmp_path, pid_dir, monkeypatch):
    """One process serves many calls and is replaced after its share."""
    monkeypatch.setattr(warm, "MAX_CALLS", 4)
    with running_app(tmp_path / "data", parallel_previews=1) as client:
        uploaded = upload(client).json()
        for _ in range(3):
            assert surface(client, uploaded).status_code == 200
        # Upload and three surfaces ran in the same process.
        first = workers(pid_dir)
        assert len(first) == 1
        assert surface(client, uploaded).status_code == 200
        assert len(workers(pid_dir)) == 2
        # The retired process is gone.
        wait_until(lambda: not is_alive(next(iter(first))), 5)


@pytest.mark.parametrize(
    ("fault", "code"),
    [
        ("crash", "worker_crashed"),
        ("hang", "time_limit"),
        ("memory", "memory_limit"),
        # The worker survives and answers, but its state can no longer be trusted.
        ("bug", "internal_error"),
    ],
)
def test_failed_worker_is_replaced(tmp_path, pid_dir, fault_file, fault, code):
    """A crash, a limit or an unexpected error costs one worker; the next call works."""
    # On a busy machine starting a worker alone takes seconds, so only the endless
    # calculation gets a short limit; it still leaves time for the replacement.
    timeout = 15 if fault == "hang" else 60
    limits = {"preview_timeout_s": timeout, "preview_memory_mb": 1024}
    with running_app(tmp_path / "data", parallel_previews=1, **limits) as client:
        uploaded = upload(client).json()
        # Remember the worker that is about to fail.
        old = workers(pid_dir)
        fault_file.write_text(fault)
        assert error_code(surface(client, uploaded)) == code
        wait_until(lambda: not any(map(is_alive, old)), 5)
        # The fault is over for the replacement.
        fault_file.write_text("")
        assert surface(client, uploaded).status_code == 200
        assert len(workers(pid_dir)) == 2


def test_waiting_request_is_superseded(tmp_path, fault_file, pid_dir):
    """Of two waiting calls of one upload only the newest is computed."""
    with running_app(tmp_path / "data", parallel_previews=1) as client:
        uploaded = upload(client).json()
        tickets = client.app.state.services.previews.tickets
        # From now on a file in pid_dir means: a worker has read the fault.
        for record in pid_dir.iterdir():
            record.unlink()
        fault_file.write_text("wait")
        with ThreadPoolExecutor() as pool:
            # The first call holds the only worker until it is released.
            running = pool.submit(surface, client, uploaded)
            wait_until(lambda: any(pid_dir.iterdir()))
            older = pool.submit(surface, client, uploaded)
            wait_until(lambda: len(tickets) == 2)
            # Only the newest of the waiting calls must still work.
            newest = pool.submit(surface, client, uploaded)
            # Both are still waiting; the first call still runs.
            wait_until(lambda: any(ticket.superseded for ticket in list(tickets)))
            assert not running.done()
            release(fault_file)
            # The older one is answered without being computed.
            assert error_code(older.result()) == "superseded"
            codes = [call.result().status_code for call in (running, newest)]
        # The newest one was computed after the held one.
        assert codes == [200, 200]


def answered_sizes(calls: list) -> set:
    """Check every answered picture against the size that was asked for.

    Args:
        calls: Pairs of (wanted long side, future of the response).

    Returns:
        The sizes that got a picture of their own.
    """
    answered = set()
    for size, call in calls:
        response = call.result()
        # A superseded call is fine, a foreign answer is not.
        if response.status_code == 200:
            assert max(decode(response.content)[0]["size_mm"]) == size
            answered.add(size)
    return answered


def test_uploads_do_not_mix(tmp_path):
    """One warm worker answers every user with the picture of their upload."""
    with running_app(tmp_path / "data", parallel_previews=1) as client:
        first, second = upload(client).json(), upload(client).json()
        with ThreadPoolExecutor(8) as pool:
            calls = [
                (size, pool.submit(surface, client, up, long_sides_mm=[size]))
                for up, size in [(first, 60), (second, 90)] * 3
            ]
            # Both uploads were really served at least once.
            assert answered_sizes(calls) == {60, 90}


def test_sliders_do_not_hit_the_rate_limit(tmp_path):
    """Live routes have their own, larger budget."""
    with running_app(tmp_path / "data", rate_per_minute=20) as client:
        uploaded = upload(client).json()
        codes = {surface(client, uploaded).status_code for _ in range(60)}
    # Not a single refusal among sixty calls.
    assert codes == {200}
