"""Shape of the plate: follow the motif or use a backing shape.

Usage: ``build_outline(motif, shape, offset_px, ...)``. The result is one
connected body: separated parts are joined by bridges.
"""
from dataclasses import dataclass  # result container

import cv2  # drawing and components
import numpy as np  # masks
from scipy import ndimage as ndi  # distance transform, hole filling

from relief_anything.engine import settings  # sizes
from relief_anything.engine.raster import distance_inside

MAX_BRIDGE_ROUNDS = 400  # far more than any lettering needs


@dataclass(frozen=True, eq=False)
class Outline:
    """Plate silhouette and raised rim."""

    mask: np.ndarray  # material of the plate
    rim: np.ndarray  # raised frame, inside the mask
    bridged: bool  # True when parts had to be connected


def drop_specks(motif: np.ndarray, min_px: float) -> np.ndarray:
    """Remove separate motif parts that are too small to print.

    Args:
        motif: Material mask.
        min_px: Smallest area in pixels.

    Returns:
        New mask; the largest part always stays.
    """
    count, parts, stats, _ = cv2.connectedComponentsWithStats(
        motif.astype(np.uint8), connectivity=8)
    if count <= 2:  # zero or one part
        return motif
    areas = stats[1:, cv2.CC_STAT_AREA]  # without the background
    keep = np.flatnonzero((areas >= min_px) | (areas == areas.max())) + 1
    return np.isin(parts, keep)


def motif_bounds(mask: np.ndarray) -> tuple:
    """Bounding box of a mask.

    Args:
        mask: Non-empty bool mask.

    Returns:
        (x0, y0, x1, y1), end exclusive.
    """
    rows = np.flatnonzero(mask.any(axis=1))  # rows with material
    cols = np.flatnonzero(mask.any(axis=0))  # columns with material
    return int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1


def enclosing_circle(mask: np.ndarray) -> tuple:
    """Smallest circle around the material.

    Args:
        mask: Non-empty bool mask.

    Returns:
        (centre x, centre y, radius) in pixels.
    """
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    points = np.concatenate(contours)  # hull points of all parts
    (x, y), radius = cv2.minEnclosingCircle(points)  # pixel centres
    return x + 0.5, y + 0.5, radius + 0.5


def backing_shape(motif: np.ndarray, shape: str,
                  offset_px: float) -> np.ndarray:
    """Plate of the chosen shape around the motif.

    Args:
        motif: Material mask.
        shape: ``motif``, ``rectangle``, ``rounded`` or ``circle``.
        offset_px: Margin plus rim width in pixels.

    Returns:
        Bool mask.
    """
    if shape == "motif":  # follow the silhouette at a distance
        return distance_inside(~motif) <= offset_px
    rows, cols = np.mgrid[:motif.shape[0], :motif.shape[1]] + 0.5
    if shape == "circle":  # around the smallest enclosing circle
        x, y, radius = enclosing_circle(motif)
        return np.hypot(cols - x, rows - y) <= radius + offset_px
    x0, y0, x1, y1 = motif_bounds(motif)  # rectangular plates
    x0, y0 = x0 - round(offset_px), y0 - round(offset_px)
    x1, y1 = x1 + round(offset_px), y1 + round(offset_px)
    corner = 0.0  # sharp by default
    if shape == "rounded":  # radius follows the plate size
        corner = settings.CORNER_RADIUS_SHARE * min(x1 - x0, y1 - y0)
    # distance beyond the inner rectangle of the corner centres
    over_x = np.maximum(np.maximum(x0 + corner - cols, cols - x1 + corner), 0)
    over_y = np.maximum(np.maximum(y0 + corner - rows, rows - y1 + corner), 0)
    inside = (cols > x0) & (cols < x1) & (rows > y0) & (rows < y1)
    return inside & (np.hypot(over_x, over_y) <= corner + 1e-6)


