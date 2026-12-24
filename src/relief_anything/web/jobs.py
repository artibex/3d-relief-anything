"""Build queue and the limited runner for analysis and previews.

Usage: ``jobs = JobManager(settings, storage, backends); jobs.start()``. A job
runs in its own process tree; its state survives a restart in job.json.
"""
from __future__ import annotations

import shutil  # copy the image into the job
import threading  # queue workers
from collections import deque  # waiting jobs
from dataclasses import dataclass, field, replace  # job record
from pathlib import Path  # files

from relief_anything.build import Backends
from relief_anything.contracts import ReliefError, ReliefRequest
from relief_anything.runtime import resources  # core count
from relief_anything.runtime.processes import Limits, run_isolated
from relief_anything.runtime.settings import Settings

# What the queue needs of the web package.
from relief_anything.web.errors import ApiError
from relief_anything.web.log import LOG
from relief_anything.web.storage import Storage, read_json, save_state

# The function a job process runs.
from relief_anything.web.tasks import build_task

STATE_FILE = "job.json"  # persisted job record
ACTIVE_STATES = ("queued", "running")
CANCEL_WAIT_SECONDS = 10.0  # a kill takes far less
SAVED_FIELDS = (
    "job_id",
    "slug",
    "state",
    "progress",
    "step",
    "error",
    "files",
    "warnings",
)


@dataclass(eq=False)
class Job:
    """One build as the API reports it."""

    job_id: str
    slug: str
    state: str = "queued"  # queued, running, done, failed, cancelled
    progress: float = 0.0
    step: str = ""
    error: str = ""  # code of a failure
    files: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    folder: Path | None = None
    request: ReliefRequest | None = None
    # Set when the job folder has been filled.
    image_path: Path | None = None
    notes: tuple[str, ...] = ()  # warnings known before the build
    cancel_requested: threading.Event = field(default_factory=threading.Event)
    # Set once the outcome is recorded.
    finished: threading.Event = field(default_factory=threading.Event)

    def record(self) -> dict:
        """Collect the persisted fields.

        Returns:
            JSON-serialisable record.
        """
        return {name: getattr(self, name) for name in SAVED_FIELDS}

    def save(self) -> None:
        """Write the state file when the folder still exists.

        Returns:
            Nothing; a failed write is logged and the record stays in memory.
        """
        if self.folder:
            save_state(self.folder / STATE_FILE, self.record(), self.job_id)


