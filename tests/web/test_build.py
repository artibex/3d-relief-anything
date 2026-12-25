"""Behaviour of run_build, the process supervisor and the resource limits."""
from __future__ import annotations

import os  # current process id
from pathlib import Path  # output folders

import numpy as np  # memory reservation
import pytest  # fixtures and raises

from relief_anything import build  # unit under test
from relief_anything.contracts import ReliefError, ReliefRequest
from relief_anything.runtime import processes, resources, worker_setup
from relief_anything.runtime.settings import Settings

from .conftest import FAKES, is_alive, recorded_pids, wait_until


def run(logo_path: Path, out_dir: Path, workers: int, **request_options):
    """Build all variants with the fakes.

    Args:
        logo_path: Input image.
        out_dir: Output folder.
        workers: RELIEF_WORKERS value.
        request_options: Fields of ReliefRequest.

    Returns:
        (BuildResult, progress records).
    """
    seen: list[tuple[float, str]] = []
    result = build.run_build(
        logo_path,
        ReliefRequest(palette=(), **request_options),
        "relief",
        out_dir,
        lambda fraction, step: seen.append((fraction, step)),
        settings=Settings(workers=workers),
        backends=FAKES,
    )
    return result, seen


def test_build_writes_every_variant_in_request_order(logo_path, tmp_path):
    """Files follow the order of the variants and progress ends at 1."""
    result, seen = run(logo_path, tmp_path / "out", 1, variants=("parts", "two"))
    assert [f.variant for f in result.files] == ["parts", "parts", "two", "two"]
    assert all(f.path.stat().st_size > 0 for f in result.files)
    # Repeated notes of the variants appear once.
    assert result.warnings == ["parts_bridged"]
    fractions = [fraction for fraction, _ in seen]
    assert fractions == sorted(fractions) and fractions[-1] == 1.0


def test_result_is_identical_for_every_number_of_workers(
    logo_path, tmp_path, pid_dir, monkeypatch
):
    """One core in-process and several processes give the same bytes."""
    monkeypatch.setattr(resources, "available_cores", lambda root=None: 6)
    serial, _ = run(logo_path, tmp_path / "serial", 1)
    serial_pids = set(recorded_pids(pid_dir, "build"))
    # Separate the markers of the two runs.
    for marker in pid_dir.iterdir():
        marker.unlink()
    parallel, _ = run(logo_path, tmp_path / "parallel", 6)
    parallel_pids = set(recorded_pids(pid_dir, "build"))
    # One worker builds in this process.
    assert serial_pids == {os.getpid()}
    assert len(parallel_pids) == 3 and os.getpid() not in parallel_pids
    contents = [
        [(f.path.name, f.kind, f.path.read_bytes()) for f in result.files]
        for result in (serial, parallel)
    ]
    assert contents[0] == contents[1]
    # Warnings do not depend on the workers either.
    assert serial.warnings == parallel.warnings
    # Six cores for three variants: two each.
    names = sorted(path.name.rsplit("-", 1)[0] for path in pid_dir.glob("build-*"))
    assert names == ["build-parts-2", "build-swap-2", "build-two-2"]


def test_too_large_plate_is_reported(logo_path, tmp_path):
    """A variant that does not fit is left out, the others stay."""
    options = {"printer_id": "bambu_a1mini", "long_sides_mm": (200.0,)}
    result, _ = run(logo_path, tmp_path / "out", 1, **options)
    assert "too_large_for_printer" in result.warnings
    # The parts version did not fit and says so.
    assert "plate_too_small_parts" in result.warnings
    assert [f.variant for f in result.files] == ["two", "two", "swap", "swap"]
    with pytest.raises(ReliefError) as caught:
        run(logo_path, tmp_path / "none", 1, variants=("parts",), **options)
    # With nothing left to write the build fails.
    assert caught.value.code == "plate_too_small"


@pytest.mark.parametrize("workers", [1, 3])
def test_too_little_memory_repeats_one_core_at_a_time(
    logo_path, tmp_path, monkeypatch, workers
):
    """A memory failure of the parallel run leads to a careful second run."""
    monkeypatch.setattr(resources, "available_cores", lambda root=None: 6)
    calls: list[tuple[int, list[int]]] = []
    real_run = build._run_jobs

    def first_run_fails(jobs, processes_count, memory_mb, progress):
        """Record the plan and fail the first time only."""
        calls.append((processes_count, [job.workers for job in jobs]))
        if len(calls) == 1:
            raise ReliefError("memory_limit")
        # Later calls run for real.
        return real_run(jobs, processes_count, memory_mb, progress)

    monkeypatch.setattr(build, "_run_jobs", first_run_fails)
    if workers == 1:
        # Already careful: there is nothing left to try.
        with pytest.raises(ReliefError):
            run(logo_path, tmp_path / "out", workers)
        assert len(calls) == 1
        return
    # The second attempt succeeds.
    result, _ = run(logo_path, tmp_path / "out", workers)
    assert calls[1] == (1, [1, 1, 1]) and len(result.files) == 6


def test_missing_engine_is_a_known_error(logo_path, tmp_path):
    """Without the engine package the build fails with a stable code."""
    with pytest.raises(ReliefError) as caught:
        build.run_build(
            logo_path,
            ReliefRequest(palette=()),
            "relief",
            tmp_path / "out",
            lambda *_: None,
            backends=build.Backends(engine="no_such_engine"),
        )
    assert caught.value.code == "engine_unavailable"