def fill_small_holes(mask: np.ndarray, min_px: float) -> np.ndarray:
    """Close holes too small to be wanted.

    Args:
        mask: Plate mask.
        min_px: Smallest hole that stays open.

    Returns:
        New mask.
    """
    holes = ndi.binary_fill_holes(mask) & ~mask  # enclosed empties
    count, parts, stats, _ = cv2.connectedComponentsWithStats(
        holes.astype(np.uint8), connectivity=4)
    small = np.flatnonzero(stats[1:, cv2.CC_STAT_AREA] < min_px) + 1
    return mask | np.isin(parts, small) if small.size else mask


def solid_cores(mask: np.ndarray, neck_px: float) -> tuple:
    """Parts of the plate that hold together through a wide enough neck.

    Args:
        mask: Plate mask.
        neck_px: Narrowest acceptable connection.

    Returns:
        (label map of the cores, number of cores).
    """
    deep = distance_inside(np.pad(mask, 1))[1:-1, 1:-1]
    core = deep > neck_px / 2  # thin necks disappear
    count, parts = cv2.connectedComponents(mask.astype(np.uint8),
                                           connectivity=4)
    lost = np.setdiff1d(np.arange(1, count), np.unique(parts[core]))
    core |= np.isin(parts, lost)  # tiny separate parts count too
    number, cores = cv2.connectedComponents(core.astype(np.uint8),
                                            connectivity=8)
    return cores, number - 1


def nearest_link(cores: np.ndarray, joined: np.ndarray) -> tuple:
    """Shortest connection from the joined cores to another core.

    Args:
        cores: Core label map.
        joined: Mask of the cores already connected.

    Returns:
        (start point, end point, label of the reached core); points are
        (x, y).
    """
    distance, nearest = ndi.distance_transform_edt(
        ~joined, return_indices=True)  # to the connected part
    others = (cores > 0) & ~joined  # not yet connected
    distance = np.where(others, distance, np.inf)  # only real targets
    row, col = np.unravel_index(int(np.argmin(distance)), distance.shape)
    source = (int(nearest[1, row, col]), int(nearest[0, row, col]))
    return source, (int(col), int(row)), int(cores[row, col])


def connect_parts(mask: np.ndarray, neck_px: float,
                  bridge_px: float) -> tuple:
    """Join separated parts of the plate with bridges.

    Args:
        mask: Plate mask.
        neck_px: Narrowest acceptable connection.
        bridge_px: Width of an added bridge.

    Returns:
        (connected mask, True when a bridge was added).
    """
    cores, number = solid_cores(mask, neck_px)  # separate pieces
    if number <= 1:  # already one sturdy body
        return mask, False
    sizes = np.bincount(cores.ravel())[1:]  # start at the largest core
    joined = cores == int(sizes.argmax()) + 1
    drawn = mask.astype(np.uint8)  # bridges are painted into this
    width = max(1, round(bridge_px))  # line thickness
    for _ in range(min(number - 1, MAX_BRIDGE_ROUNDS)):
        start, end, label = nearest_link(cores, joined)  # closest gap
        cv2.line(drawn, start, end, 1, thickness=width)  # the bridge
        joined |= cores == label  # now part of the body
    return drawn.astype(bool), True


def build_outline(motif: np.ndarray, shape: str, margin_px: float,
                  frame_px: float, px_mm: float) -> Outline:
    """Plate silhouette with margin and optional raised rim.

    Args:
        motif: Material mask with enough padding around it.
        shape: Outline shape of the request.
        margin_px: Base border around the motif.
        frame_px: Width of the raised rim, 0 for none.
        px_mm: Pixel pitch, for the fixed millimetre sizes.

    Returns:
        Outline.
    """
    plate = backing_shape(motif, shape, margin_px + frame_px)  # raw shape
    plate = fill_small_holes(plate, settings.MIN_HOLE_MM2 / px_mm ** 2)
    plate, bridged = connect_parts(
        plate, settings.NECK_MM / px_mm, settings.BRIDGE_MM / px_mm)
    rim = np.zeros(plate.shape, bool)  # no frame by default
    if frame_px > 0:  # band along the outer edge
        depth = distance_inside(np.pad(plate, 1))[1:-1, 1:-1]
        rim = plate & (depth <= frame_px)
    return Outline(plate, rim, bridged)
