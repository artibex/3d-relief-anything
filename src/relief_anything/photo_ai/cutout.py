"""The whole cut-out of one photo: decode, check, predict, clean, write.

Usage: ``codes = write_cut_out(source, target, progress, model_path, memory_mb,
threads)``. The photo is decoded exactly as the engine does it (orientation,
colour profile, working size), so the cut-out matches what the engine would see.
"""
from __future__ import annotations

import os  # atomic replace
from pathlib import Path  # files

import numpy as np  # arrays
from PIL import Image  # PNG writer

from relief_anything.contracts import ProgressCallback, ReliefError
from relief_anything.engine.background import has_transparency
from relief_anything.engine.study import decoded_image  # as the engine reads it
from relief_anything.photo_ai.matte import MATERIAL, clean_colours, drop_stray_parts
from relief_anything.photo_ai.network import open_session, predict_mask
from relief_anything.runtime import resources  # free memory, cgroup limit respected

MIN_SUBJECT_SHARE = 0.03  # a smaller cut-out is no subject, for example a landscape
PNG_LEVEL = 3  # quick; the file stays in the data folder for a day only


def check_memory(memory_mb: int) -> None:
    """Refuse to start the model when the memory would not suffice.

    Args:
        memory_mb: Free memory the run needs.

    Returns:
        Nothing.

    Raises:
        ReliefError: not_enough_memory.
    """
    free_mb = resources.available_memory_mb(reclaim_cache=True)
    if free_mb is not None and free_mb < memory_mb:
        raise ReliefError("not_enough_memory", f"{free_mb} MB free of {memory_mb} MB")


def _predict(model_path: Path, rgb: np.ndarray, threads: int) -> np.ndarray:
    """Run the model once; its memory is free again after the return.

    Args:
        model_path: ONNX file.
        rgb: Photo (H, W, 3) uint8.
        threads: Cores of the run.

    Returns:
        Float32 (H, W) 0..1.
    """
    return predict_mask(open_session(model_path, threads), rgb)


def _write_png(target: Path, rgba: np.ndarray) -> None:
    """Write a PNG so that readers never see half a file.

    Args:
        target: Final path.
        rgba: Pixels (H, W, 4) uint8.

    Returns:
        Nothing.
    """
    draft = target.with_name(f"{target.name}.part")
    try:
        Image.fromarray(rgba).save(draft, "PNG", compress_level=PNG_LEVEL)
        os.replace(draft, target)
    finally:
        # Only left over when writing failed.
        draft.unlink(missing_ok=True)


def write_cut_out(
    source: Path,
    target: Path,
    progress: ProgressCallback,
    model_path: Path | str,
    memory_mb: int,
    threads: int,
) -> tuple[str, ...]:
    """Cut out the subject of a photo; see ``photo_ai.cut_out``.

    Args:
        source: Image file.
        target: PNG to write.
        progress: Receives a fraction and a step key.
        model_path: ONNX file, empty when the feature is off.
        memory_mb: Free memory the model run needs.
        threads: Cores of the run, 0 = automatic.

    Returns:
        () on success, else ("no_subject_found",) or ("already_transparent",).

    Raises:
        ReliefError: ai_unavailable, not_enough_memory or an image error.
    """
    progress(0.05, "subject_load")
    rgba, _size, vector, _effects_removed = decoded_image(source)
    # Drawings and images with real transparency are cut out already.
    if vector or has_transparency(rgba[..., 3]):
        return ("already_transparent",)
    if not model_path or not Path(model_path).is_file():
        raise ReliefError("ai_unavailable", "no model file")
    # Before the model is loaded, because that is what needs the memory.
    check_memory(memory_mb)
    progress(0.15, "subject_model")
    rgb = rgba[..., :3]
    # Pieces are dropped first, so they cannot lift the share over the limit.
    mask = drop_stray_parts(_predict(Path(model_path), rgb, threads))
    if float((mask >= MATERIAL).mean()) < MIN_SUBJECT_SHARE:
        return ("no_subject_found",)
    # Colours are cleaned only for a mask that is used.
    progress(0.85, "subject_edges")
    colours = clean_colours(rgb, mask)
    alpha = np.rint(mask * 255.0).astype(np.uint8)
    # The write is the last step, so a failed run leaves no file.
    progress(0.95, "subject_write")
    _write_png(target, np.dstack([colours, alpha]))
    return ()
