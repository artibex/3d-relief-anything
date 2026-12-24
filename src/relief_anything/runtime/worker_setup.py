"""What a worker process does to itself before it starts its task.

Usage: ``watch_parent(parent_pid, True); apply_limits(limits, threads)``. Both the
one-off workers of ``processes`` and the warm workers of ``web.warm`` start this way.

This module must not import numpy at the top: a worker sets its thread limits
before the first import of a numeric library.
"""
from __future__ import annotations

import os  # process groups and environment
import resource  # per-process memory and file limits
import signal  # forced kill
import threading  # parent watchdog
import time  # pauses of the watchdog
from contextlib import suppress  # best effort setting
from dataclasses import dataclass  # limit record
from pathlib import Path  # kernel file

from relief_anything.units import MEGABYTE  # bytes per megabyte

# Environment variables that size the thread pools of OpenMP, BLAS and OpenCV.
THREAD_VARIABLES = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "OPENCV_FOR_THREADS_NUM",
)
PARENT_CHECK_SECONDS = 0.5  # how fast orphans notice their loss
OOM_SCORE_PATH = Path("/proc/self/oom_score_adj")  # who the kernel kills first
WORKER_OOM_SCORE = 1000  # the highest score: workers go before the server


@dataclass(frozen=True)
class Limits:
    """Bounds of one supervised run; 0 means unlimited."""

    timeout_s: float = 0
    memory_mb: int = 0  # resident memory of all workers and their children
    file_mb: int = 0  # largest file a worker may write
    data_factor: int = 4  # kernel limit / memory_mb; threads reserve unused memory


def watch_parent(parent_pid: int, own_group: bool) -> None:
    """End this worker when the process that started it has gone.

    Args:
        parent_pid: Process id of the supervisor.
        own_group: True when this worker leads a process group.

    Returns:
        Nothing; a daemon thread does the watching.
    """

    def watch() -> None:
        """Wait for the parent to disappear and leave.

        Returns:
            Never; the process ends.
        """
        while os.getppid() == parent_pid:
            time.sleep(PARENT_CHECK_SECONDS)
        # A group leader takes its grandchildren with it.
        if own_group:
            os.killpg(0, signal.SIGKILL)
        os._exit(1)

    threading.Thread(target=watch, daemon=True).start()


def offer_to_the_oom_killer() -> None:
    """Under memory pressure the kernel shall take this worker, not the server.

    Children inherit the score.

    Returns:
        Nothing; a kernel without the file is left alone.
    """
    with suppress(OSError):
        OOM_SCORE_PATH.write_text(str(WORKER_OOM_SCORE))


def apply_limits(limits: Limits, threads: int) -> None:
    """Set resource limits and thread pool sizes of the current worker.

    Args:
        limits: Bounds of the run.
        threads: Cores this worker may use.

    Returns:
        Nothing.
    """
    offer_to_the_oom_killer()
    # Libraries read these when they are imported, which happens later.
    for name in THREAD_VARIABLES:
        os.environ[name] = str(threads)
    # A crashed worker must not write a core dump into the data folder.
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    wanted = {
        resource.RLIMIT_DATA: limits.memory_mb * limits.data_factor,
        resource.RLIMIT_FSIZE: limits.file_mb,
    }
    for kind, megabytes in wanted.items():
        if not megabytes:
            continue
        hard = resource.getrlimit(kind)[1]
        # Limits are given in bytes.
        bytes_wanted = megabytes * MEGABYTE
        # A lower hard limit of the host wins over the setting.
        if hard != resource.RLIM_INFINITY:
            bytes_wanted = min(bytes_wanted, hard)
        resource.setrlimit(kind, (bytes_wanted, hard))
    # An oversized file then raises OSError instead of killing the process.
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
