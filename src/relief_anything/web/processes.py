"""Run functions in spawned process trees with limits, progress and cancel.

Usage: ``results = supervise([Task(function, args)], Limits(timeout_s=60))``. The
function gets a ``report(fraction, step)`` callback as first argument. Each task
runs in its own process; a failure, a cancel or an exceeded limit ends all of
them together with every process they started.

This module must not import numpy at the top: a worker sets its thread limits
before the first import of a numeric library.
"""
from __future__ import annotations

import math  # "no deadline" value
import multiprocessing  # spawn context and pipes
import os  # process groups and environment
import pickle  # task payload, loaded after the thread limits are set
import resource  # per-process memory and file limits
import signal  # forced kill
import threading  # parent watchdog and cancel events
import time  # deadlines
import traceback  # unexpected errors go to the server log
from collections import defaultdict, deque  # process tree and task queue
from collections.abc import Callable  # types of callbacks
from contextlib import suppress  # processes that are already gone
from dataclasses import dataclass  # task and limit records
from multiprocessing.connection import wait  # sleep until a worker speaks

# Environment variables that size the thread pools of OpenMP, BLAS and OpenCV.
THREAD_VARIABLES = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "OPENCV_FOR_THREADS_NUM",
)
MEGABYTE = 1024 * 1024  # bytes per megabyte
POLL_SECONDS = 0.1  # reaction time for cancel and time limit
MEMORY_CHECK_SECONDS = 0.25  # reading /proc costs more than a poll
EXIT_GRACE_SECONDS = 5.0  # time to leave after the result was sent
PARENT_CHECK_SECONDS = 0.5  # how fast orphans notice their loss


@dataclass(frozen=True)
class Task:
    """A picklable module-level function with its arguments."""

    target: Callable  # called as target(report, *args)
    args: tuple = ()
    threads: int = 1  # size of the numeric thread pools in the worker


@dataclass(frozen=True)
class Limits:
    """Bounds of one supervised run; 0 means unlimited."""

    timeout_s: float = 0
    memory_mb: int = 0  # resident memory of all workers and their children
    file_mb: int = 0  # largest file a worker may write
    data_factor: int = 4  # kernel limit / memory_mb; threads reserve unused memory


def process_tree(root_pid: int) -> list[int]:
    """List a process and all of its descendants.

    Args:
        root_pid: First process of the tree.

    Returns:
        Process ids, the root first.
    """
    children: dict[int, list[int]] = defaultdict(list)
    for entry in os.listdir("/proc"):
        # Only numeric entries are processes; others may vanish while reading.
        if not entry.isdigit():
            continue
        with suppress(OSError, IndexError, ValueError):
            with open(f"/proc/{entry}/stat", "rb") as stat_file:
                # The command name may contain blanks, so split after its bracket.
                parent = int(stat_file.read().rsplit(b")", 1)[1].split()[1])
            children[parent].append(int(entry))
    tree = [root_pid]
    for pid in tree:  # the list grows while it is walked
        tree.extend(children.get(pid, []))
    return tree


def resident_mb(pids: list[int]) -> int:
    """Add up the resident memory of processes.

    Args:
        pids: Processes to measure.

    Returns:
        Megabytes; processes that have ended count as 0.
    """
    pages = 0
    for pid in pids:
        with suppress(OSError, IndexError, ValueError):
            # The second number is the resident set in pages.
            with open(f"/proc/{pid}/statm", "rb") as statm_file:
                pages += int(statm_file.read().split()[1])
    return pages * resource.getpagesize() // MEGABYTE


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


def apply_limits(limits: Limits, threads: int) -> None:
    """Set resource limits and thread pool sizes of the current worker.

    Args:
        limits: Bounds of the run.
        threads: Cores this worker may use.

    Returns:
        Nothing.
    """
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


def run_task(payload: bytes, report: Callable) -> tuple:
    """Execute the pickled task and turn the outcome into a message.

    Args:
        payload: Pickled (target, args) pair.
        report: Progress callback of this worker.

    Returns:
        ("done", result) or ("error", code, detail).
    """
    from relief_anything.contracts import ReliefError  # imports numpy

    try:
        target, args = pickle.loads(payload)  # noqa: S301 - data of our parent
        return ("done", target(report, *args))
    except ReliefError as error:
        return ("error", error.code, error.detail)
    except MemoryError:
        return ("error", "memory_limit", "")
    except BaseException as error:  # the parent must learn about every failure
        traceback.print_exc()
        # OpenCV reports a failed allocation with its own exception type.
        if "Insufficient memory" in str(error):
            return ("error", "memory_limit", "")
        return ("error", "internal_error", type(error).__name__)


