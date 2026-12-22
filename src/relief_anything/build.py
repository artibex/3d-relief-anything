"""Turn one image into printable files: analysis, build_variant, write_variant.

Usage: ``result = run_build(image_path, request, stem, out_dir, progress)``. The
variants are built in parallel processes that share the CPU cores, as far as
RELIEF_WORKERS and the free memory allow. The result does not depend on the
number of processes.
"""
from __future__ import annotations

import importlib  # engine and export are loaded only when needed
from collections.abc import Callable  # type of the variant hook
from dataclasses import dataclass, replace  # job records
from pathlib import Path  # image and output folder
from types import ModuleType  # type of a loaded backend

from relief_anything.contracts import (
    AnalyzeOptions,
    BuildResult,
    PrinterInfo,
    ProgressCallback,
    ReliefError,
    ReliefRequest,
    VariantId,
)
from relief_anything.web import resources  # usable cores and memory
from relief_anything.web.processes import Limits, Task, supervise  # parallel runs
from relief_anything.web.settings import Settings  # RELIEF_* variables

ANALYSIS_SHARE = 0.02  # part of the progress bar before the first variant
MODEL_SHARE = 0.9  # part of one variant spent in build_variant
WORKER_MEMORY_SHARE = 0.85  # of the build limit, the rest is for this process


@dataclass(frozen=True)
class Backends:
    """Module names of the two packages the build calls."""

    engine: str = "relief_anything.engine"
    export: str = "relief_anything.export"


@dataclass(frozen=True)
class VariantJob:
    """Everything a worker needs to produce the files of one variant."""

    image_path: Path
    request: ReliefRequest
    variant: VariantId
    workers: int  # cores for build_variant
    printer: PrinterInfo
    stem: str
    out_dir: Path
    backends: Backends
    after_variant: Callable | None  # picklable hook (model, out_dir)


def load_backend(module_name: str) -> ModuleType:
    """Import the engine or export package.

    Args:
        module_name: Full module name.

    Returns:
        The imported module.

    Raises:
        ReliefError: The package is not installed or cannot be imported.
    """
    try:
        return importlib.import_module(module_name)
    except ImportError as error:
        raise ReliefError("engine_unavailable", str(error.name)) from error