def test_failing_variant_process_ends_the_build(
    logo_path, tmp_path, pid_dir, monkeypatch
):
    """A crash in one variant worker stops all of them."""
    monkeypatch.setattr(resources, "available_cores", lambda root=None: 3)
    request = ReliefRequest(palette=())
    # The analysis runs here; only the workers must crash.
    fake = build.load_backend(FAKES.engine)
    request = ReliefRequest(
        palette=fake.analyze_image(logo_path, build.AnalyzeOptions()).palette
    )
    monkeypatch.setenv("FAKE_ENGINE_FAULT", "crash")
    with pytest.raises(ReliefError) as caught:
        # The module name does not exist.
        build.run_build(
            logo_path,
            request,
            "relief",
            tmp_path / "out",
            lambda *_: None,
            settings=Settings(workers=3),
            backends=FAKES,
        )
    assert caught.value.code == "worker_crashed"
    # The analysis above ran in this process, which has recorded itself as well.
    workers = set(recorded_pids(pid_dir, "worker")) - {os.getpid()}
    wait_until(lambda: not any(map(is_alive, workers)))


@pytest.mark.parametrize(
    ("variants", "workers", "memory_mb", "expected"),
    [
        (3, 12, 8192, (3, [4, 4, 4])),
        (3, 8, 8192, (3, [3, 3, 2])),
        (3, 8, 2048, (2, [4, 4, 4])),
        (3, 1, 8192, (1, [1, 1, 1])),
        (3, 12, 100, (1, [12, 12, 12])),
        (1, 6, None, (1, [6])),
    ],
)
def test_cores_are_split_without_oversubscription(
    variants, workers, memory_mb, expected
):
    """Concurrent shares never exceed the cores."""
    processes_count, shares = build.plan_parallel(variants, workers, memory_mb, 1024)
    assert (processes_count, shares) == expected
    assert sum(shares[:processes_count]) <= workers


def test_several_sizes_lower_the_cores_of_a_variant():
    """Plates are computed in processes, so memory also bounds them."""
    assert build.plan_parallel(3, 12, 3072, 1024, size_count=3) == (3, [1, 1, 1])
    assert build.plan_parallel(1, 12, 3072, 1024, size_count=3) == (1, [3])


def test_cgroup_limits_cores_and_memory(tmp_path):
    """Container limits count more than the figures of the host."""
    (tmp_path / "cpu.max").write_text("150000 100000\n")
    (tmp_path / "memory.max").write_text(str(2048 * 1024 * 1024))
    (tmp_path / "memory.current").write_text(str(512 * 1024 * 1024))
    # Host figures, larger than the container limit.
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemAvailable:    9000000 kB\n")
    assert resources.available_cores(tmp_path) == 1
    assert resources.worker_count(8, tmp_path) == 1
    # Limit minus current use.
    assert resources.available_memory_mb(tmp_path, meminfo) == 1536
    # Without limits the host figures apply.
    (tmp_path / "cpu.max").write_text("max 100000\n")
    (tmp_path / "memory.max").write_text("max\n")
    assert resources.cgroup_cpu_quota(tmp_path) is None
    assert resources.available_memory_mb(tmp_path, meminfo) == 8789


def report_threads(report, name: str) -> str:
    """Return one thread variable of the worker (runs in the child)."""
    return os.environ[name]


def test_worker_thread_pools_are_capped():
    """Numeric libraries get exactly the share of cores."""
    for name in worker_setup.THREAD_VARIABLES:
        value = processes.run_isolated(
            report_threads, (name,), processes.Limits(), threads=3
        )
        assert value == "3"


def reserve_memory(report, megabytes: int) -> int:
    """Reserve memory without using it, as thread pools do (runs in the child)."""
    return np.empty(megabytes * processes.MEGABYTE, np.uint8).nbytes


def test_reserved_memory_is_not_counted_as_used():
    """Many threads on a photo once aborted builds that used 0.6 of 3 GB."""
    limits = processes.Limits(memory_mb=512)
    assert processes.run_isolated(reserve_memory, (1024,), limits) == 1024**3
    # The kernel still stops a single absurd request.
    with pytest.raises(ReliefError, match="memory_limit"):
        processes.run_isolated(reserve_memory, (4096,), limits)


@pytest.mark.parametrize(
    ("setting", "value"),
    [("RELIEF_MAX_UPLOAD_MB", "0"), ("RELIEF_WORKERS", "two")],
)
def test_wrong_setting_stops_the_start(setting, value):
    """The message names the variable."""
    with pytest.raises(ValueError, match=setting):
        Settings.from_env({setting: value})


def test_settings_from_environment():
    """Values are converted, root path and origins normalised."""
    settings = Settings.from_env(
        {
            "RELIEF_ROOT_PATH": "relief/",
            "RELIEF_TRUSTED_PROXIES": "10.0.0.0/8, 127.0.0.1",
            "RELIEF_ALLOWED_ORIGINS": "https://Example.org/",
            "RELIEF_WORKERS": "0",
        }
    )
    assert settings.root_path == "/relief"
    assert [str(net) for net in settings.trusted_proxies] == [
        "10.0.0.0/8",
        "127.0.0.1/32",
    ]
    # Scheme and host compare in lower case.
    assert settings.allowed_origins == ("https://example.org",)
    assert settings.workers == 0
