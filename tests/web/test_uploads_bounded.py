"""Stalled, trickling and too many uploads; driven at the ASGI interface."""
from __future__ import annotations

import asyncio  # drive the application directly
import contextlib  # the cancelled request
import json  # error bodies
from pathlib import Path  # data folder

import pytest  # fixtures and parameters

from relief_anything.runtime.settings import Settings
from relief_anything.units import MEGABYTE

# The modules under test and the application around them.
from relief_anything.web import bodies, routes_uploads
from relief_anything.web.app import create_app
from relief_anything.web.middleware import FORM_OVERHEAD

from .conftest import FAKES

STUCK_SECONDS = 20  # only a missing time limit lets a test reach this
FIRST_PIECE = (
    b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.png"\r\n\r\n'
)
COMPLETE_FORM = FIRST_PIECE + b"\r\n--x--\r\n"  # read to the end, but no picture


class Upload:
    """One request whose body the test feeds piece by piece."""

    def __init__(self, app, client: str = "127.0.0.1", path: str = "/api/uploads"):
        """Start the request.

        Args:
            app: Application.
            client: Address of the peer.
            path: Route.

        Returns:
            Nothing.
        """
        self.pieces: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []
        content_type = b"multipart/form-data; boundary=x"
        # Every other route takes JSON.
        if path != "/api/uploads":
            content_type = b"application/json"
        # What uvicorn would pass for this request.
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [(b"host", b"127.0.0.1"), (b"content-type", content_type)],
            "client": (client, 50000),
            "server": ("127.0.0.1", 8000),
        }

        async def send(message) -> None:
            """Keep the answer. Args: message. Returns: nothing."""
            self.sent.append(message)

        self.task = asyncio.create_task(app(scope, self.pieces.get, send))

    def feed(self, content: bytes, more: bool = True) -> None:
        """Send a piece of the body. Args: content, more. Returns: nothing."""
        message = {"type": "http.request", "body": content, "more_body": more}
        self.pieces.put_nowait(message)

    async def answer(self) -> tuple[int, str, dict]:
        """Wait for the end of the request.

        Returns:
            (status, error code, headers).
        """
        await asyncio.wait_for(self.task, STUCK_SECONDS)
        start = self.sent[0]
        content = b"".join(message.get("body", b"") for message in self.sent[1:])
        # Every refusal of the API has the same JSON shape.
        code = json.loads(content).get("error", {}).get("code", "")
        headers = {name.decode(): value.decode() for name, value in start["headers"]}
        return start["status"], code, headers


def application(data_dir: Path):
    """Build the application. Args: data_dir. Returns: ASGI application."""
    return create_app(Settings(data_dir=data_dir, rate_per_minute=10_000), FAKES)


@pytest.mark.parametrize("path", ["/api/uploads", "/api/jobs"])
def test_a_stalled_body_is_dropped(tmp_path, monkeypatch, path):
    """Silence ends the request, in front of both body parsers."""
    monkeypatch.setattr(bodies, "IDLE_SECONDS", 0.2)

    async def scenario():
        """Send one piece and then nothing. Returns: the answer."""
        upload = Upload(application(tmp_path / "data"), path=path)
        upload.feed(FIRST_PIECE)
        # Nothing more follows.
        return await upload.answer()

    status, code, headers = asyncio.run(scenario())
    # The stall is answered, and the connection is given up.
    assert (status, code) == (408, "busy")
    assert headers["connection"] == "close"
    # Nothing of the refused upload stays.
    assert not list((tmp_path / "data" / "uploads").iterdir())


def test_a_trickling_body_is_dropped(tmp_path, monkeypatch):
    """Pieces in time are not enough when the average speed stays tiny."""
    monkeypatch.setattr(bodies, "IDLE_SECONDS", 5.0)
    monkeypatch.setattr(bodies, "GRACE_SECONDS", 0.5)
    # The idle limit is far too long to fire here.

    # Only the speed rule can end this request before the test gives up.
    async def scenario():
        """Send one byte every 50 ms. Returns: the answer."""
        upload = Upload(application(tmp_path / "data"))
        upload.feed(FIRST_PIECE)
        # Never silent for long, yet far below the minimum speed.
        while not upload.task.done():
            upload.feed(b"x")
            await asyncio.sleep(0.05)
        # The server ended the request while pieces still arrived.
        return await upload.answer()

    assert asyncio.run(scenario())[:2] == (408, "busy")


