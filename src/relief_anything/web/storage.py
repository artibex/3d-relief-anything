"""Data folder: random ids, one folder per upload or job, age and size limits.

Usage: ``storage = Storage(data_dir); item_id, folder = storage.create("jobs")``.
No part of a path ever comes from the user.
"""
from __future__ import annotations

import json  # small state files
import logging  # failed writes
import os  # atomic replace and timestamps
import re  # id format
import secrets  # unguessable ids
import shutil  # remove folders
import time  # ages
from contextlib import suppress  # folders of another owner
from pathlib import Path  # folders

from relief_anything.web.errors import ApiError  # unknown ids

LOG = logging.getLogger("relief_anything")  # server log
AREAS = ("uploads", "jobs")  # sub folders of the data folder
FOLDER_MODE = 0o700  # only the account of the server gets in
ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{22}")  # token_urlsafe(16)


def write_json(path: Path, content: dict) -> None:
    """Replace a state file atomically.

    Args:
        path: Target file.
        content: JSON-serialisable record.

    Returns:
        Nothing.
    """
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(content), encoding="utf-8")
    os.replace(draft, path)


def save_state(path: Path, content: dict, item_id: str) -> bool:
    """Write a state file if its folder still exists, and never fail the caller.

    A full or broken disk must not end a queue thread.

    Args:
        path: State file inside the folder of an upload or job.
        content: JSON-serialisable record.
        item_id: Id that names the record in the log.

    Returns:
        False when the record could not be written.
    """
    try:
        # A removed upload or job needs no record.
        if path.parent.is_dir():
            write_json(path, content)
    except Exception as error:  # the queues keep the record in memory instead
        # Only the reason: the message of an OSError carries the whole path.
        reason = getattr(error, "strerror", None) or type(error).__name__
        LOG.error("state of %s not written: %s", item_id, reason)
        return False
    return True


def read_json(path: Path) -> dict | None:
    """Read a state file.

    Args:
        path: File written by write_json.

    Returns:
        The record, or None when missing or broken.
    """
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def folder_size(folder: Path) -> int:
    """Add up the files below a folder.

    Args:
        folder: Folder that may change while it is read.

    Returns:
        Bytes.
    """
    total = 0
    for root, _, names in os.walk(folder):
        for name in names:
            # A build may rename or delete files during the walk.
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
    return total


class Storage:
    """Owner of the data folder."""

    def __init__(self, root: Path) -> None:
        """Create the folder layout.

        Args:
            root: Data folder.

        Returns:
            Nothing.
        """
        self.root = root.resolve()
        for area in AREAS:
            folder = self.root / area
            folder.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
            # Also closes folders of earlier versions; another owner's stay.
            with suppress(OSError):
                folder.chmod(FOLDER_MODE)
            # A volume of another user would only fail at the first upload.
            if not os.access(folder, os.W_OK):
                raise PermissionError(f"data folder is not writable: {folder}")

    def create(self, area: str) -> tuple[str, Path]:
        """Make a new folder with a random id.

        Args:
            area: "uploads" or "jobs".

        Returns:
            (id, folder).
        """
        item_id = secrets.token_urlsafe(16)
        folder = self.root / area / item_id
        # Other accounts of the machine see neither ids nor files.
        folder.mkdir(mode=FOLDER_MODE)
        # The id is all a client ever learns.
        return item_id, folder

    def find(self, area: str, item_id: str) -> Path:
        """Locate the folder of an id sent by a client.

        Args:
            area: "uploads" or "jobs".
            item_id: Untrusted id.

        Returns:
            Existing folder.

        Raises:
            ApiError: Wrong format or unknown id.
        """
        # The format check keeps dots and slashes out of the path.
        if ID_PATTERN.fullmatch(item_id):
            folder = self.root / area / item_id
            if folder.is_dir():
                return folder
        # Same answer for a bad and an unknown id.
        raise ApiError("not_found")

    def remove(self, folder: Path) -> None:
        """Delete one upload or job folder.

        Args:
            folder: Folder inside the data folder.

        Returns:
            Nothing; a missing folder is fine.
        """
        shutil.rmtree(folder, ignore_errors=True)

    def touch(self, folder: Path) -> None:
        """Mark a folder as used so it is not evicted first.

        Args:
            folder: Upload or job folder.

        Returns:
            Nothing.
        """
        os.utime(folder)

    def total_bytes(self) -> int:
        """Measure everything stored.

        Returns:
            Bytes.
        """
        return folder_size(self.root)

    def cleanup(
        self,
        max_age_s: float,
        max_bytes: int,
        protected: set[Path],
        now: float | None = None,
        min_age_s: float = 0,
    ) -> int:
        """Delete expired folders, then the oldest ones while too much is stored.

        Args:
            max_age_s: Folders unused for longer are removed.
            max_bytes: Size limit of the data folder.
            protected: Folders of queued or running jobs.
            now: Current time, default the clock.
            min_age_s: Younger folders are not removed to save space.

        Returns:
            Number of removed folders.
        """
        now = time.time() if now is None else now
        entries = []
        for area in AREAS:
            # Uploads and jobs share one size budget.
            for folder in (self.root / area).iterdir():
                if folder in protected:
                    continue
                try:
                    # A folder removed meanwhile is skipped.
                    entries.append((folder.stat().st_mtime, folder))
                except OSError:
                    continue
        total = self.total_bytes()
        removed = 0
        # Oldest first, so the size limit evicts what was used longest ago.
        for modified, folder in sorted(entries):
            age = now - modified
            # Somebody may still want to fetch a young result.
            if age <= max_age_s and (total <= max_bytes or age < min_age_s):
                break
            total -= folder_size(folder)
            # Its bytes no longer count.
            self.remove(folder)
            removed += 1
        return removed
