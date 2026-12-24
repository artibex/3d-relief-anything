"""Subject cut-outs of uploads: one model run at a time, a short queue, state files.

Usage: ``subjects.request(upload_id, folder, image)``, then poll
``subjects.status(upload_id, folder)``; ``subjects.resolve(...)`` tells which
file the engine shall read for ``background="subject"``. The cut-out is stored
next to the upload, so the model runs once per upload.
"""
from __future__ import annotations

import logging  # failures for the operator
import threading  # the single model thread
from collections import deque  # waiting uploads
from dataclasses import dataclass, field  # one run
from pathlib import Path  # files

# Model package, run in its own process, and the server settings.
from relief_anything.build import Backends, load_backend
from relief_anything.contracts import BackgroundMode, ReliefError
from relief_anything.photo_ai.isolated import run_cut_out
from relief_anything.runtime.settings import Settings

# Refusals become HTTP answers in the routes.
from relief_anything.web.errors import ApiError
from relief_anything.web.storage import read_json, save_state

LOG = logging.getLogger("relief_anything")  # server log
STATE_FILE = "subject.json"  # outcome, stored in the upload folder
CUT_OUT_FILE = "subject.png"  # the cut-out, next to the upload
QUEUE_LENGTH = 3  # runs waiting behind the active one
QUEUE_RETRY_SECONDS = 60  # one run takes up to about a minute
ACTIVE_STATES = ("queued", "running")
CANCEL_WAIT_SECONDS = 10.0  # a kill takes far less


@dataclass(eq=False)
class SubjectRun:
    """One waiting or running cut-out."""

    upload_id: str
    folder: Path
    image: Path
    state: str = "queued"  # queued, running, done, failed, cancelled
    progress: float = 0.0
    step: str = ""
    error: str = ""  # code of a failure
    warnings: tuple[str, ...] = ()
    cancel_requested: threading.Event = field(default_factory=threading.Event)
    # Set once the outcome is stored.
    finished: threading.Event = field(default_factory=threading.Event)


def describe(
    state: str = "none",
    *,
    progress: float = 0.0,
    step: str = "",
    error: str = "",
    warnings: tuple[str, ...] = (),
    queue_position: int = 0,
) -> dict:
    """Status of a cut-out as the API reports it.

    Args:
        state: none, queued, running, done, failed or cancelled.
        progress: Share done.
        step: Step key.
        error: Code of a failure.
        warnings: Codes saying why the original image is used.
        queue_position: 1 = next, 0 = not waiting.

    Returns:
        JSON-serialisable record.
    """
    return {
        "state": state,
        "progress": progress,
        "step": step,
        "error": error,
        "warnings": list(warnings),
        "queue_position": queue_position,
    }


