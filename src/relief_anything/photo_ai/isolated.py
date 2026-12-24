"""Run a cut-out in its own short-lived process with time and memory limits.

Usage: ``codes = run_cut_out(source, target, settings=settings, backends=backends)``.
Web server and command line use this, so a crash, a hang or an out-of-memory
kill ends only that process and arrives as an error code.
"""
from __future__ import annotations

import threading  # cancel event
from pathlib import Path  # files

from relief_anything.build import Backends, load_backend
from relief_anything.contracts import ProgressCallback, ReliefError
from relief_anything.runtime import resources  # usable cores
from relief_anything.runtime.processes import Limits, run_isolated
from relief_anything.runtime.settings import Settings

OUTPUT_FILE_MB = 64  # largest cut-out PNG: 3000 x 3000 RGBA is 36 MB raw
# The allocators of the runtime reserve more address space than they use.
DATA_FACTOR = 2


def cut_out_task(
    report: ProgressCallback,
    backends: Backends,
    source: Path,
    target: Path,
    settings: Settings,
    threads: int,
) -> tuple[str, ...]:
    """Cut out in the worker process.

    Args:
        report: Progress callback.
        backends: Module name of the photo model package.
        source: Image file.
        target: PNG to write.
        settings: Model file and memory need.
        threads: Cores of the run.

    Returns:
        Warning codes of photo_ai.cut_out.
    """
    backend = load_backend(backends.photo_ai)
    return backend.cut_out(
        source,
        target,
        report,
        settings.photo_ai_model,
        settings.photo_ai_memory_mb,
        threads,
    )


def subject_available(settings: Settings, backends: Backends) -> bool:
    """Tell whether the cut-out is switched on and installed.

    Args:
        settings: Model file; an empty one switches the feature off.
        backends: Module name of the photo model package.

    Returns:
        True when a cut-out can be run.
    """
    if not settings.photo_ai_model:
        return False
    backend = load_backend(backends.photo_ai)
    # The model package checks its file and its runtime.
    return backend.available(settings.photo_ai_model)


def run_cut_out(
    source: Path,
    target: Path,
    *,
    settings: Settings,
    backends: Backends,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> tuple[str, ...]:
    """Cut out a subject without risking the calling process.

    Args:
        source: Image file.
        target: PNG to write.
        settings: Model file, memory, time limit and cores.
        backends: Module name of the photo model package.
        on_progress: Called as (fraction, step), or None.
        cancel: Event that ends the process when set, or None.

    Returns:
        Warning codes of photo_ai.cut_out.

    Raises:
        ReliefError: ai_unavailable, not_enough_memory, time_limit,
            worker_crashed, cancelled or an image error.
    """
    limits = Limits(
        timeout_s=settings.photo_ai_timeout_s,
        memory_mb=settings.photo_ai_memory_mb,
        file_mb=OUTPUT_FILE_MB,
        data_factor=DATA_FACTOR,
    )
    threads = resources.worker_count(settings.workers)
    arguments = (backends, source, target, settings, threads)
    try:
        return run_isolated(
            cut_out_task,
            arguments,
            limits,
            threads=threads,
            on_progress=on_progress,
            cancel=cancel,
        )
    except ReliefError as error:
        # Exceeding the limit and the kernel's kill mean the same to the user.
        if error.code == "memory_limit":
            reason = f"the model run ran out ({error.detail or 'memory watch'})"
            raise ReliefError("not_enough_memory", reason) from error
        raise
