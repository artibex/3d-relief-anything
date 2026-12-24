"""Warm, limited worker processes for the quick tasks behind the sliders.

Usage: ``await pool.run(surface_task, arguments, key=(upload_id, "surface"))``.
A worker is reused for many calls, so a slider does not pay for a new Python
process. A crash, an endless or a too large calculation only ends that worker.
A newer call with the same key makes a waiting older one superseded.

This module must not import numpy at the top, like ``processes``.
"""
from __future__ import annotations

import asyncio  # await the waiting thread
import multiprocessing  # spawn context and pipes
import os  # own process group
import pickle  # task payload, loaded after the thread limits are set
import threading  # pool state and shutdown
import time  # deadlines
from collections.abc import Callable  # task functions
from concurrent.futures import ThreadPoolExecutor  # one thread per worker
from contextlib import asynccontextmanager  # turn of one client
from dataclasses import dataclass  # ticket record

from relief_anything.web import resources
from relief_anything.web.errors import ApiError
from relief_anything.web.processes import (
    MEMORY_CHECK_SECONDS,
    POLL_SECONDS,
    kill_process,
    process_tree,
    resident_mb,
    run_task,
)

# Limits of the previews.
from relief_anything.web.settings import Settings
from relief_anything.web.worker_setup import Limits, apply_limits, watch_parent

MAX_CALLS = 200  # a worker is replaced afterwards, so nothing piles up
BUSY_RETRY_SECONDS = 2  # advice to a client that found the queue full
# A worker is not reused when its task ended with one of these codes.
SPOILED_CODES = frozenset({"memory_limit", "internal_error"})


def _ignore_progress(_fraction: float, _step: str) -> None:
    """Quick tasks report no progress.

    Args:
        _fraction: Unused.
        _step: Unused.

    Returns:
        Nothing.
    """


def _warm_main(connection, parent_pid: int, limits: Limits, threads: int) -> None:
    """Serve one task after another until the pipe closes.

    Args:
        connection: Worker end of the pipe.
        parent_pid: Process id of the server.
        limits: Memory and file bounds of this worker.
        threads: Cores the numeric libraries may use.

    Returns:
        Nothing.
    """
    # The own group lets the server end everything this worker starts.
    os.setsid()
    watch_parent(parent_pid, True)
    apply_limits(limits, threads)
    # One call after the other until the server closes the pipe.
    while True:
        try:
            payload = connection.recv_bytes()
        except (EOFError, OSError):
            return
        # Quick tasks have no progress bar.
        connection.send(run_task(payload, _ignore_progress))


