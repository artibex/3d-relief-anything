"""Workers offer themselves to the kernel's out-of-memory killer before the server."""
from __future__ import annotations

import threading  # stop event of the warm worker
from pathlib import Path  # kernel file

# The two ways a worker is started.
from relief_anything.runtime.processes import Limits, run_isolated
from relief_anything.web.warm import WarmWorker

HIGHEST = 1000  # oom_score_adj of a process the kernel takes first


def read_oom_score(_report) -> int:
    """Read the score of the process that runs this task.

    Args:
        _report: Unused progress callback.

    Returns:
        The value of oom_score_adj.
    """
    return int(Path("/proc/self/oom_score_adj").read_text())


def test_one_off_workers_raise_their_score():
    """Builds, their variant processes and cut-outs start this way."""
    before = read_oom_score(None)
    # Run in a spawned process, as a build is.
    assert run_isolated(read_oom_score, (), Limits(timeout_s=60)) == HIGHEST
    # The server itself keeps its own score.
    assert read_oom_score(None) == before


def test_warm_workers_raise_their_score():
    """Analysis and previews run in the warm workers."""
    worker = WarmWorker(Limits(timeout_s=60, memory_mb=2000), threads=1)
    # The process must be ended however the call turns out.
    try:
        outcome = worker.call(read_oom_score, (), threading.Event())
    finally:
        worker.close()
    assert outcome == ("done", HIGHEST)
