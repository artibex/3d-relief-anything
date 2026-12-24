"""Shared state of the running service.

Usage: ``services = request.app.state.services`` in a route.
"""
from __future__ import annotations

from dataclasses import dataclass  # service record

from fastapi import Request  # access from routes

from relief_anything.build import Backends

# Settings, units, refusals and the build queue.
from relief_anything.runtime.settings import Settings
from relief_anything.units import MEGABYTE
from relief_anything.web.errors import ApiError
from relief_anything.web.jobs import JobManager

# Data folder, cut-outs and preview workers.
from relief_anything.web.storage import CLIENT_SHARE, Storage
from relief_anything.web.subjects import SubjectManager
from relief_anything.web.warm import PreviewPool

SECONDS_PER_HOUR = 3600  # retention is set in hours
# Younger folders survive a full data folder, except beyond a client's share.
EVICTION_MIN_AGE_SECONDS = 15 * 60


@dataclass
class Services:
    """Everything the routes work with."""

    settings: Settings
    backends: Backends
    storage: Storage
    # Build queue and warm preview workers.
    jobs: JobManager
    previews: PreviewPool
    subjects: SubjectManager  # optional model runs, one at a time

    def cleanup(self) -> None:
        """Remove expired and surplus data.

        Returns:
            Nothing.
        """
        self.storage.cleanup(
            self.settings.retention_hours * SECONDS_PER_HOUR,
            self.settings.data_max_mb * MEGABYTE,
            self.jobs.active_folders() | self.subjects.active_folders(),
            min_age_s=EVICTION_MIN_AGE_SECONDS,
        )
        self.jobs.forget_removed()

    def ensure_space(self, client: str = "") -> None:
        """Make room before new data arrives.

        Args:
            client: Budget key of the caller, who may have to give up old data.

        Returns:
            Nothing.

        Raises:
            ApiError: storage_full when running jobs or young results hold
                all the space.
        """
        limit = self.settings.data_max_mb * MEGABYTE
        share = limit // CLIENT_SHARE
        full = self.storage.total_bytes() >= limit
        # Nothing to do while there is room and the caller keeps to its share.
        if not full and self.storage.owned_bytes(client) <= share:
            return
        # Expired entries, large shares and then the oldest go first.
        self.cleanup()
        if self.storage.total_bytes() >= limit:
            raise ApiError("storage_full")


def services_of(request: Request) -> Services:
    """Get the services of the application that serves a request.

    Args:
        request: Current request.

    Returns:
        The services.
    """
    return request.app.state.services