def plan_parallel(
    variant_count: int,
    workers: int,
    memory_mb: int | None,
    variant_memory_mb: int,
    size_count: int = 1,
) -> tuple[int, list[int]]:
    """Decide how many variants run at once and how many cores each gets.

    Args:
        variant_count: Variants to build.
        workers: Cores available for this build.
        memory_mb: Memory available for this build, None when unknown.
        variant_memory_mb: Estimated memory of one variant process.
        size_count: Plate sizes per variant; the engine computes them in processes.

    Returns:
        Number of parallel processes and the core share of every variant.
    """
    processes = max(1, min(variant_count, workers))
    slots = None if memory_mb is None else max(1, memory_mb // variant_memory_mb)
    # Too little memory means fewer processes, each with more cores.
    if slots is not None:
        processes = min(processes, slots)
    base, spare = divmod(max(workers, 1), processes)
    # Spare cores are only safe to hand out when all variants run together.
    if variant_count > processes:
        spare = 0
    shares = [max(1, base + (index < spare)) for index in range(variant_count)]
    # Every plate computed at the same time needs memory of its own.
    if slots is not None and size_count > 1:
        shares = [min(share, max(1, slots // processes)) for share in shares]
    return processes, shares


def build_one(report: ProgressCallback, job: VariantJob) -> BuildResult:
    """Build and write one variant.

    Args:
        report: Progress callback for this variant, 0 to 1.
        job: What to build.

    Returns:
        Files and warnings of the variant.
    """
    engine = load_backend(job.backends.engine)
    export = load_backend(job.backends.export)

    def model_progress(fraction: float, step: str) -> None:
        """Map the engine progress onto this variant.

        Args:
            fraction: Engine progress, 0 to 1.
            step: Engine step key.

        Returns:
            Nothing.
        """
        report(fraction * MODEL_SHARE, f"{job.variant}:{step}")

    model = engine.build_variant(
        job.image_path, job.request, job.variant, model_progress, workers=job.workers
    )
    report(MODEL_SHARE, f"{job.variant}:files")
    # Notes of the engine become warnings of the job.
    result = BuildResult(warnings=list(model.notes))
    # Too large plates are still written, so the user can rescale or split them.
    fits = all(
        export.check_fit(
            job.printer, plate.size_mm[:2], job.variant, len(model.filaments)
        )
        for plate in model.plates
    )
    if not fits:
        result.warnings.append("too_large_for_printer")
    try:
        result.files = list(
            export.write_variant(model, job.printer, job.stem, job.out_dir)
        )
    except ReliefError as error:
        # Other variants may still fit, for example without the prime tower.
        if error.code != "plate_too_small":
            raise
        return BuildResult(warnings=[f"plate_too_small_{job.variant}"])
    if job.after_variant:
        # The web server derives its 3D model from the same data.
        job.after_variant(model, job.out_dir)
    report(1.0, f"{job.variant}:done")
    return result


def _run_jobs(
    jobs: list[VariantJob], processes: int, memory_mb: int, progress: ProgressCallback
) -> list[BuildResult]:
    """Run the variant jobs here or in worker processes.

    Args:
        jobs: One job per variant.
        processes: Number of parallel processes.
        memory_mb: Memory bound of all workers together.
        progress: Callback for the whole build.

    Returns:
        Results in the order of the jobs.
    """
    fractions = [0.0] * len(jobs)

    def update(index: int, fraction: float, step: str) -> None:
        """Combine the progress of all variants.

        Args:
            index: Which variant reports.
            fraction: Its progress.
            step: Its step key.

        Returns:
            Nothing.
        """
        fractions[index] = fraction
        done = sum(fractions) / len(fractions)
        progress(ANALYSIS_SHARE + (1 - ANALYSIS_SHARE) * done, step)

    # One process at a time needs no worker: this process already is one.
    if processes == 1:
        return [
            build_one(lambda fraction, step, i=i: update(i, fraction, step), job)
            for i, job in enumerate(jobs)
        ]
    tasks = [Task(build_one, (job,), threads=job.workers) for job in jobs]
    return supervise(
        tasks,
        Limits(memory_mb=memory_mb),
        slots=processes,
        on_progress=update,
        own_group=False,
    )


def _run_with_fallback(
    jobs: list[VariantJob], processes: int, memory_mb: int, progress: ProgressCallback
) -> list[BuildResult]:
    """Run the jobs; repeat them one core at a time when memory runs out.

    Args:
        jobs: One job per variant.
        processes: Planned number of parallel processes.
        memory_mb: Memory bound of the whole build.
        progress: Callback for the whole build.

    Returns:
        Results in the order of the jobs.

    Raises:
        ReliefError: Also when the careful second run fails.
    """
    # The reserve lets this run stop before the server stops the whole job.
    variants_mb = int(memory_mb * WORKER_MEMORY_SHARE)
    try:
        return _run_jobs(jobs, processes, variants_mb, progress)
    except ReliefError as error:
        careful = processes == 1 and all(job.workers == 1 for job in jobs)
        # Only a memory failure can be cured by running more carefully.
        if error.code != "memory_limit" or careful:
            raise
    careful_jobs = [replace(job, workers=1) for job in jobs]
    return _run_jobs(careful_jobs, 1, variants_mb, progress)


def run_build(
    image_path: Path,
    request: ReliefRequest,
    stem: str,
    out_dir: Path,
    progress: ProgressCallback,
    *,
    settings: Settings | None = None,
    backends: Backends | None = None,
    after_variant: Callable | None = None,
) -> BuildResult:
    """Produce all requested files of one image.

    Args:
        image_path: Source image.
        request: User choices; an empty palette is filled by the analysis.
        stem: Start of every output file name.
        out_dir: Folder for the files, created when missing.
        progress: Receives the total fraction and a step key.
        settings: Worker and memory limits, default from the environment.
        backends: Engine and export modules, default the real ones.
        after_variant: Picklable hook (model, out_dir) run for every variant.

    Returns:
        Files of all variants in request order, warnings without repeats.

    Raises:
        ReliefError: Expected failure of analysis, engine, export or a worker.
    """
    settings = settings or Settings.from_env()
    backends = backends or Backends()
    engine = load_backend(backends.engine)
    # Fail before any work when a package is missing.
    export = load_backend(backends.export)
    progress(0.0, "analyse")
    warnings: list[str] = []
    # Without a chosen palette the suggestion of the analysis is used.
    if not request.palette:
        options = AnalyzeOptions(mode=request.mode, background=request.background)
        analysis = engine.analyze_image(image_path, options)
        request = replace(request, palette=analysis.palette)
        # The user did not see these warnings in a preview.
        warnings.extend(analysis.warnings)
    printer = export.get_printer(request.printer_id, request.bed_mm)
    out_dir.mkdir(parents=True, exist_ok=True)
    workers = resources.worker_count(settings.workers)
    # The build stays within its setting and within what is free right now.
    free_mb = resources.available_memory_mb()
    memory_mb = settings.build_memory_mb
    usable_mb = memory_mb if free_mb is None else min(memory_mb, free_mb)
    processes, shares = plan_parallel(
        len(request.variants),
        workers,
        usable_mb,
        settings.variant_memory_mb,
        len(request.long_sides_mm),
    )
    # One job per variant, each with its own share of the cores.
    jobs = [
        VariantJob(
            image_path,
            request,
            variant,
            share,
            printer,
            stem,
            out_dir,
            backends,
            after_variant,
        )
        for variant, share in zip(request.variants, shares, strict=True)
    ]
    result = BuildResult(warnings=warnings)
    for part in _run_with_fallback(jobs, processes, memory_mb, progress):
        result.files.extend(part.files)
        # Request order, not completion order.
        result.warnings.extend(part.warnings)
    if not result.files:
        raise ReliefError("plate_too_small", "no variant fits this printer")
    # Every variant may report the same note about the image.
    result.warnings = list(dict.fromkeys(result.warnings))
    progress(1.0, "done")
    return result
