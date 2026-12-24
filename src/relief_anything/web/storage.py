"""Data folder: random ids, one folder per upload or job, age and size limits.

Usage: ``storage = Storage(data_dir); item_id, folder = storage.create("jobs")``.
No part of a path ever comes from the user.
"""
from __future__ import annotations

import json  # small state files
import os  # atomic replace and timestamps
import re  # id format
import secrets  # unguessable ids
import shutil  # remove folders
import threading  # guards the holds
import time  # ages
from collections import Counter, defaultdict  # holds and folders by client
from collections.abc import Iterator  # walk results
from contextlib import contextmanager, suppress  # holds, folders of another owner
from dataclasses import dataclass  # folder record
from pathlib import Path  # folders

from relief_anything.web.errors import ApiError  # unknown ids
from relief_anything.web.log import LOG  # failed writes

AREAS = ("uploads", "jobs")  # sub folders of the data folder
CLIENT_SHARE = 2  # one client may keep this part of the size limit: one half
FOLDER_MODE = 0o700  # only the account of the server gets in
ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{22}")  # token_urlsafe(16)
STATE_FILE = "job.json"  # record of a job, written for the last time when it ends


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


def file_states(folder: Path) -> Iterator[os.stat_result]:
    """Read the state of every file below a folder.

    Args:
        folder: Folder that may change while it is read.

    Returns:
        One stat result per file that could be read.
    """
    for root, _, names in os.walk(folder):
        for name in names:
            # A build may rename or delete files during the walk.
            try:
                yield os.lstat(os.path.join(root, name))
            except OSError:
                continue


def folder_size(folder: Path) -> int:
    """Add up the files below a folder.

    Args:
        folder: Folder that may change while it is read.

    Returns:
        Bytes.
    """
    return sum(state.st_size for state in file_states(folder))


@dataclass(frozen=True)
class Stored:
    """One upload or job folder as the cleanup sees it."""

    folder: Path
    used: float  # last time somebody worked with it
    created: float  # when it was made; for a job when it ended; use keeps it
    size: int


def measure(folder: Path) -> Stored | None:
    """Read age and size of a folder.

    Args:
        folder: Upload or job folder.

    Returns:
        The record, or None when the folder is gone.
    """
    # The folder's own time stamp is renewed by every use.
    try:
        used = folder.stat().st_mtime
    except OSError:
        return None
    states = list(file_states(folder))
    # The image is written once, so it keeps the time the folder was made.
    created = min([used, *(state.st_mtime for state in states)])
    # The record of a job is written last when the job ends; its result is as
    # young as that, however long the job waited and ran.
    with suppress(OSError):
        created = (folder / STATE_FILE).stat().st_mtime
    return Stored(folder, used, created, sum(state.st_size for state in states))


def beyond_share(
    stored: list[Stored],
    owners: dict[Path, str],
    share: int,
    busy: set[Path],
    excess: int,
) -> list[Stored]:
    """Choose what clients above their part of the data folder have to give up.

    Args:
        stored: Folders, oldest first.
        owners: Client that made a folder; folders without one are skipped.
        share: Bytes one client may keep while space is needed.
        busy: Folders in use.
        excess: Bytes above the size limit; nothing is chosen beyond them.

    Returns:
        Oldest folders of the clients above the share; the newest one stays.
    """
    held: defaultdict[str, list[Stored]] = defaultdict(list)
    for item in stored:
        # Folders of an earlier run belong to nobody.
        if item.folder in owners:
            held[owners[item.folder]].append(item)
    chosen = []
    # Each client is judged on its own folders only.
    for items in held.values():
        above = sum(item.size for item in items) - share
        # Down to the share at most, and no further than space is needed.
        wanted = min(above, excess)
        # The newest folder is what the client has just made and wants to fetch.
        for item in items[:-1]:
            if wanted <= 0:
                break
            # A running job or a request in progress keeps its folder.
            if item.folder not in busy:
                chosen.append(item)
                wanted -= item.size
                excess -= item.size
    # Nothing is chosen while nobody is above the share.
    return chosen


