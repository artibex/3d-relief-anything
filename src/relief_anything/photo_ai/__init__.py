"""Optional cut-out of the main subject of a photo with the ready-made BiRefNet-lite.

Usage: ``if available(): warnings = cut_out(photo, target, progress)``. The
feature is off unless RELIEF_PHOTO_AI_MODEL names the model file and the
``photo-ai`` extra (onnxruntime) is installed. Importing this package is cheap.
"""
from __future__ import annotations

import importlib.util  # is onnxruntime installed?
from pathlib import Path  # model and image files

from relief_anything.contracts import ProgressCallback  # progress reports
from relief_anything.runtime.settings import Settings  # RELIEF_PHOTO_AI_* variables

__all__ = ["available", "cut_out"]


def available(model_path: Path | str | None = None) -> bool:
    """Tell whether subjects can be cut out, without loading anything.

    Args:
        model_path: Model file, default from RELIEF_PHOTO_AI_MODEL.

    Returns:
        True when the model file exists and onnxruntime is installed.
    """
    if model_path is None:
        model_path = Settings.from_env().photo_ai_model
    # An empty setting switches the feature off.
    if not model_path or not Path(model_path).is_file():
        return False
    return importlib.util.find_spec("onnxruntime") is not None


def cut_out(
    source: Path,
    target: Path,
    progress: ProgressCallback,
    model_path: Path | str | None = None,
    memory_mb: int | None = None,
    threads: int = 0,
) -> tuple[str, ...]:
    """Write the main subject of a photo as RGBA PNG, in this process.

    Callers that serve others run this through ``isolated.run_cut_out``.

    Args:
        source: Image file of any accepted kind.
        target: PNG to write atomically; left alone when a warning is returned.
        progress: Receives a fraction and a step key.
        model_path: Model file, default from RELIEF_PHOTO_AI_MODEL.
        memory_mb: Free memory needed, default from RELIEF_PHOTO_AI_MEMORY_MB.
        threads: Cores of the model run, 0 lets onnxruntime choose.

    Returns:
        () when the cut-out was written, else one code that says why the
        original image is to be used: no_subject_found or already_transparent.

    Raises:
        ReliefError: ai_unavailable, not_enough_memory or an image error.
    """
    # The pipeline needs the numeric libraries, so it is loaded on first use.
    from relief_anything.photo_ai.cutout import write_cut_out

    settings = Settings.from_env()
    return write_cut_out(
        Path(source),
        Path(target),
        progress,
        model_path or settings.photo_ai_model,
        settings.photo_ai_memory_mb if memory_mb is None else memory_mb,
        threads,
    )
