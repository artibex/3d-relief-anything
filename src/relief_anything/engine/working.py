"""Scale the upload to one print size.

Usage: ``working_image(study, shades, request, long_side_mm)`` crops to
the motif, resamples to the pixel pitch the size needs, pads room for
the margin and returns colours and material mask.
"""
import math  # round up the padding
from dataclasses import dataclass  # result container

import cv2  # resampling, blur
import numpy as np  # arrays

from relief_anything.contracts import ReliefError, ReliefRequest
from relief_anything.engine import settings  # resolution limits
from relief_anything.engine.background import fill_outside, foreground_mask
from relief_anything.engine.classify import Shades
from relief_anything.engine.colour import rgb_to_lab
from relief_anything.engine.outline import enclosing_circle, motif_bounds
from relief_anything.engine.photo import smooth_image
from relief_anything.engine.study import Study, resize_image

CROP_MARGIN_PX = 4  # context around the motif for the filters
PAD_EXTRA_PX = 8  # free pixels beyond the plate edge
MIN_MOTIF_MM = 8.0  # smaller motifs cannot show any detail
CLASSIFY_BLUR_PX = 0.6  # the reference's light denoising


@dataclass(frozen=True, eq=False)
class Working:
    """Image of one print size."""

    lab: np.ndarray  # smoothed colours in Lab
    inside: np.ndarray  # material mask of the motif
    px_mm: float  # estimated pixel pitch
    factor: float  # enlargement against the source
    source_pitch_mm: float  # size of one uploaded pixel on the print


def material_mask(rgb: np.ndarray, alpha: np.ndarray, study: Study,
                  shades: Shades) -> tuple:
    """Smoothed Lab image and material mask at any resolution.

    Args:
        rgb: Image (H, W, 3).
        alpha: Alpha channel.
        study: Image study (mode and background).
        shades: Shade table, its colours refine the mask edges.

    Returns:
        (Lab image, bool mask).
    """
    calm = smooth_image(rgb, study.mode)  # denoise, edges stay
    if study.mode != "photo":  # reference smoothing before classifying
        calm = cv2.GaussianBlur(calm, (0, 0), CLASSIFY_BLUR_PX)
    lab = rgb_to_lab(calm)  # perceptual space
    inside = foreground_mask(lab, alpha, study.background, shades.mains)
    return lab, inside


def motif_long_px(inside: np.ndarray, shape: str) -> float:
    """Length that the requested size refers to.

    Args:
        inside: Material mask.
        shape: Outline shape.

    Returns:
        Longer side of the motif, or the diameter for a round plate.
    """
    if shape == "circle":  # the circle is the object
        return 2.0 * enclosing_circle(inside)[2]
    x0, y0, x1, y1 = motif_bounds(inside)  # the long side of the box
    return float(max(x1 - x0, y1 - y0))


def motif_length_mm(request: ReliefRequest, long_side_mm: float) -> float:
    """Room left for the motif inside margin and rim.

    Args:
        request: Build request.
        long_side_mm: Long side of the whole object.

    Returns:
        Long side of the motif in mm.
    """
    border = max(request.margin_mm, 0.0) + max(request.frame_mm, 0.0)
    room = long_side_mm - 2.0 * border  # both sides
    if room < MIN_MOTIF_MM:  # margin and frame eat the whole plate
        raise ReliefError("size_too_small", "no room left for the motif")
    return room


def padding_px(inside: np.ndarray, shape: str, border_px: float) -> int:
    """Free space needed around the motif.

    Args:
        inside: Cropped material mask.
        shape: Outline shape.
        border_px: Margin plus rim in pixels.

    Returns:
        Pixels to add on every side.
    """
    extra = 0.0  # a round plate sticks out of the box
    if shape == "circle":
        extra = max(enclosing_circle(inside)[2] - min(inside.shape) / 2, 0.0)
    return math.ceil(border_px + extra) + PAD_EXTRA_PX


def cropped_source(study: Study, shades: Shades) -> tuple:
    """Upload limited to the motif and to the largest working size.

    Args:
        study: Image study.
        shades: Shade table.

    Returns:
        (RGBA crop, reduction factor already applied).
    """
    source = study.rgba  # full resolution
    reduced = resize_image(source, min(max(source.shape[:2]),
                                       settings.MAX_WORK_PX))
    factor = reduced.shape[1] / source.shape[1]  # 1 or smaller
    _, inside = material_mask(reduced[..., :3], reduced[..., 3], study,
                              shades)  # find the motif
    if not inside.any():  # nothing left after removing the background
        raise ReliefError("single_colour", "nothing to print in the image")
    x0, y0, x1, y1 = motif_bounds(inside)  # tight box
    rows, cols = inside.shape  # image size
    x0, y0 = max(x0 - CROP_MARGIN_PX, 0), max(y0 - CROP_MARGIN_PX, 0)
    x1, y1 = min(x1 + CROP_MARGIN_PX, cols), min(y1 + CROP_MARGIN_PX, rows)
    return reduced[y0:y1, x0:x1], factor


def working_image(study: Study, shades: Shades, request: ReliefRequest,
                  long_side_mm: float, max_px: int = 0) -> Working:
    """Crop, scale and pad the upload for one print size.

    Args:
        study: Image study.
        shades: Shade table.
        request: Build request.
        long_side_mm: Long side of the whole object.
        max_px: Limit of the object's long side (preview), 0 = none.

    Returns:
        Working image.
    """
    motif_mm = motif_length_mm(request, long_side_mm)  # without border
    crop, reduction = cropped_source(study, shades)  # motif only
    _, rough = material_mask(crop[..., :3], crop[..., 3], study, shades)
    long_px = motif_long_px(rough, request.outline)  # current length
    wanted = motif_mm / settings.WORK_PITCH_MM  # pixels the print needs
    target = min(max(long_px, wanted), settings.MAX_WORK_PX)
    if max_px:  # the preview works small: border included
        target = min(target, max_px * motif_mm / long_side_mm)
    factor = target / long_px  # enlarge or reduce
    scaled = resize_image(crop, max(1, round(max(crop.shape[:2]) * factor)))
    px_mm = motif_mm / target  # pitch on the print
    rgb, alpha = scaled[..., :3], scaled[..., 3]  # colour and opacity
    lab, inside = material_mask(rgb, alpha, study, shades)
    if not inside.any():  # very thin motif vanished while scaling
        raise ReliefError("empty_motif", "motif too fine for this size")
    border_mm = max(request.margin_mm, 0.0) + max(request.frame_mm, 0.0)
    pad = padding_px(inside, request.outline, border_mm / px_mm)
    lab = rgb_to_lab(fill_outside(
        smooth_image(rgb, study.mode), inside))  # no halo colours
    lab = np.pad(lab, ((pad, pad), (pad, pad), (0, 0)), mode="edge")
    return Working(lab, np.pad(inside, pad), px_mm, factor * reduction,
                   px_mm * factor * reduction)