def beyond_limit(
    stored: list[Stored], excess: int, busy: set[Path], latest: float
) -> list[Stored]:
    """Choose what has to go while everything together is too large.

    Args:
        stored: Folders, oldest first.
        excess: Bytes above the size limit.
        busy: Folders in use.
        latest: Folders made after this time are too young to be removed.

    Returns:
        Oldest folders that free the excess, as far as age and use allow.
    """
    chosen = []
    for item in stored:
        # Somebody may still want to fetch a young result.
        if excess <= 0 or item.created > latest:
            break
        # Folders in use are passed over, the next oldest one goes instead.
        if item.folder not in busy:
            chosen.append(item)
            excess -= item.size
    return chosen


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
        # Who made a folder, only in memory: no address is written to disk.
        self.owners: dict[Path, str] = {}
        self.holds: Counter[Path] = Counter()  # requests working in a folder
        self.lock = threading.Lock()  # guards the holds
        for area in AREAS:
            folder = self.root / area
            folder.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
            # Also closes folders of earlier versions; another owner's stay.
            with suppress(OSError):
                folder.chmod(FOLDER_MODE)
            # A volume of another user would only fail at the first upload.
            if not os.access(folder, os.W_OK):
                raise PermissionError(f"data folder is not writable: {folder}")

    def create(self, area: str, owner: str = "") -> tuple[str, Path]:
        """Make a new folder with a random id.

        Args:
            area: "uploads" or "jobs".
            owner: Budget key of the client, empty for none.

        Returns:
            (id, folder).
        """
        item_id = secrets.token_urlsafe(16)
        folder = self.root / area / item_id
        # Other accounts of the machine see neither ids nor files.
        folder.mkdir(mode=FOLDER_MODE)
        if owner:
            self.owners[folder] = owner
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
        self.owners.pop(folder, None)

    def hold(self, folder: Path) -> None:
        """Keep the cleanup away from a folder. Args: folder. Returns: nothing."""
        with self.lock:
            self.holds[folder] += 1

    def release(self, folder: Path) -> None:
        """End one hold of a folder. Args: folder. Returns: nothing."""
        with self.lock:
            self.holds[folder] -= 1
            # Folders without a hold are forgotten.
            self.holds += Counter()

    @contextmanager
    def held(self, folder: Path) -> Iterator[None]:
        """Hold a folder while a request works in it.

        Args:
            folder: Upload or job folder.

        Returns:
            Context of the hold.
        """
        self.hold(folder)
        # Released also when the request fails.
        try:
            yield
        finally:
            self.release(folder)

    def touch(self, folder: Path) -> None:
        """Mark a folder as used so it does not expire.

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

    def stored_folders(self) -> list[Stored]:
        """Measure every upload and job.

        Returns:
            Records, the oldest first.
        """
        # Uploads and jobs share one size budget.
        records = [
            measure(folder)
            for area in AREAS
            for folder in (self.root / area).iterdir()
        ]
        # A folder removed meanwhile is skipped.
        return sorted(filter(None, records), key=lambda item: item.created)

    def cleanup(
        self,
        max_age_s: float,
        max_bytes: int,
        protected: set[Path],
        now: float | None = None,
        min_age_s: float = 0,
    ) -> int:
        """Delete expired folders, then large shares and the oldest while too full.

        Args:
            max_age_s: Folders unused for longer are removed.
            max_bytes: Size limit of the data folder.
            protected: Folders of queued or running jobs.
            now: Current time, default the clock.
            min_age_s: Younger folders are not removed by the age rule.

        Returns:
            Number of removed folders.
        """
        now = time.time() if now is None else now
        stored = self.stored_folders()
        # Read after the listing, so a new folder in it is held already.
        with self.lock:
            busy = protected | set(self.holds)
        total = self.total_bytes()
        # Expiry counts from the last use.
        gone = [
            item
            for item in stored
            if now - item.used > max_age_s and item.folder not in busy
        ]
        stored = [item for item in stored if item not in gone]
        # Only while space is needed: first large shares, however young they are.
        excess = total - sum(item.size for item in gone) - max_bytes
        share = max_bytes // CLIENT_SHARE
        over = beyond_share(stored, self.owners, share, busy, excess)
        # What they give up counts for the rest.
        stored = [item for item in stored if item not in over]
        excess -= sum(item.size for item in over)
        # What is still too much goes oldest first, if it is old enough.
        gone += over + beyond_limit(stored, excess, busy, now - min_age_s)
        for item in gone:
            self.remove(item.folder)
        return len(gone)
