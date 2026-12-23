"""Test double of relief_anything.photo_ai: a fixed oval as subject, with faults.

Usage: pass ``Backends(..., photo_ai="fake_photo_ai")`` and set the model path to
any existing file. FAKE_PHOTO_AI_FAULT (crash, kill, memory, hang, no_subject,
error, bug) or the text of FAKE_PHOTO_AI_FAULT_FILE chooses a fault,
FAKE_PHOTO_AI_DELAY makes a run slow, and every run leaves ``cutout-<pid>`` in
FAKE_ENGINE_PID_DIR. Needs no model runtime.
"""
from __future__ import annotations

import os  # faults and process ids
import signal  # the kernel's out-of-memory kill
import time  # slow and hanging runs
from pathlib import Path  # files

import numpy as np  # alpha channel
from fake_engine import SECRET_PATH, load_image  # same decoding as the fake
from PIL import Image  # PNG writer

from relief_anything.contracts import ReliefError


def available(model_path=None) -> bool:
    """Tell whether the "model" is there.

    Args:
        model_path: Model file.

    Returns:
        True when the file exists.
    """
    return bool(model_path) and Path(model_path).is_file()


def _fault(fault: str) -> None:
    """Misbehave as asked.

    Args:
        fault: Name of the fault, "" for none.

    Returns:
        Nothing when no fault is chosen.
    """
    if fault == "crash":
        os._exit(3)
    if fault == "kill":
        # What the kernel does when the machine runs out of memory.
        os.kill(os.getpid(), signal.SIGKILL)
    if fault == "error":
        raise ReliefError("not_enough_memory", SECRET_PATH)
    if fault == "bug":
        # An unexpected error with a path that must not leak.
        raise RuntimeError(f"failed in {SECRET_PATH}")
    if fault == "memory":
        # Touch the pages so that the resident size really grows.
        hoard = []
        while True:
            hoard.append(np.ones(8_000_000))
            time.sleep(0.02)
    # Only the time limit or a cancel end this run.
    if fault == "hang":
        time.sleep(600)


def cut_out(
    source: Path,
    target: Path,
    progress,
    model_path=None,
    memory_mb: int | None = None,
    threads: int = 0,
) -> tuple[str, ...]:
    """Keep an oval in the middle of the picture and make the rest transparent.

    Args:
        source: Image file.
        target: PNG to write.
        progress: Progress callback.
        model_path: Unused model file.
        memory_mb: Unused.
        threads: Unused.

    Returns:
        () or the warning of the chosen fault.
    """
    pid_dir = os.environ.get("FAKE_ENGINE_PID_DIR")
    if pid_dir:
        # Tests count the runs and look for the process.
        (Path(pid_dir) / f"cutout-{os.getpid()}").touch()
    progress(0.15, "subject_model")
    time.sleep(float(os.environ.get("FAKE_PHOTO_AI_DELAY", "0")))
    fault = os.environ.get("FAKE_PHOTO_AI_FAULT", "")
    # A running server keeps its environment, so the browser check uses a file.
    switch = Path(os.environ.get("FAKE_PHOTO_AI_FAULT_FILE", "/nonexistent"))
    if switch.is_file():
        fault = switch.read_text().strip()
    # Faults strike after the progress, like a failing model.
    _fault(fault)
    if fault == "no_subject":
        return ("no_subject_found",)
    # Decode exactly as the fake engine will.
    pixels = load_image(source)
    height, width = pixels.shape[:2]
    rows, columns = np.ogrid[:height, :width]
    # An oval that leaves the corners of the picture outside.
    across = (columns - width / 2) / (width * 0.3)
    down = (rows - height / 2) / (height * 0.3)
    pixels[..., 3] = np.where(across**2 + down**2 <= 1, pixels[..., 3], 0)
    Image.fromarray(pixels).save(target, "PNG")
    # Success has no warnings.
    return ()
