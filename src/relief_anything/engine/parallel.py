"""Small shared helpers for running independent steps on several cores.

Usage: ``thread_map(func, items, workers)`` for array work that releases
the interpreter lock, ``worker_map`` (processes) for work that does not.
Results keep the order of the items, so they do not depend on the number
of workers.
"""
import ctypes  # parent death signal
import multiprocessing  # spawn context
import os  # thread limits of the libraries
import signal  # which signal ends an orphan
import sys  # platform check
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager  # pool lifetime

import cv2  # its own thread pool must be capped

# libraries read these variables when a child process starts
THREAD_VARIABLES = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS",
                    "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS")
PR_SET_PDEATHSIG = 1  # Linux: signal a child when its parent dies


def limit_threads(workers: int) -> None:
    """Cap the image library's own thread pool.

    Args:
        workers: Cores this process may use.

    Returns:
        None.
    """
    cv2.setNumThreads(max(1, int(workers)))  # no oversubscription


def thread_map(func, items, workers: int) -> list:
    """Apply a function to every item, on threads when allowed.

    Args:
        func: Function of one item.
        items: Iterable of items.
        workers: Cores that may be used.

    Returns:
        Results in item order.
    """
    items = list(items)  # length is needed
    count = min(max(1, workers), len(items))  # no idle threads
    if count <= 1:  # plain loop, easier to debug
        return [func(item) for item in items]
    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(func, items))  # order preserved


def _start_worker(threads: int) -> None:
    """Prepare a worker process.

    Args:
        threads: Cores of this worker.

    Returns:
        None.
    """
    limit_threads(threads)  # share of the cores
    if sys.platform.startswith("linux"):  # cancelling must end the tree
        libc = ctypes.CDLL(None, use_errno=True)  # already loaded libc
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)


@contextmanager
def worker_map(jobs: int, workers: int):
    """Offer a map function that runs independent jobs on several cores.

    One pool serves all calls inside the block, so the start-up cost is
    paid once.

    Args:
        jobs: Number of jobs that can run side by side.
        workers: Cores that may be used.

    Yields:
        ``run(func, items) -> list`` in item order; ``func`` must be a
        module level function. The processes are not daemonic and die
        with their parent.
    """
    count = min(max(1, workers), jobs)  # one process per job at most
    if count <= 1:  # no start-up cost
        yield lambda func, items: [func(item) for item in items]
        return
    share = max(1, workers // count)  # cores inside each process
    saved = {name: os.environ.get(name) for name in THREAD_VARIABLES}
    os.environ.update(dict.fromkeys(THREAD_VARIABLES, str(share)))
    try:  # spawn: forking a threaded server can deadlock
        context = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(
                max_workers=count, mp_context=context,
                initializer=_start_worker, initargs=(share,)) as pool:
            # map keeps the order of the items
            yield lambda func, items: list(pool.map(func, items))
    finally:  # leave the caller's environment as it was
        for name, value in saved.items():
            if value is None:  # it was not set before
                os.environ.pop(name, None)
            else:  # restore the old limit
                os.environ[name] = value