class JobManager:
    """Queue with a fixed number of parallel builds."""

    def __init__(self, settings: Settings, storage: Storage, backends: Backends):
        """Prepare an empty queue.

        Args:
            settings: Limits.
            storage: Data folder.
            backends: Engine and export module names.

        Returns:
            Nothing.
        """
        self.settings = settings
        self.storage = storage
        self.backends = backends
        # All known jobs by id, and those still waiting.
        self.jobs: dict[str, Job] = {}
        self.queue: deque[Job] = deque()
        self.changed = threading.Condition()  # guards jobs and queue
        self.stopping = False
        self.running = 0
        self.preparing = 0  # places reserved by submits that still copy
        self.threads: list[threading.Thread] = []

    def start(self) -> None:
        """Restore finished jobs and start the queue workers.

        Returns:
            Nothing.
        """
        self._restore()
        self.stopping = False
        for _ in range(self.settings.parallel_builds):
            # Daemon threads never block the interpreter exit.
            thread = threading.Thread(target=self._work, daemon=True)
            thread.start()
            self.threads.append(thread)

    def _restore(self) -> None:
        """Load job records of an earlier run; unfinished ones have failed.

        Returns:
            Nothing.
        """
        for folder in (self.storage.root / "jobs").iterdir():
            record = read_json(folder / STATE_FILE)
            if not record or record.get("job_id") != folder.name:
                # Foreign or broken folders are left to the cleanup.
                continue
            saved = {name: record[name] for name in SAVED_FIELDS if name in record}
            job = Job(folder=folder, **saved)
            if job.state in ACTIVE_STATES:
                # Its processes died with the old server.
                job.state, job.error = "failed", "server_restarted"
                job.save()
            job.finished.set()
            self.jobs[job.job_id] = job

    def check_capacity(self) -> None:
        """Refuse a new job when the queue is full.

        Returns:
            Nothing.

        Raises:
            ApiError: queue_full.
        """
        with self.changed:
            idle = max(0, self.settings.parallel_builds - self.running)
            taken = len(self.queue) + self.preparing
            if taken >= self.settings.queue_length + idle:
                # The client may try again shortly.
                raise ApiError("queue_full", retry_after=30)

    def submit(
        self,
        image_path: Path,
        slug: str,
        request: ReliefRequest,
        notes: tuple[str, ...] = (),
        owner: str = "",
    ) -> Job:
        """Queue a build of a stored image.

        Args:
            image_path: Image of an upload.
            slug: Harmless image name.
            request: Choices of the user.
            notes: Warnings the finished job reports first.
            owner: Budget key of the client, whose share the job counts to.

        Returns:
            The queued job.

        Raises:
            ApiError: queue_full.
        """
        # Checking and reserving in one step keeps the bound under concurrency.
        with self.changed:
            self.check_capacity()
            self.preparing += 1
        # The copy runs outside the lock, so polling is never held up.
        try:
            job = self._prepare(image_path, slug, request, notes, owner)
        except BaseException:
            # Nothing was queued, so the place is free again.
            with self.changed:
                self.preparing -= 1
            raise
        # The place becomes an entry of the queue and one worker wakes.
        with self.changed:
            self.preparing -= 1
            self.jobs[job.job_id] = job
            self.queue.append(job)
            # One sleeping worker is enough for one job.
            self.changed.notify()
        # From here on the queue protects the folder itself.
        self.storage.release(job.folder)
        # Callers report the queued state.
        return job

    def _prepare(
        self,
        image_path: Path,
        slug: str,
        request: ReliefRequest,
        notes: tuple[str, ...],
        owner: str,
    ) -> Job:
        """Fill the folder of a new job.

        Args:
            image_path: Image of an upload.
            slug: Harmless image name.
            request: Choices of the user.
            notes: Warnings known before the build.
            owner: Budget key of the client.

        Returns:
            The job, not yet known to the queue; its folder is held.
        """
        job_id, folder = self.storage.create("jobs", owner)
        self.storage.hold(folder)
        # The copy keeps the job independent of the upload's lifetime.
        own_image = folder / f"input{image_path.suffix}"
        try:
            shutil.copyfile(image_path, own_image)
        except BaseException:
            # A folder without a job would only wait for the cleanup.
            self.storage.release(folder)
            self.storage.remove(folder)
            raise
        # Only fixed names are used, never the user's file name.
        job = Job(
            job_id,
            slug,
            folder=folder,
            request=request,
            image_path=own_image,
            notes=notes,
        )
        job.save()
        return job

    def get(self, job_id: str) -> Job:
        """Find a job.

        Args:
            job_id: Untrusted id.

        Returns:
            The job.

        Raises:
            ApiError: not_found.
        """
        with self.changed:
            job = self.jobs.get(job_id)
        if job is None or not job.folder.is_dir():
            # The cleanup may have removed the folder meanwhile.
            raise ApiError("not_found")
        return job

    def describe(self, job: Job) -> dict:
        """Status of a job for the client.

        Args:
            job: The job.

        Returns:
            Record with queue position (1 = next, 0 = not waiting).
        """
        with self.changed:
            position = self.queue.index(job) + 1 if job in self.queue else 0
        record = job.record()
        # The server-side file names stay private.
        record["queue_position"] = position
        record["files"] = [
            {key: entry[key] for key in ("name", "kind", "variant", "size")}
            for entry in job.files
        ]
        return record

    def cancel(self, job_id: str) -> Job:
        """Stop a queued or running job and wait for its processes to end.

        Args:
            job_id: Untrusted id.

        Returns:
            The job; finished jobs stay unchanged.

        Raises:
            ApiError: not_found.
        """
        job = self.get(job_id)
        with self.changed:
            if job in self.queue:
                # A waiting job has no process to kill.
                self.queue.remove(job)
                job.state = "cancelled"
                job.save()
                job.finished.set()
        # A running job is stopped by its supervisor.
        job.cancel_requested.set()
        job.finished.wait(CANCEL_WAIT_SECONDS)
        return job

    def delete(self, job_id: str) -> None:
        """Cancel a job and remove its files.

        Args:
            job_id: Untrusted id.

        Returns:
            Nothing.

        Raises:
            ApiError: not_found.
        """
        job = self.cancel(job_id)
        self.storage.remove(job.folder)
        with self.changed:
            # Forget the job after its files are gone.
            self.jobs.pop(job_id, None)

    def active_folders(self) -> set[Path]:
        """Folders that the cleanup must not touch.

        Returns:
            Folders of queued and running jobs.
        """
        with self.changed:
            jobs = list(self.jobs.values())
        return {job.folder for job in jobs if not job.finished.is_set()}

    def forget_removed(self) -> None:
        """Drop jobs whose folder the cleanup has deleted.

        Returns:
            Nothing.
        """
        with self.changed:
            for job_id, job in list(self.jobs.items()):
                if job.finished.is_set() and not job.folder.is_dir():
                    # Only finished jobs can disappear.
                    del self.jobs[job_id]

    def _work(self) -> None:
        """Take jobs from the queue until shutdown.

        Returns:
            Nothing.
        """
        while True:
            job = self._next_job()
            if job is None:
                return
            try:
                self._build(job)
            except Exception:  # the queue worker must survive every failure
                LOG.exception("job %s failed unexpectedly", job.job_id)
                job.state, job.error = "failed", "internal_error"
                job.save()
            finally:
                # Waiters for this job may continue.
                with self.changed:
                    self.running -= 1
                job.finished.set()

    def _next_job(self) -> Job | None:
        """Wait for work and mark the oldest job as running.

        Returns:
            The job, or None when the server stops.
        """
        with self.changed:
            while not self.queue and not self.stopping:
                # Sleep until a job arrives or the server stops.
                self.changed.wait()
            if self.stopping:
                return None
            job = self.queue.popleft()
            # Counted here so the capacity check sees it at once.
            job.state = "running"
            self.running += 1
        return job

    def _build(self, job: Job) -> None:
        """Run one job in its process tree and record the outcome.

        Args:
            job: Running job.

        Returns:
            Nothing.
        """
        job.save()
        # Parallel builds share the cores between them.
        cores = resources.worker_count(self.settings.workers)
        share = max(1, cores // self.settings.parallel_builds)
        settings = replace(self.settings, workers=share)
        limits = Limits(
            timeout_s=settings.build_timeout_s,
            memory_mb=settings.build_memory_mb,
            file_mb=settings.data_max_mb,
        )
        # Everything the spawned process needs is passed explicitly.
        arguments = (
            settings,
            self.backends,
            job.folder,
            job.image_path,
            job.request,
            job.slug,
        )

        def on_progress(fraction: float, step: str) -> None:
            """Remember the latest progress for the next status request.

            Args:
                fraction: Share done.
                step: Step key.

            Returns:
                Nothing.
            """
            job.progress, job.step = round(fraction, 3), step

        try:
            outcome = run_isolated(
                build_task,
                arguments,
                limits,
                threads=share,
                on_progress=on_progress,
                cancel=job.cancel_requested,
            )
        except ReliefError as error:
            # The step says how far the build came; no file names in the log.
            step = job.step or "start"
            LOG.warning("job %s failed at step %s: %s", job.job_id, step, error)
            job.state = "cancelled" if error.code == "cancelled" else "failed"
            # A wish of the user is not an error.
            job.error = "" if job.state == "cancelled" else error.code
        except Exception:  # the queue worker must survive every failure
            LOG.exception("job %s failed unexpectedly", job.job_id)
            job.state, job.error = "failed", "internal_error"
        else:
            job.files = outcome["files"]
            job.warnings = list(dict.fromkeys([*job.notes, *outcome["warnings"]]))
            # Files and warnings appear together.
            job.state, job.progress, job.step = "done", 1.0, "done"
        job.save()

    def shutdown(self) -> None:
        """Cancel everything and stop the queue workers.

        Returns:
            Nothing; no build process is left.
        """
        with self.changed:
            self.stopping = True
            self.queue.clear()
            # Running jobs stop through their events.
            running = list(self.jobs.values())
            self.changed.notify_all()
        for job in running:
            job.cancel_requested.set()
        # Wait until every build process is gone.
        for thread in self.threads:
            thread.join(CANCEL_WAIT_SECONDS)
        self.threads.clear()
