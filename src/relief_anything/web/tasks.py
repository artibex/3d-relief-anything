"""Functions that run inside worker processes on behalf of the web server.

Usage: ``run_isolated(preview_task, (backends, image_path, request, variant), …)``.
They are module-level functions so a spawned process can import them.
"""
from __future__ import annotations

import zipfile  # "everything" download
from pathlib import Path  # files

# The build, the types it passes around and the two helpers of the server.
from relief_anything.build import Backends, load_backend, run_build
from relief_anything.contracts import (
    Analysis,
    AnalyzeOptions,
    OutputFile,
    ProgressCallback,
    ReliefError,
    ReliefRequest,
    VariantId,
)
from relief_anything.runtime.settings import Settings
from relief_anything.web.surface import encode_surface

STEM = "relief"  # start of every stored file name; never user text
ARCHIVE_NAME = "all.zip"  # everything of one job
PACKED_SUFFIXES = (".3mf", ".zip")  # already compressed
BUILD_SHARE = 0.97  # rest of the progress bar is the archive


def analyse_task(
    _report: ProgressCallback,
    backends: Backends,
    image_path: Path,
    options: AnalyzeOptions,
) -> Analysis:
    """Suggest a palette.

    Args:
        _report: Unused progress callback.
        backends: Engine module name.
        image_path: Stored upload.
        options: Choices of the user.

    Returns:
        The analysis of the engine.
    """
    return load_backend(backends.engine).analyze_image(image_path, options)


def preview_task(
    _report: ProgressCallback,
    backends: Backends,
    image_path: Path,
    request: ReliefRequest,
    variant: VariantId,
) -> bytes:
    """Draw the top view of a variant.

    Args:
        _report: Unused progress callback.
        backends: Engine module name.
        image_path: Stored upload.
        request: Choices of the user.
        variant: Variant to show.

    Returns:
        PNG bytes.
    """
    engine = load_backend(backends.engine)
    return engine.render_preview(image_path, request, variant)


def surface_task(
    _report: ProgressCallback,
    backends: Backends,
    image_path: Path,
    request: ReliefRequest,
    variant: VariantId,
) -> bytes:
    """Compute the height picture of a variant for the 3D view.

    Args:
        _report: Unused progress callback.
        backends: Engine module name.
        image_path: Stored upload.
        request: Choices of the user.
        variant: Variant to show.

    Returns:
        Binary body of the surface route.
    """
    engine = load_backend(backends.engine)
    return encode_surface(engine.preview_surface(image_path, request, variant))


def download_name(slug: str, stored_name: str) -> str:
    """Put the user's image name in front of a stored file name.

    Args:
        slug: Harmless name from slug_of.
        stored_name: File name written by the export.

    Returns:
        Name offered to the browser.
    """
    return f"{slug}_{stored_name.removeprefix(STEM).lstrip('_-')}"


def _write_archive(job_dir: Path, files: list[OutputFile], slug: str) -> None:
    """Pack all files of a job.

    Args:
        job_dir: Folder of the job.
        files: Written files.
        slug: Harmless image name.

    Returns:
        Nothing.
    """
    with zipfile.ZipFile(job_dir / ARCHIVE_NAME, "w") as archive:
        for output in files:
            packed = output.path.suffix in PACKED_SUFFIXES
            # Compressing a 3MF again gains nothing.
            method = zipfile.ZIP_STORED if packed else zipfile.ZIP_DEFLATED
            name = download_name(slug, output.path.name)
            archive.write(output.path, name, compress_type=method)


def build_task(
    report: ProgressCallback,
    settings: Settings,
    backends: Backends,
    job_dir: Path,
    image_path: Path,
    request: ReliefRequest,
    slug: str,
) -> dict:
    """Run a whole build and describe its files.

    Args:
        report: Progress callback.
        settings: Worker and memory limits.
        backends: Engine and export module names.
        job_dir: Folder of the job.
        image_path: Copy of the upload inside the job folder.
        request: Choices of the user.
        slug: Harmless image name for the downloads.

    Returns:
        {"files": [...], "warnings": [...]}.

    Raises:
        ReliefError: Expected failure, or a file outside the output folder.
    """
    out_dir = job_dir / "out"
    result = run_build(
        image_path,
        request,
        STEM,
        out_dir,
        lambda fraction, step: report(fraction * BUILD_SHARE, step),
        settings=settings,
        backends=backends,
    )
    # Downloads are served from this folder only.
    if any(output.path.resolve().parent != out_dir for output in result.files):
        raise ReliefError("internal_error", "export wrote outside the job folder")
    report(BUILD_SHARE, "archive")
    _write_archive(job_dir, result.files, slug)
    # Plain records travel back to the server process.
    files = [
        {
            "file": output.path.name,
            "name": download_name(slug, output.path.name),
            "kind": output.kind,
            "variant": output.variant,
            "size": output.path.stat().st_size,
        }
        for output in result.files
    ]
    return {"files": files, "warnings": result.warnings}