def test_a_slow_but_steady_body_arrives(tmp_path, monkeypatch):
    """Longer than the grace time is fine above the minimum speed."""
    monkeypatch.setattr(bodies, "IDLE_SECONDS", 5.0)
    monkeypatch.setattr(bodies, "GRACE_SECONDS", 0.3)
    monkeypatch.setattr(bodies, "MIN_BYTES_PER_SECOND", 1024)

    async def scenario():
        """Send 4 KB every 100 ms for a second. Returns: the answer."""
        upload = Upload(application(tmp_path / "data"))
        upload.feed(FIRST_PIECE)
        # About 40 KB/s, forty times the patched minimum.
        for _ in range(10):
            upload.feed(bytes(4096))
            await asyncio.sleep(0.1)
        # The closing boundary completes the form.
        upload.feed(b"\r\n--x--\r\n", more=False)
        return await upload.answer()

    # The whole body was read; zeros are no picture.
    assert asyncio.run(scenario())[:2] == (415, "unsupported_type")


def test_a_steady_body_without_an_end_is_dropped(tmp_path, monkeypatch):
    """Above the minimum speed an upload still has a total time."""
    monkeypatch.setattr(bodies, "IDLE_SECONDS", 5.0)
    monkeypatch.setattr(bodies, "GRACE_SECONDS", 0.5)
    monkeypatch.setattr(bodies, "MIN_BYTES_PER_SECOND", 1)
    # The total is then little more than the half second of grace.
    monkeypatch.setattr(bodies, "FULL_BODY_BYTES_PER_SECOND", 10**12)

    async def scenario():
        """Send 4 KB every 50 ms and never finish. Returns: the answer."""
        upload = Upload(application(tmp_path / "data"))
        upload.feed(FIRST_PIECE)
        # Only the total time can end this request before the test gives up.
        for _ in range(STUCK_SECONDS * 20):
            if upload.task.done():
                break
            # Always in time and above the minimum speed.
            upload.feed(bytes(4096))
            await asyncio.sleep(0.05)
        # Ended by the server, or the wait below gives up.
        return await upload.answer()

    status, code, headers = asyncio.run(scenario())
    # The same answer as for a stalled body.
    assert (status, code, headers["connection"]) == (408, "busy", "close")


DEFAULT_BODY = 20 * MEGABYTE + FORM_OVERHEAD  # largest upload request by default


@pytest.mark.parametrize(
    ("bytes_per_second", "seconds", "arrives"),
    [
        # 1 Mbit/s: the whole body is there well inside the total time.
        (125_000, 169, True),
        # Just above the minimum speed: ended at the total time, not after 21 min.
        (17 * 1024, 241, False),
    ],
    ids=["1 Mbit/s", "trickle"],
)
def test_the_total_time_fits_a_slow_line(
    monkeypatch, bytes_per_second, seconds, arrives
):
    """20 MB at 1 Mbit/s arrive; a holder of places is cut off after 4 minutes."""
    clock = [0.0]  # simulated seconds
    sent = [0]
    # The reader takes its time from this clock.
    monkeypatch.setattr(bodies, "loop_time", lambda: clock[0])

    async def piece():
        """Deliver one second of the line. Returns: the ASGI message."""
        clock[0] += 1.0
        size = min(bytes_per_second, DEFAULT_BODY - sent[0])
        sent[0] += size
        # The last piece says so.
        more = sent[0] < DEFAULT_BODY
        return {"type": "http.request", "body": bytes(size), "more_body": more}

    async def read_all() -> bool:
        """Read the body to its end. Returns: False when it was cut off."""
        receive = bodies.bounded_receive(piece, DEFAULT_BODY)
        # Read like the form parser does, piece by piece.
        try:
            while (await receive())["more_body"]:
                pass
        except bodies.SlowBodyError:
            return False
        # Every byte arrived.
        return True

    assert (asyncio.run(read_all()), clock[0]) == (arrives, seconds)


