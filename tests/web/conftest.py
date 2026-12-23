"""Shared fixtures of the web tests: fake backends, images and process checks."""
from __future__ import annotations

import io  # images in memory
import os  # process checks
import sys  # make the fakes importable, also in spawned workers
import time  # waiting for processes to end
from pathlib import Path  # fake and image paths

import pytest  # fixtures
from PIL import Image, ImageDraw  # test images drawn by code

sys.path.insert(0, str(Path(__file__).parent / "fakes"))

from relief_anything.build import Backends  # noqa: E402 - after the path set-up

FAKES = Backends(
    engine="fake_engine", export="fake_export", photo_ai="fake_photo_ai"
)


def draw_logo(size: int = 400) -> Image.Image:
    """Draw a three-colour test logo.

    Args:
        size: Edge length in pixels.

    Returns:
        RGBA image with a transparent border.
    """
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    pen = ImageDraw.Draw(image)
    edge = size // 10
    # A disc, a square and a bar in three clear colours.
    pen.ellipse((edge, edge, size - edge, size - edge), fill=(20, 40, 120, 255))
    pen.rectangle((size // 3, size // 3, 2 * size // 3, 2 * size // 3), (250, 200, 0))
    pen.line((edge * 2, size // 2, size - edge * 2, size // 2), (240, 240, 240), edge)
    return image


def image_bytes(image: Image.Image, image_format: str = "PNG") -> bytes:
    """Encode an image.

    Args:
        image: Picture to encode.
        image_format: PIL format name.

    Returns:
        File content.
    """
    buffer = io.BytesIO()
    if image_format == "JPEG":
        image = image.convert("RGB")
    # Encode into the buffer instead of a file.
    image.save(buffer, image_format)
    return buffer.getvalue()


def is_alive(pid: int) -> bool:
    """Tell whether a process still runs (zombies count as ended).

    Args:
        pid: Process id.

    Returns:
        True while the process executes.
    """
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        # Gone before, or while, the file was read.
        return False
    # A zombie has ended and only waits to be reaped.
    return state != "Z"


def wait_until(condition, timeout: float = 20.0) -> None:
    """Poll until a condition holds.

    Args:
        condition: Function without arguments.
        timeout: Seconds before the test fails.

    Returns:
        Nothing.
    """
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not reached in time"
        # Short pauses keep the tests quick.
        time.sleep(0.05)


def recorded_pids(folder: Path, prefix: str) -> list[int]:
    """Read the process ids the fake engine left behind.

    Args:
        folder: FAKE_ENGINE_PID_DIR.
        prefix: "worker", "grandchild" or "build".

    Returns:
        Process ids.
    """
    return [int(path.name.rsplit("-", 1)[1]) for path in folder.glob(f"{prefix}-*")]


@pytest.fixture
def logo_path(tmp_path: Path) -> Path:
    """Provide the test logo as PNG file."""
    path = tmp_path / "logo.png"
    path.write_bytes(image_bytes(draw_logo()))
    return path


@pytest.fixture
def pid_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Folder where the fake engine records its process ids."""
    folder = tmp_path / "pids"
    folder.mkdir()
    monkeypatch.setenv("FAKE_ENGINE_PID_DIR", str(folder))
    # Empty at the start of every test.
    return folder


@pytest.fixture
def fault_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """File whose text switches the fault, also in already running workers."""
    path = tmp_path / "fault"
    monkeypatch.setenv("FAKE_ENGINE_FAULT_FILE", str(path))
    # Without content the fake behaves well.
    return path


@pytest.fixture(autouse=True)
def _no_fault(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with a well-behaved fake engine and no RELIEF_* settings."""
    for name in list(os.environ):
        if name.startswith(("FAKE_ENGINE_", "FAKE_PHOTO_AI_", "RELIEF_")):
            monkeypatch.delenv(name)
