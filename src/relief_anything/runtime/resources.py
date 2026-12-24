"""How many CPU cores and how much memory this process may really use.

Usage: ``worker_count(configured)`` and ``available_memory_mb()``. Inside a
container the cgroup limits count, not the figures of the host.
"""
from __future__ import annotations

import math  # rounding of fractional CPU quotas
import os  # CPU affinity of this process
from pathlib import Path  # cgroup and proc files

from relief_anything.units import MEGABYTE  # bytes per megabyte

CGROUP_ROOT = Path("/sys/fs/cgroup")  # the container's own control group
MEMINFO_PATH = Path("/proc/meminfo")  # memory figures of the kernel


def _read_text(path: Path) -> str:
    """Read a small kernel file.

    Args:
        path: File to read.

    Returns:
        Stripped content, or an empty string when the file is not readable.
    """
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def cgroup_cpu_quota(root: Path = CGROUP_ROOT) -> float | None:
    """Read the CPU quota of the control group (v2, then v1).

    Args:
        root: Mount point of the control group file system.

    Returns:
        Number of cores the quota allows, or None without a quota.
    """
    # cgroup v2 keeps "<quota> <period>" or "max <period>" in one file.
    fields = _read_text(root / "cpu.max").split()
    if len(fields) != 2:
        # cgroup v1 splits the same pair into two files.
        fields = [
            _read_text(root / "cpu" / "cpu.cfs_quota_us"),
            _read_text(root / "cpu" / "cpu.cfs_period_us"),
        ]
    # "max" and -1 both mean that no quota is set.
    if not all(field.isdigit() for field in fields) or int(fields[1]) == 0:
        return None
    return int(fields[0]) / int(fields[1])


def available_cores(root: Path = CGROUP_ROOT) -> int:
    """Count the cores usable without oversubscription.

    Args:
        root: Mount point of the control group file system.

    Returns:
        At least 1; the smaller of CPU affinity and cgroup quota.
    """
    cores = len(os.sched_getaffinity(0))
    quota = cgroup_cpu_quota(root)
    # A fractional quota is rounded down so threads are never throttled.
    if quota is not None:
        cores = min(cores, max(1, math.floor(quota)))
    return max(1, cores)


def worker_count(configured: int, root: Path = CGROUP_ROOT) -> int:
    """Apply the RELIEF_WORKERS setting to the usable cores.

    Args:
        configured: Wanted number of cores, 0 = all usable ones.
        root: Mount point of the control group file system.

    Returns:
        Number of cores to use, at least 1.
    """
    cores = available_cores(root)
    return min(configured, cores) if configured > 0 else cores


def _droppable_cache_bytes(root: Path) -> int:
    """Read how much page cache the control group can give back at once.

    Args:
        root: Mount point of the control group file system.

    Returns:
        Bytes of inactive file cache, 0 when unknown.
    """
    # Each line of the table is a name and a number of bytes.
    for line in _read_text(root / "memory.stat").splitlines():
        name, _, value = line.partition(" ")
        if name == "inactive_file" and value.isdigit():
            return int(value)
    # cgroup v1 or a host without control groups has no such line.
    return 0


def available_memory_mb(
    root: Path = CGROUP_ROOT,
    meminfo: Path = MEMINFO_PATH,
    reclaim_cache: bool = False,
) -> int | None:
    """Estimate the memory that new processes may still take.

    Args:
        root: Mount point of the control group file system.
        meminfo: Kernel memory table.
        reclaim_cache: Count unused file cache of the cgroup as free.

    Returns:
        Free megabytes (smaller of host and cgroup), None when unknown.
    """
    candidates = []
    # MemAvailable already counts reclaimable caches of the host.
    for line in _read_text(meminfo).splitlines():
        if line.startswith("MemAvailable:"):
            candidates.append(int(line.split()[1]) // 1024)
    # A limited container may use less than the host still has free.
    limit = _read_text(root / "memory.max")
    used = _read_text(root / "memory.current")
    if limit.isdigit() and used.isdigit():
        # The kernel drops inactive file pages before it kills anything.
        cache = _droppable_cache_bytes(root) if reclaim_cache else 0
        candidates.append(max(0, int(limit) - int(used) + cache) // MEGABYTE)
    # The tighter of both figures counts.
    return min(candidates) if candidates else None
