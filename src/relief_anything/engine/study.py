"""Study an upload: size, background, mode and colour groups.

Usage: ``study_image(path, mode, background)`` is shared by the colour
analysis, the preview and the build, so all three see the same colours.
"""
from dataclasses import dataclass  # study container

import cv2  # resampling
import numpy as np  # arrays

from relief_anything.contracts import ReliefError  # expected failures
from relief_anything.engine import settings  # limits
from relief_anything.engine.background import (
    Background,
    detect_background,
    foreground_mask,
)

# repeated calls of a warm process
from relief_anything.engine.cache import CACHE, file_identity
from relief_anything.engine.colour import rgb_to_lab
from relief_anything.engine.loading import read_image
from relief_anything.engine.palette import find_colour_groups

# denoising and flat/photo decision
from relief_anything.engine.photo import detect_mode, smooth_image

MIN_MOTIF_PX = 16  # fewer material pixels are no motif
REFINE_SHARE = 0.005  # a mask change that justifies a second pass


@dataclass(frozen=True, eq=False)
class Study:
    """Everything known about an image before a size is chosen."""

    rgba: np.ndarray  # upload, at most at the working resolution
    size: tuple  # (width, height) of the upload in pixels
    vector: bool  # True for SVG input
    background: Background  # how the outside is recognised
    mode: str  # "flat" or "photo"
    lab: np.ndarray  # smoothed analysis image in Lab
    inside: np.ndarray  # material mask of the analysis image
    key: tuple  # file identity and options, for cached results
    effects_removed: bool = False  # the drawing was rendered without its filters


def resize_image(image: np.ndarray, long_side_px: int) -> np.ndarray:
    """Resample so the longer side has the given length.

    Args:
        image: Array (H, W) or (H, W, C) uint8.
        long_side_px: Wanted length of the longer side.

    Returns:
        Resampled copy (area filter down, cubic filter up).
    """
    rows, cols = image.shape[:2]  # current size
    scale = long_side_px / max(rows, cols)  # same factor on both axes
    size = (max(1, round(cols * scale)), max(1, round(rows * scale)))
    if size == (cols, rows):  # nothing to do
        return image
    method = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC  # smooth
    return cv2.resize(image, size, interpolation=method)


def decoded_image(path) -> tuple:
    """Decode an upload and limit it to the working size.

    Args:
        path: Upload location.

    Returns:
        (RGBA image, (width, height) of the upload, True for SVG, True when the
        effects of the drawing are missing).
    """
    full, vector, effects_removed = read_image(path)  # size limits applied here
    size = (full.shape[1], full.shape[0])  # as uploaded
    rgba = resize_image(full, min(max(size), settings.MAX_WORK_PX))  # keep
    return rgba, size, vector, effects_removed


def study_image(path, mode: str = "auto",
                background_mode: str = "auto") -> Study:
    """Study of an upload, computed once per file and options.

    Args:
        path: Upload location.
        mode: ``auto``, ``flat`` or ``photo``.
        background_mode: ``auto``, ``keep`` or ``remove``.

    Returns:
        The study of the image, shared and read-only.
    """
    identity = file_identity(path)  # changes when the file does
    key = (identity, mode, background_mode)  # all inputs of the study
    return CACHE.get_or_make(("study", *key), lambda: examine_image(
        path, identity, mode, background_mode))


def examine_image(path, identity: tuple, mode: str,
                  background_mode: str) -> Study:
    """Load an image and recognise background and mode.

    Args:
        path: Upload location.
        identity: Result of ``file_identity``.
        mode: ``auto``, ``flat`` or ``photo``.
        background_mode: ``auto``, ``keep`` or ``remove``.

    Returns:
        The study of the image.
    """
    # other options reuse the decoded pixels
    rgba, size, vector, effects_removed = CACHE.get_or_make(
        ("image", identity), lambda: decoded_image(path))
    small = resize_image(rgba, min(max(rgba.shape[:2]), settings.ANALYSIS_PX))
    rgb, alpha = small[..., :3], small[..., 3]  # colour and transparency
    background = detect_background(rgb, alpha, background_mode)
    calm = smooth_image(rgb, "flat")  # mild denoising for measurements
    lab = rgb_to_lab(calm)  # perceptual space
    inside = foreground_mask(lab, alpha, background)  # material pixels
    if inside.sum() < MIN_MOTIF_PX:  # one uniform colour everywhere
        raise ReliefError("single_colour", "nothing to print in the image")
    resolved = detect_mode(lab, inside) if mode == "auto" else mode
    if resolved == "photo":  # stronger smoothing before quantising
        lab = rgb_to_lab(smooth_image(rgb, resolved))
    return Study(rgba, size, vector, background, resolved, lab, inside,
                 (identity, mode, background_mode), effects_removed)


def colour_groups(study: Study) -> list:
    """Colour groups of a flat image, measured once per study.

    Args:
        study: Result of ``study_image``.

    Returns:
        ColourGroup list, largest area first.
    """
    return list(CACHE.get_or_make(
        ("groups", *study.key), lambda: tuple(measure_groups(study))))


def measure_groups(study: Study) -> list:
    """Measure the colour groups of a flat image.

    Args:
        study: Result of ``study_image``.

    Returns:
        ColourGroup list, largest area first.
    """
    ground = study.background.colour_lab  # explains edge fringes
    groups = find_colour_groups(study.lab, study.inside, ground)
    if study.background.colour_lab is None:  # mask cannot be refined
        return groups
    centres = np.array([group.centre for group in groups])  # motif colours
    alpha = np.full(study.inside.shape, 255, np.uint8)  # opaque image
    inside = foreground_mask(study.lab, alpha, study.background, centres)
    changed = float((inside != study.inside).mean())  # share of pixels
    if inside.sum() < MIN_MOTIF_PX or changed < REFINE_SHARE:
        return groups  # the halo is too small to matter
    return find_colour_groups(study.lab, inside, ground)  # without halo