def _worker_main(connection, parent_pid, own_group, limits, threads, payload) -> None:
    """Entry point of a spawned worker process.

    Args:
        connection: Sending end of the pipe to the supervisor.
        parent_pid: Process id of the supervisor.
        own_group: True to lead a new process group.
        limits: Bounds of the run.
        threads: Cores this worker may use.
        payload: Pickled (target, args) pair.

    Returns:
        Nothing; the outcome is sent through the pipe.
    """
    # The group lets the supervisor kill everything this worker starts.
    if own_group:
        os.setsid()
    watch_parent(parent_pid, own_group)
    apply_limits(limits, threads)

    def report(fraction: float, step: str) -> None:
        """Forward progress to the supervisor.

        Args:
            fraction: Share done, 0 to 1.
            step: Stable key of the current step.

        Returns:
            Nothing.
        """
        connection.send(("progress", float(fraction), str(step)))

    connection.send(run_task(payload, report))
    connection.close()


def kill_process(process, own_group: bool) -> None:
    """End a started process together with everything it started.

    Args:
        process: multiprocessing process object.
        own_group: True when it leads a process group.

    Returns:
        Nothing; the process is reaped.
    """
    pid = process.pid or 0
    if process.is_alive():
        # Collect descendants first: a dead parent would orphan them.
        for member in reversed(process_tree(pid)):
            with suppress(ProcessLookupError, PermissionError):
                os.kill(member, signal.SIGKILL)
    # The group also holds stragglers whose parent is already gone.
    if own_group:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(pid, signal.SIGKILL)
    process.join(EXIT_GRACE_SECONDS)


class _Worker:
    """Supervisor side of one worker process."""

    def __init__(self, task: Task, limits: Limits, own_group: bool) -> None:
        """Start the process.

        Args:
            task: Function to run.
            limits: Bounds of the run.
            own_group: True to put the worker into its own process group.

        Returns:
            Nothing.
        """
        context = multiprocessing.get_context("spawn")
        self.connection, sending_end = context.Pipe(duplex=False)
        self.own_group = own_group
        self.closed = False  # set when the worker end of the pipe is gone
        # Pickled here so the child can limit its threads before importing.
        payload = pickle.dumps((task.target, task.args))
        arguments = (sending_end, os.getpid(), own_group, limits, task.threads, payload)
        # Not daemonic, because a build starts further processes.
        self.process = context.Process(target=_worker_main, args=arguments)
        self.process.start()
        self.pid = self.process.pid or 0  # set once started
        sending_end.close()

    def messages(self) -> list[tuple]:
        """Read everything the worker has sent so far.

        Returns:
            Messages in sending order.
        """
        received = []
        while not self.closed and self.connection.poll():
            try:
                # A closed pipe shows up as EOF.
                received.append(self.connection.recv())
            except (EOFError, OSError):
                self.closed = True
        return received

    def has_died(self) -> bool:
        """Tell whether the worker ended without delivering a result.

        Returns:
            True when nothing more will arrive.
        """
        if self.closed:
            return True
        return not self.process.is_alive() and not self.connection.poll()

    def death_code(self) -> str:
        """Name the reason of an unexpected end.

        Returns:
            Error code for the user interface.
        """
        self.process.join(EXIT_GRACE_SECONDS)
        # Only the kernel's out-of-memory killer sends SIGKILL on its own.
        if self.process.exitcode == -signal.SIGKILL:
            return "memory_limit"
        return "worker_crashed"

    def kill(self) -> None:
        """End the worker and everything it started.

        Returns:
            Nothing; the process is reaped.
        """
        kill_process(self.process, self.own_group)
        # Free the pipe of this worker.
        self.connection.close()

    def finish(self) -> None:
        """Let a successful worker leave, then clean up.

        Returns:
            Nothing.
        """
        self.process.join(EXIT_GRACE_SECONDS)
        self.kill()