@pytest.mark.parametrize(
    ("clients", "refused", "welcome"),
    [
        # One address fills its share, others still get in.
        (["10.0.0.1"] * 4, "10.0.0.1", "10.0.0.2"),
        # Every slot of the server is taken.
        ([f"10.0.0.{number}" for number in range(8)], "10.0.0.99", None),
    ],
    ids=["per client", "server"],
)
def test_simultaneous_uploads_are_bounded(tmp_path, clients, refused, welcome):
    """Unfinished bodies cannot pile up; finished ones free their slot."""

    async def scenario():
        """Fill the slots, probe, and finish. Returns: the answers."""
        app = application(tmp_path / "data")
        open_uploads = [Upload(app, client) for client in clients]
        # Let every request reach its first read.
        await asyncio.sleep(0.2)
        extra = await Upload(app, refused).answer()
        other = None
        # Another address still gets a slot while the server has one.
        if welcome:
            last = Upload(app, welcome)
            last.feed(COMPLETE_FORM, more=False)
            other = await last.answer()
        # Finishing the open uploads frees their slots.
        for upload in open_uploads:
            upload.feed(COMPLETE_FORM, more=False)
            await upload.answer()
        # The refused address now gets in.
        again = Upload(app, refused)
        again.feed(COMPLETE_FORM, more=False)
        # All three answers are judged outside.
        return extra, other, await again.answer()

    extra, other, again = asyncio.run(scenario())
    assert extra[:2] == (503, "busy") and extra[2]["retry-after"] == "5"
    # 415: the body was read, it just holds no picture.
    assert other is None or other[0] == 415
    assert again[0] == 415


async def places_usable(app) -> int:
    """Count how many of all places two fresh uploaders get.

    Args:
        app: Application.

    Returns:
        Uploads that were admitted and waited for their body.
    """
    uploads = [
        Upload(app, f"10.0.0.{1 + number // bodies.UPLOADS_PER_CLIENT}")
        for number in range(bodies.MAX_UPLOADS)
    ]
    # A refused upload is answered before the body; an admitted one waits.
    await asyncio.sleep(0.2)
    admitted = sum(not upload.task.done() for upload in uploads)
    # The body ends every request that still waits for it.
    for upload in uploads:
        upload.feed(COMPLETE_FORM, more=False)
        await upload.answer()
    return admitted


async def failing_upload(app) -> None:
    """Send a whole body to a route that breaks. Args: app. Returns: nothing."""
    upload = Upload(app, "10.0.0.1")
    upload.feed(COMPLETE_FORM, more=False)
    assert (await upload.answer())[0] == 500


async def disconnected_upload(app) -> None:
    """Leave in the middle of the body. Args: app. Returns: nothing."""
    upload = Upload(app, "10.0.0.1")
    upload.feed(FIRST_PIECE)
    upload.pieces.put_nowait({"type": "http.disconnect"})
    # The answer goes nowhere; only the end of the request matters.
    await asyncio.wait_for(upload.task, STUCK_SECONDS)


async def cancelled_upload(app) -> None:
    """Have the server give up a request. Args: app. Returns: nothing."""
    upload = Upload(app, "10.0.0.1")
    upload.feed(FIRST_PIECE)
    # Cancelled while it waits for the rest of the body.
    await asyncio.sleep(0.05)
    upload.task.cancel()
    # The cancellation is the expected end.
    with contextlib.suppress(asyncio.CancelledError):
        await upload.task


@pytest.mark.parametrize(
    "ending", [failing_upload, disconnected_upload, cancelled_upload]
)
def test_an_upload_frees_its_place_however_it_ends(tmp_path, monkeypatch, ending):
    """A broken route, a lost client or a cancelled request keep no place."""

    def full_disk(*_args):
        """Break like a full disk does. Returns: never."""
        raise OSError(28, "No space left on device")

    async def scenario() -> int:
        """End more uploads badly than one client has places.

        Returns:
            Places that can still be used.
        """
        app = application(tmp_path / "data")
        with monkeypatch.context() as broken:
            if ending is failing_upload:
                broken.setattr(routes_uploads, "store_upload", full_disk)
            # One more than one address may hold at once.
            for _ in range(bodies.UPLOADS_PER_CLIENT + 1):
                await ending(app)
        return await places_usable(app)

    assert asyncio.run(scenario()) == bodies.MAX_UPLOADS
