"""Small bounded in-process cache for work that repeats between calls.

Usage: ``CACHE.get_or_make(key, make)``. Keys about an upload contain
``file_identity(path)``, so an edited file never returns old data. The
cached arrays are shared between calls and therefore read-only.
"""
import threading  # a warm server may call from several threads
from collections import OrderedDict  # least recently used first
from collections.abc import Callable, Hashable, Iterator  # annotations
from dataclasses import fields, is_dataclass  # look into results
from pathlib import Path  # upload location

import numpy as np  # size accounting

from relief_anything.contracts import ReliefError  # expected failures
from relief_anything.engine import settings  # memory limits


def file_identity(path) -> tuple:
    """Everything that changes when a file is replaced or edited.

    Args:
        path: Upload location.

    Returns:
        (path, device, inode, size, modification time, change time).
    """
    try:  # same error code as reading the file
        status = Path(path).stat()
    except OSError as error:  # never leak the server path
        raise ReliefError("image_unreadable", "file cannot be read") from error
    # the change time cannot be set back by copy tools
    return (str(Path(path).absolute()), status.st_dev, status.st_ino,
            status.st_size, status.st_mtime_ns, status.st_ctime_ns)


def arrays_of(value) -> Iterator[np.ndarray]:
    """All arrays held by a cached value.

    Args:
        value: Array, tuple, list, dataclass or plain value.

    Returns:
        Iterator of arrays.
    """
    if isinstance(value, np.ndarray):  # the leaf that costs memory
        yield value
    elif isinstance(value, tuple | list):
        for item in value:  # every member
            yield from arrays_of(item)
    elif is_dataclass(value):  # results such as Study and PlateMaps
        for field in fields(value):
            yield from arrays_of(getattr(value, field.name))


class BoundedCache:
    """Least recently used results within a memory and an entry limit."""

    def __init__(self, max_bytes: int, max_entries: int) -> None:
        """Start empty. Args: max_bytes array budget; max_entries count."""
        self.max_bytes, self.max_entries = max_bytes, max_entries  # limits
        self._entries: OrderedDict = OrderedDict()  # key -> value
        self._lock = threading.Lock()  # guards the dictionary only

    def get_or_make(self, key: Hashable, make: Callable):
        """Return the stored result or compute and keep it.

        Args:
            key: Everything the result depends on.
            make: Computes the result without arguments.

        Returns:
            The result; its arrays are read-only.
        """
        with self._lock:  # look up
            if key in self._entries:  # hit: now the most recent one
                self._entries.move_to_end(key)
                return self._entries[key]
        value = make()  # slow work runs without the lock
        for array in arrays_of(value):
            array.setflags(write=False)  # shared from now on
        with self._lock:  # store and make room
            self._entries[key] = value
            self._evict()
        return value

    def _evict(self) -> None:
        """Drop the oldest entries above the limits. Returns: None."""
        while self._entries and (len(self._entries) > self.max_entries
                                 or self.stored_bytes() > self.max_bytes):
            self._entries.popitem(last=False)  # least recently used

    def stored_bytes(self) -> int:
        """Memory of all cached arrays, shared ones counted once.

        Returns:
            Bytes.
        """
        unique = {id(array): array.nbytes for value in self._entries.values()
                  for array in arrays_of(value)}  # by object
        return sum(unique.values())

    def clear(self) -> None:
        """Forget everything. Returns: None."""
        with self._lock:  # no concurrent store
            self._entries.clear()


# one cache per process for uploads, studies and reduced plate maps
CACHE = BoundedCache(settings.CACHE_MAX_BYTES, settings.CACHE_MAX_ENTRIES)