class WarmWorker:
    """Server side of one reusable worker process."""

    def __init__(self, limits: Limits, threads: int) -> None:
        """Start the process.

        Args:
            limits: Time, memory and file bounds.
            threads: Cores the worker may use.

        Returns:
            Nothing.
        """
        context = multiprocessing.get_context("spawn")
        self.limits = limits
        self.connection, worker_end = context.Pipe()
        # Everything the child needs to guard itself.
        arguments = (worker_end, os.getpid(), limits, threads)
        self.process = context.Process(target=_warm_main, args=arguments)
        self.process.start()
        worker_end.close()
        self.calls = 0  # tasks finished by this process

    def call(self, target: Callable, args: tuple, stop: threading.Event) -> tuple:
        """Run one task and wait for its outcome within the limits.

        Args:
            target: Module-level function, called as target(report, *args).
            args: Picklable arguments.
            stop: Set when the server shuts down.

        Returns:
            ("done", result) or ("error", code, detail).

        Raises:
            ReliefError: Crash, cancel or exceeded limit; the worker is then useless.
        """
        from relief_anything.contracts import ReliefError  # imports numpy

        try:
            self.connection.send_bytes(pickle.dumps((target, args)))
            self._await_answer(stop)
            # Either a result or a coded failure.
            return self.connection.recv()
        except (EOFError, OSError):
            raise ReliefError(self._death_code()) from None

    def _await_answer(self, stop: threading.Event) -> None:
        """Sleep until the answer arrives, watching time and memory.

        Args:
            stop: Set when the server shuts down.

        Returns:
            Nothing.

        Raises:
            ReliefError: Cancel, time, memory or a dead worker.
        """
        from relief_anything.contracts import ReliefError  # imports numpy

        deadline = time.monotonic() + self.limits.timeout_s
        next_memory_check = 0.0
        while not self.connection.poll(POLL_SECONDS):
            if stop.is_set():
                raise ReliefError("cancelled")
            if time.monotonic() > deadline:
                # The caller discards the stuck worker.
                raise ReliefError("time_limit")
            # A vanished process will never answer.
            if not self.process.is_alive() and not self.connection.poll():
                raise ReliefError(self._death_code())
            if time.monotonic() < next_memory_check:
                continue
            # Reading the process tree is not free.
            next_memory_check = time.monotonic() + MEMORY_CHECK_SECONDS
            if self.memory_mb() > self.limits.memory_mb:
                raise ReliefError("memory_limit")

    def memory_mb(self) -> int:
        """Resident memory of the worker and its children.

        Returns:
            Megabytes.
        """
        return resident_mb(process_tree(self.process.pid or 0))

    def _death_code(self) -> str:
        """Name the reason of an unexpected end.

        Returns:
            "memory_limit" after the kernel's kill, else "worker_crashed".
        """
        self.process.join(POLL_SECONDS)
        return "memory_limit" if self.process.exitcode == -9 else "worker_crashed"

    def is_reusable(self) -> bool:
        """Tell whether the worker should serve another call.

        Returns:
            False when it is old, large or gone.
        """
        fresh = self.calls < MAX_CALLS and self.process.is_alive()
        # Freed memory that stays resident must not starve the next call.
        return fresh and self.memory_mb() <= self.limits.memory_mb // 2

    def close(self) -> None:
        """End the worker and everything it started.

        Returns:
            Nothing; the process is reaped.
        """
        kill_process(self.process, own_group=True)
        self.connection.close()


@dataclass(eq=False)
class _Ticket:
    """One waiting or running call."""

    key: tuple | None  # calls with the same key replace each other
    client: str  # whose places and workers it uses
    superseded: bool = False
    started: bool = False