class SubjectManager:
    """Owner of all model runs of the server."""

    def __init__(self, settings: Settings, backends: Backends) -> None:
        """Prepare an empty queue.

        Args:
            settings: Model file and limits.
            backends: Module name of the photo model package.

        Returns:
            Nothing.
        """
        self.settings = settings
        self.backends = backends
        self.changed = threading.Condition()  # guards runs and queue
        self.runs: dict[str, SubjectRun] = {}  # queued and running, by upload
        self.queue: deque[SubjectRun] = deque()
        # Records that could not be written, by upload; they replace the file.
        self.unsaved: dict[str, dict] = {}
        self.stopping = False
        self.thread: threading.Thread | None = None

    def available(self) -> bool:
        """Tell whether the feature is switched on and installed.

        Returns:
            True when a cut-out can be requested.
        """
        if not self.settings.photo_ai_model:
            return False
        backend = load_backend(self.backends.photo_ai)
        # The model package checks its file and its runtime.
        return backend.available(self.settings.photo_ai_model)

    def start(self) -> None:
        """Start the one thread that runs the model.

        Returns:
            Nothing.
        """
        self.stopping = False
        # A daemon thread never blocks the interpreter exit.
        self.thread = threading.Thread(target=self._work, daemon=True)
        self.thread.start()

    def status(self, upload_id: str, folder: Path) -> dict:
        """Report the cut-out of an upload.

        Args:
            upload_id: Stored upload.
            folder: Its folder.

        Returns:
            Record of describe().
        """
        with self.changed:
            run = self.runs.get(upload_id)
            if run is not None:
                # A position exists only for waiting runs.
                waiting = run in self.queue
                return describe(
                    run.state,
                    progress=run.progress,
                    step=run.step,
                    queue_position=self.queue.index(run) + 1 if waiting else 0,
                )
        record = self._stored_record(upload_id, folder)
        # Nobody has asked for this upload yet.
        if record is None:
            return describe()
        # A run that was never finished died with an earlier server.
        if record["state"] in ACTIVE_STATES:
            return describe("failed", error="server_restarted")
        return describe(
            record["state"],
            progress=1.0 if record["state"] == "done" else 0.0,
            error=record["error"],
            warnings=record["warnings"],
        )

    def request(self, upload_id: str, folder: Path, image: Path) -> dict:
        """Queue a cut-out unless it exists or is already on its way.

        Args:
            upload_id: Stored upload.
            folder: Its folder.
            image: Its image.

        Returns:
            Record of describe().

        Raises:
            ApiError: queue_full.
        """
        with self.changed:
            stale = self.runs.get(upload_id)
        # A run that is just being cancelled must end before a new one starts.
        if stale is not None and stale.cancel_requested.is_set():
            stale.finished.wait(CANCEL_WAIT_SECONDS)
        with self.changed:
            status = self.status(upload_id, folder)
            # Finished and active runs are never repeated.
            if status["state"] == "done" or upload_id in self.runs:
                return status
            busy = len(self.runs) - len(self.queue)
            if len(self.queue) >= QUEUE_LENGTH + (1 - busy):
                # Refused requests leave no trace.
                raise ApiError("queue_full", retry_after=QUEUE_RETRY_SECONDS)
            run = SubjectRun(upload_id, folder, image)
            self.runs[upload_id] = run
            # The state file exists before the answer is sent.
            self.queue.append(run)
            self._save(run)
            self.changed.notify()
            # Callers get the same record as by polling.
            return self.status(upload_id, folder)

    def cancel(self, upload_id: str) -> None:
        """Stop a queued or running cut-out and wait for its process to end.

        Args:
            upload_id: Stored upload.

        Returns:
            Nothing; finished cut-outs stay.
        """
        with self.changed:
            run = self.runs.get(upload_id)
            if run is None:
                return
            # The running process is ended by its supervisor.
            run.cancel_requested.set()
            if run in self.queue:
                # A waiting run has no process to kill.
                self.queue.remove(run)
                self._finish(run, "cancelled")
        run.finished.wait(CANCEL_WAIT_SECONDS)

    def resolve(
        self, folder: Path, image: Path, background: BackgroundMode
    ) -> tuple[Path, BackgroundMode, tuple[str, ...]]:
        """Choose the file and background mode the engine gets.

        Args:
            folder: Upload folder.
            image: Uploaded image.
            background: Mode of the request.

        Returns:
            (image, mode, warnings): for "subject" the stored cut-out with
            "auto", or the upload when there was nothing to cut out.

        Raises:
            ReliefError: ai_unavailable or subject_not_ready.
        """
        if background != "subject":
            return image, background, ()
        if not self.available():
            # Also for a cut-out made before the feature was switched off.
            raise ReliefError("ai_unavailable")
        record = self._stored_record(folder.name, folder)
        # Only an explicit request starts the model, never a preview.
        if record is None or record["state"] != "done":
            raise ReliefError("subject_not_ready")
        cut_out = folder / CUT_OUT_FILE
        chosen = cut_out if cut_out.is_file() else image
        # The engine sees transparency, which always has priority.
        return chosen, "auto", tuple(record["warnings"])

    def active_folders(self) -> set[Path]:
        """Upload folders that the cleanup must not touch.

        Returns:
            Folders of queued and running cut-outs.
        """
        with self.changed:
            return {run.folder for run in self.runs.values()}

    def shutdown(self) -> None:
        """Cancel everything and stop the model thread.

        Returns:
            Nothing; no model process is left.
        """
        with self.changed:
            self.stopping = True
            for run in self.runs.values():
                # Running processes end through their events.
                run.cancel_requested.set()
            self.queue.clear()
            self.changed.notify_all()
        # The thread leaves once its current run has ended.
        if self.thread:
            self.thread.join(CANCEL_WAIT_SECONDS)

    def _stored_record(self, upload_id: str, folder: Path) -> dict | None:
        """Read the outcome of an upload, from memory when writing failed.

        Args:
            upload_id: Stored upload.
            folder: Its folder.

        Returns:
            The record, or None when nobody has asked yet.
        """
        with self.changed:
            record = self.unsaved.get(upload_id)
        return record or read_json(folder / STATE_FILE)

    def _save(self, run: SubjectRun) -> None:
        """Store the state next to the upload, when it still exists.

        Args:
            run: The run; the caller holds the lock.

        Returns:
            Nothing.
        """
        record = {
            "state": run.state,
            "error": run.error,
            "warnings": list(run.warnings),
        }
        # Memory holds only what the file could not take.
        if save_state(run.folder / STATE_FILE, record, run.upload_id):
            self.unsaved.pop(run.upload_id, None)
        else:
            self.unsaved[run.upload_id] = record

    def _finish(self, run: SubjectRun, state: str, error: str = "") -> None:
        """Record the outcome and release all waiters.

        Args:
            run: The run.
            state: done, failed or cancelled.
            error: Code of a failure.

        Returns:
            Nothing.
        """
        with self.changed:
            run.state, run.error = state, error
            self._save(run)
            # From now on the state file is the truth.
            self.runs.pop(run.upload_id, None)
        run.finished.set()

    def _work(self) -> None:
        """Run one cut-out after the other until shutdown.

        Returns:
            Nothing.
        """
        while True:
            with self.changed:
                while not self.queue and not self.stopping:
                    # Sleep until a request arrives or the server stops.
                    self.changed.wait()
                if self.stopping:
                    return
                # The oldest request first.
                run = self.queue.popleft()
                run.state = "running"
                self._save(run)
            # Outside the lock, so status requests are never blocked.
            try:
                self._run(run)
            except Exception:  # the model thread must survive every failure
                LOG.exception("cut-out of %s failed unexpectedly", run.upload_id)
                self._finish(run, "failed", "internal_error")

    def _run(self, run: SubjectRun) -> None:
        """Run the model for one upload and record the outcome.

        Args:
            run: The running entry.

        Returns:
            Nothing.
        """

        def on_progress(fraction: float, step: str) -> None:
            """Remember the latest progress for the next status request.

            Args:
                fraction: Share done.
                step: Step key.

            Returns:
                Nothing.
            """
            run.progress, run.step = round(fraction, 3), step

        try:
            run.warnings = run_cut_out(
                run.image,
                run.folder / CUT_OUT_FILE,
                settings=self.settings,
                backends=self.backends,
                on_progress=on_progress,
                cancel=run.cancel_requested,
            )
        except ReliefError as error:
            step = run.step or "start"
            LOG.warning(
                "cut-out of %s failed at step %s: %s", run.upload_id, step, error
            )
            # A wish of the user is not an error.
            if error.code == "cancelled":
                self._finish(run, "cancelled")
            else:
                self._finish(run, "failed", error.code)
        except Exception:  # the model thread must survive every failure
            LOG.exception("cut-out of %s failed unexpectedly", run.upload_id)
            self._finish(run, "failed", "internal_error")
        else:
            self._finish(run, "done")
