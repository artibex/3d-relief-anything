"""Widen thin features to the printable minimum.

Usage: ``widen_thin_features(labels, widths_px, ...)`` for the class map
and ``widen_mask(mask, min_px, ...)`` for the silhouette. Thin parts
(outlines, claws, lines) are replaced by discs along their centre line.
"""
import math  # ceil for the pixel grid radius

import numpy as np  # label maps
from scipy import ndimage as ndi  # distance transform, labelling
from skimage.morphology import skeletonize  # centre lines

from relief_anything.engine.classify import UNKNOWN
from relief_anything.engine.parallel import thread_map
from relief_anything.engine.raster import distance_inside, present_labels

THICK_FACTOR = 2.0  # pixels deeper than this many widths are never thin


def thin_centre_lines(mask: np.ndarray, min_px: float,
                      spur_px: int) -> np.ndarray:
    """Centre line pixels of the parts thinner than the minimum.

    Args:
        mask: Bool mask.
        min_px: Minimum width in pixels.
        spur_px: Shorter stubs at corners of thick areas are ignored.

    Returns:
        Bool mask of centre line pixels to be widened.
    """
    radius = distance_inside(mask)  # half width per pixel
    # deep interiors are cut out: thinning them costs one pass per pixel
    skeleton = skeletonize(mask & (radius <= THICK_FACTOR * min_px + 2))
    thin = skeleton & (2.0 * radius - 1.0 < min_px)  # thin parts only
    thick = skeleton & ~thin  # centre line of the thick parts
    parts, count = ndi.label(thin, structure=np.ones((3, 3)))
    if count == 0:  # nothing thin here
        return thin
    sizes = np.bincount(parts.ravel(), minlength=count + 1)  # per part
    near_thick = ndi.binary_dilation(thick, np.ones((3, 3)))  # contact
    touching = np.unique(parts[near_thick & thin])  # at a thick area
    stubs = [i for i in touching if i > 0 and sizes[i] < spur_px]
    return thin & ~np.isin(parts, stubs)  # drop corner stubs


def painted_radius_px(min_px: float) -> float:
    """Disc radius whose painted line is wide enough on the pixel grid.

    Args:
        min_px: Target width in pixels.

    Returns:
        Radius in pixels; a disc of radius r paints 2 floor(r) + 1
        pixels, so min_px / 2 alone can fall short by two pixels.
    """
    grid_radius = math.ceil((min_px - 1.0) / 2.0)  # width >= min_px
    return max(min_px / 2.0, float(grid_radius))  # never below ideal


def widen_mask(mask: np.ndarray, min_px: float, spur_px: int) -> np.ndarray:
    """Give every thin part of one mask the minimum width.

    Args:
        mask: Bool mask.
        min_px: Minimum width in pixels.
        spur_px: Stub limit.

    Returns:
        New bool mask that contains the old one.
    """
    centre = thin_centre_lines(mask, min_px, spur_px)  # thin parts
    if not centre.any():  # already printable
        return mask
    reach = distance_inside(~centre)  # distance to the lines
    return mask | (reach <= painted_radius_px(min_px))


def paint_weighted(labels: np.ndarray, cores: np.ndarray, widths_px: dict,
                   workers: int) -> np.ndarray:
    """Paint a disc around every centre line; wider classes win.

    Args:
        labels: Label map.
        cores: Centre lines labelled with their class, UNKNOWN elsewhere.
        widths_px: Class id to minimum width in pixels.
        workers: Cores for the distance transforms.

    Returns:
        New label map. Every pixel first takes the class of its nearest
        centre line when inside that disc; then a class with a larger
        radius wins where its disc covers the pixel with more margin, so
        a light line squeezed between two dark lines keeps its width.
    """
    has_core = cores != UNKNOWN  # pixels on a centre line
    if not has_core.any():  # nothing is thin
        return labels
    distance, nearest = ndi.distance_transform_edt(
        ~has_core, return_indices=True)  # nearest centre line pixel
    owner = cores[nearest[0], nearest[1]]  # class of that line
    radius_of = np.zeros(256, np.float32)  # painted radius per class
    for value, width in widths_px.items():
        radius_of[value] = painted_radius_px(width)
    margin = radius_of[owner] - distance.astype(np.float32)  # inside >= 0
    out = np.where(margin >= 0, owner, labels)  # nearest line wins
    smallest = min(radius_of[value] for value in widths_px)
    wider = [value for value in np.unique(cores[has_core])
             if radius_of[value] > smallest]  # may beat a nearer owner
    rivals = thread_map(
        lambda value: radius_of[value] - distance_inside(cores != value),
        wider, workers)  # one margin field per wide class
    for value, rival in zip(wider, rivals, strict=True):
        wins = (rival >= 0) & (rival > margin)  # bigger margin wins
        out[wins] = value  # takes the pixel
        margin = np.where(wins, rival, margin)  # new best margin
    return out


def widen_thin_features(labels: np.ndarray, widths_px: dict, spur_px: int,
                        workers: int = 1) -> np.ndarray:
    """Give every thin feature at least its class's minimum width.

    Args:
        labels: Label map.
        widths_px: Class id to minimum width in pixels.
        spur_px: Stub limit.
        workers: Cores that may be used.

    Returns:
        New label map.
    """
    values = present_labels(labels)  # classes of this plate
    lines = thread_map(
        lambda value: thin_centre_lines(
            labels == value, widths_px[value], spur_px),
        values, workers)  # skeleton per class
    cores = np.full(labels.shape, UNKNOWN, np.uint8)  # empty
    for value, line in zip(values, lines, strict=True):
        cores[line] = value  # remember which class owns the line
    return paint_weighted(labels, cores, widths_px, workers)