class PreviewPool:
    """Analysis and previews: warm workers, few at a time, few waiting.

    One client gets at most half of the places and leaves one worker to others.
    """

    def __init__(self, settings: Settings) -> None:
        """Set up the waiting threads; workers start on first use.

        Args:
            settings: Preview limits.

        Returns:
            Nothing.
        """
        parallel = settings.parallel_previews
        self.capacity = parallel + settings.preview_queue
        # Shares of one client, so a slow drawing cannot stall everybody.
        self.client_places = max(1, self.capacity // 2)
        self.client_workers = max(1, parallel - 1)
        # Turn of each client with calls, and how many calls want it.
        self.turns: dict[str, tuple[asyncio.Semaphore, int]] = {}
        self.executor = ThreadPoolExecutor(max_workers=parallel)
        self.stop = threading.Event()  # set at shutdown
        self.lock = threading.Lock()  # guards tickets and idle workers
        self.tickets: set[_Ticket] = set()
        self.idle: list[WarmWorker] = []  # last in, first out keeps one warm
        self.limits = Limits(
            timeout_s=settings.preview_timeout_s,
            memory_mb=settings.preview_memory_mb,
            file_mb=settings.max_upload_mb,
        )
        cores = resources.worker_count(settings.workers)
        self.threads = max(1, cores // parallel)

    async def run(
        self,
        target: Callable,
        args: tuple,
        key: tuple | None = None,
        client: str = "",
    ):
        """Run a task in a warm worker without blocking the event loop.

        Args:
            target: Task function of web.tasks.
            args: Its arguments after the progress callback.
            key: Same key means: only the newest waiting call matters.
            client: Budget key of the caller.

        Returns:
            Result of the task.

        Raises:
            ApiError: busy.
            ReliefError: superseded, failure of the task or exceeded limit.
        """
        ticket = self._admit(key, client)
        submitted = False
        try:
            # Waits here, not in a pool thread, when the client has its share.
            async with self._turn(client):
                # Nothing new starts while the server is going down.
                if self.stop.is_set():
                    raise ApiError("busy", retry_after=BUSY_RETRY_SECONDS)
                future = self.executor.submit(self._serve, ticket, target, args)
                submitted = True
                # Released by the thread, even when the client gives up waiting.
                future.add_done_callback(lambda _: self._release(ticket))
                return await asyncio.wrap_future(future)
        finally:
            # A call given up before its turn never reached a thread.
            if not submitted:
                self._release(ticket)

    @asynccontextmanager
    async def _turn(self, client: str):
        """Let only a few calls of one client run; used on the event loop.

        Args:
            client: Budget key of the caller.

        Returns:
            Context that holds one of the client's workers.
        """
        turn, users = self.turns.get(client) or (
            asyncio.Semaphore(self.client_workers),
            0,
        )
        self.turns[client] = (turn, users + 1)
        try:
            async with turn:
                yield
        finally:
            turn, users = self.turns[client]
            # Clients without calls are forgotten.
            if users == 1:
                del self.turns[client]
            else:
                self.turns[client] = (turn, users - 1)

    def _admit(self, key: tuple | None, client: str) -> _Ticket:
        """Queue a call and drop older waiting ones of the same key.

        Args:
            key: Replacement key, or None.
            client: Budget key of the caller.

        Returns:
            The new ticket.

        Raises:
            ApiError: busy when too many calls are already waiting.
        """
        with self.lock:
            # A newer call of the same key makes waiting ones pointless.
            for other in self.tickets:
                if key is not None and other.key == key and not other.started:
                    # Its thread will answer "superseded" at once.
                    other.superseded = True
            live = [other for other in self.tickets if not other.superseded]
            own = sum(1 for other in live if other.client == client)
            # Full for everybody, or full for this client alone.
            if len(live) >= self.capacity or own >= self.client_places:
                raise ApiError("busy", retry_after=BUSY_RETRY_SECONDS)
            # Remembered until the call has ended.
            ticket = _Ticket(key, client)
            self.tickets.add(ticket)
        return ticket

    def _release(self, ticket: _Ticket) -> None:
        """Forget a finished call.

        Args:
            ticket: Its ticket.

        Returns:
            Nothing.
        """
        with self.lock:
            self.tickets.discard(ticket)

    def _serve(self, ticket: _Ticket, target: Callable, args: tuple):
        """Give one call to a worker; runs in a pool thread.

        Args:
            ticket: Queue entry of the call.
            target: Task function.
            args: Its arguments.

        Returns:
            Result of the task.

        Raises:
            ReliefError: superseded, failure of the task or exceeded limit.
        """
        from relief_anything.contracts import ReliefError  # imports numpy

        with self.lock:
            if ticket.superseded:
                raise ReliefError("superseded")
            # From now on it can no longer be replaced.
            ticket.started = True
            worker = self.idle.pop() if self.idle else None
        # A worker may have been killed by the system while it was waiting.
        if worker and not worker.process.is_alive():
            worker.close()
            worker = None
        worker = worker or WarmWorker(self.limits, self.threads)
        try:
            outcome = worker.call(target, args, self.stop)
        except BaseException:
            # Its pipe may still hold a late answer, so it is never reused.
            worker.close()
            raise
        self._give_back(worker, outcome)
        if outcome[0] == "error":
            # Same codes as from a one-off process.
            raise ReliefError(outcome[1], outcome[2])
        return outcome[1]

    def _give_back(self, worker: WarmWorker, outcome: tuple) -> None:
        """Keep a healthy worker warm, replace a spoiled or old one.

        Args:
            worker: Worker that answered.
            outcome: Its answer.

        Returns:
            Nothing.
        """
        worker.calls += 1
        spoiled = outcome[0] == "error" and outcome[1] in SPOILED_CODES
        if spoiled or not worker.is_reusable():
            # Old or large workers leave.
            worker.close()
            return
        with self.lock:
            self.idle.append(worker)

    def shutdown(self) -> None:
        """Kill all workers and stop the threads.

        Returns:
            Nothing.
        """
        self.stop.set()
        self.executor.shutdown(wait=True, cancel_futures=True)
        with self.lock:
            # Taken under the lock, closed outside of it.
            workers, self.idle = self.idle, []
        for worker in workers:
            worker.close()