def _collect(
    running: dict[int, _Worker], results: list, on_progress: Callable | None
) -> None:
    """Process the messages of all running workers.

    Args:
        running: Workers by task index; finished ones are removed.
        results: Result list to fill in.
        on_progress: Called as (index, fraction, step), or None.

    Returns:
        Nothing.

    Raises:
        ReliefError: The first failure of a worker.
    """
    from relief_anything.contracts import ReliefError  # imports numpy

    for index, worker in list(running.items()):
        for message in worker.messages():
            if message[0] == "progress" and on_progress:
                on_progress(index, message[1], message[2])
            # The result is complete, so the worker may leave.
            elif message[0] == "done":
                results[index] = message[1]
                running.pop(index).finish()
            elif message[0] == "error":
                # The first failure stops the whole run.
                raise ReliefError(message[1], message[2])
        # A worker that vanished without a result has crashed.
        if index in running and worker.has_died():
            raise ReliefError(worker.death_code())


def _exceeded_limit(
    running: dict[int, _Worker],
    limits: Limits,
    deadline: float,
    cancel: threading.Event | None,
    check_memory: bool,
) -> str | None:
    """Find out whether the run has to be stopped.

    Args:
        running: Active workers.
        limits: Bounds of the run.
        deadline: Monotonic time at which the run must end.
        cancel: Event set by the user, or None.
        check_memory: True when the memory figures are due.

    Returns:
        Error code, or None to carry on.
    """
    if cancel is not None and cancel.is_set():
        return "cancelled"
    if time.monotonic() > deadline:
        # The time limit covers all workers together.
        return "time_limit"
    if not (check_memory and limits.memory_mb):
        return None
    used = sum(
        resident_mb(process_tree(worker.pid)) for worker in running.values()
    )
    # Carry on while the total stays below the bound.
    return "memory_limit" if used > limits.memory_mb else None


def supervise(
    tasks: list[Task],
    limits: Limits,
    *,
    slots: int = 1,
    on_progress: Callable | None = None,
    cancel: threading.Event | None = None,
    own_group: bool = True,
) -> list:
    """Run tasks in worker processes, at most `slots` at the same time.

    Args:
        tasks: Functions to run.
        limits: Bounds of the whole run.
        slots: Number of parallel workers.
        on_progress: Called as (task index, fraction, step), or None.
        cancel: Event that stops the run when set, or None.
        own_group: False for nested runs, so the outer group kill reaches them.

    Returns:
        Results in the order of the tasks.

    Raises:
        ReliefError: Failure of a task, cancel or exceeded limit.
    """
    from relief_anything.contracts import ReliefError  # imports numpy

    pending = deque(enumerate(tasks))
    running: dict[int, _Worker] = {}
    results: list = [None] * len(tasks)
    # Without a time limit the deadline is never reached.
    deadline = time.monotonic() + limits.timeout_s if limits.timeout_s else math.inf
    next_memory_check = 0.0
    try:
        while pending or running:
            # Fill every free slot before waiting.
            while pending and len(running) < slots:
                index, task = pending.popleft()
                running[index] = _Worker(task, limits, own_group)
            wait([worker.connection for worker in running.values()], POLL_SECONDS)
            # Read messages first so finished workers free their slot.
            _collect(running, results, on_progress)
            check_memory = time.monotonic() >= next_memory_check
            if check_memory:
                next_memory_check = time.monotonic() + MEMORY_CHECK_SECONDS
            # Cancel, time and memory are checked in every round.
            reason = _exceeded_limit(running, limits, deadline, cancel, check_memory)
            if reason and (running or pending):
                raise ReliefError(reason)
    finally:
        # Nothing may survive, whatever ended the loop.
        for worker in running.values():
            worker.kill()
    return results


def run_isolated(
    target: Callable,
    args: tuple,
    limits: Limits,
    *,
    threads: int = 1,
    on_progress: Callable | None = None,
    cancel: threading.Event | None = None,
):
    """Run one function in its own process.

    Args:
        target: Module-level function, called as target(report, *args).
        args: Picklable arguments.
        limits: Bounds of the run.
        threads: Cores the worker may use.
        on_progress: Called as (fraction, step), or None.
        cancel: Event that stops the run when set, or None.

    Returns:
        The result of the function.

    Raises:
        ReliefError: Failure of the task, cancel or exceeded limit.
    """

    def forward(_index: int, fraction: float, step: str) -> None:
        """Drop the task index of a single-task run.

        Args:
            _index: Always 0.
            fraction: Share done.
            step: Step key.

        Returns:
            Nothing.
        """
        if on_progress:
            on_progress(fraction, step)

    task = Task(target, args, threads)
    # A single task yields a single result.
    return supervise([task], limits, on_progress=forward, cancel=cancel)[0]
