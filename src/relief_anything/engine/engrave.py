"""Fine dark strokes inside the top colour become a same-colour recess.

Usage: ``find_strokes(...)`` on the unwidened class map, then
``widen_strokes(...)`` on the widened one. This is the reference rule
for fur and hatching: widened to 0.45 mm such strokes read as scattered
black spots, so they are engraved in the top colour instead.

It only applies when the top colour is clearly lighter than the darkest
colour, is visibly shaded (metal, not a flat design area) and carries
many strokes; otherwise thin lines are drawing and are widened.
"""
from dataclasses import dataclass  # stroke limits

import cv2  # connected components, closing
import numpy as np  # masks
from scipy import ndimage as ndi  # distance transform, dilation
from skimage.morphology import skeletonize  # stroke length

from relief_anything.engine import settings  # thresholds
from relief_anything.engine.raster import distance_inside
from relief_anything.engine.widen import painted_radius_px, thin_centre_lines

BODY_DEPTH_SHARE = 0.001  # deeper dark pixels belong to a thick body
MIN_BODY_DEPTH_PX = 2.5  # same limit for small images (>= 5 px wide)
MAX_ISLAND_SHARE = 0.021  # side of the largest stroke, share of length
RING_PX = 2  # ring around a stroke that must be the top colour
MIN_RING_PIXELS = 4  # fewer ring pixels: no safe decision
MAX_BODIES = 1  # a hatching stroke touches one thick body at most
EIGHT = np.ones((3, 3), bool)  # 8-connectivity element


@dataclass(frozen=True)
class StrokeLimits:
    """Size limits of a stroke, in working pixels."""

    min_length: int  # shorter stubs stay dark
    max_length: int  # longer lines are contours
    max_thickness: float  # thicker spots (pupils) stay dark
    body_depth: float  # distance-map value of thick bodies

    @classmethod
    def for_length(cls, long_px: int) -> "StrokeLimits":
        """Limits that do not depend on the image resolution.

        Args:
            long_px: Long side of the motif in pixels.

        Returns:
            StrokeLimits.
        """
        return cls(
            max(3, round(settings.HATCH_MIN_LENGTH_SHARE * long_px)),
            max(8, round(settings.ENGRAVE_MAX_LENGTH_SHARE * long_px)),
            max(4.0, settings.ENGRAVE_MAX_THICKNESS_SHARE * long_px),
            max(MIN_BODY_DEPTH_PX, BODY_DEPTH_SHARE * long_px))


@dataclass(frozen=True, eq=False)
class StrokeMaps:
    """Full-size masks the stroke decision looks at."""

    dark: np.ndarray  # class that may be engraved
    top: np.ndarray  # top colour
    foreign: np.ndarray  # dark pixels that had another source colour


def window_of(stats_row: np.ndarray) -> tuple:
    """Padded bounding box slices of one connected part.

    Args:
        stats_row: cv2 statistics (x, y, width, height, area).

    Returns:
        (row slice, column slice).
    """
    x, y, width, height = (int(value) for value in stats_row[:4])  # box
    pad = RING_PX + 2  # room for the ring
    return (slice(max(y - pad, 0), y + height + pad),
            slice(max(x - pad, 0), x + width + pad))


def is_stroke(part: np.ndarray, maps: StrokeMaps, window: tuple,
              limits: StrokeLimits) -> bool:
    """Test the shape and surroundings of one dark part.

    Args:
        part: Bool crop of the part.
        maps: Full-size masks.
        window: Crop slices of the part.
        limits: Size limits.

    Returns:
        True for a short, thin stroke that lies in the top colour.
    """
    area = int(part.sum())  # a stroke is small: cheapest test first
    if area > 2 * limits.max_length * limits.max_thickness:
        return False
    near = ndi.binary_dilation(part, iterations=RING_PX)  # part + ring
    ring = near & ~part & ~maps.dark[window]  # non-dark neighbours
    if ring.sum() < MIN_RING_PIXELS:  # buried in dark
        return False
    if maps.top[window][ring].mean() < settings.ENGRAVE_GOLD_SHARE:
        return False  # borders another colour: part of another motif
    if maps.foreign[window][part].mean() > settings.ENGRAVE_FOREIGN_SHARE:
        return False  # tongues and gems keep their contrast
    if 2.0 * distance_inside(np.pad(part, 1)).max() >= limits.max_thickness:
        return False  # pupils stay dark
    length = int(skeletonize(part).sum())  # centre line pixels
    return limits.min_length <= length <= limits.max_length  # no contour


def island_strokes(maps: StrokeMaps, limits: StrokeLimits,
                   long_px: int) -> list:
    """Strokes that are dark islands inside the top colour.

    Args:
        maps: Full-size masks.
        limits: Size limits.
        long_px: Long side of the motif in pixels.

    Returns:
        List of (window, part mask).
    """
    count, parts, stats, _ = cv2.connectedComponentsWithStats(
        maps.dark.astype(np.uint8), connectivity=4)
    largest = (MAX_ISLAND_SHARE * long_px) ** 2  # never a stroke above
    found = []  # accepted strokes
    for index in np.flatnonzero(stats[1:, cv2.CC_STAT_AREA] <= largest) + 1:
        window = window_of(stats[index])  # crop around the island
        part = parts[window] == index  # this island only
        if is_stroke(part, maps, window, limits):
            found.append((window, part))  # enclosed fur stroke
    return found


def hanging_strokes(maps: StrokeMaps, limits: StrokeLimits) -> list:
    """Thin strokes that hang at one thick dark body (outline hatching).

    Args:
        maps: Full-size masks.
        limits: Size limits.

    Returns:
        List of (window, part mask).
    """
    depth = distance_inside(maps.dark)  # half width per pixel
    core = depth > limits.body_depth  # centres of thick parts
    if not core.any():  # no outline to hang on
        return []
    distance, nearest = ndi.distance_transform_edt(
        ~core, return_indices=True)  # nearest thick centre
    thick = maps.dark & (distance <= depth[nearest[0], nearest[1]] + 0.5)
    bodies, _ = ndi.label(thick, structure=EIGHT)  # separate outlines
    thin = maps.dark & ~thick  # candidate strokes
    count, parts, stats, _ = cv2.connectedComponentsWithStats(
        thin.astype(np.uint8), connectivity=8)
    found = []  # accepted strokes
    for index in range(1, count):  # 0 is the background
        window = window_of(stats[index])  # crop around the part
        part = parts[window] == index  # this part only
        near = ndi.binary_dilation(part, iterations=RING_PX)  # contact
        touched = np.count_nonzero(np.unique(bodies[window][near]))
        if touched <= MAX_BODIES and is_stroke(part, maps, window, limits):
            found.append((window, part))  # a bridge would be a contour
    return found


def find_strokes(maps: StrokeMaps, long_px: int) -> np.ndarray:
    """Mask of the dark strokes that become an engraving.

    Args:
        maps: Full-size masks.
        long_px: Long side of the motif in pixels.

    Returns:
        Bool mask; empty when the surface carries only a few strokes.
    """
    limits = StrokeLimits.for_length(long_px)  # resolution independent
    islands = island_strokes(maps, limits, long_px)  # enclosed ones
    hanging = hanging_strokes(maps, limits)  # attached to outlines
    strokes = np.zeros(maps.dark.shape, bool)  # result mask
    if len(islands) + len(hanging) < settings.ENGRAVE_MIN_STROKES:
        return strokes  # deliberate details are widened, not engraved
    for window, part in islands + hanging:
        strokes[window] |= part  # mark in the full map
    return strokes


def widen_strokes(strokes: np.ndarray, top: np.ndarray, min_px: float,
                  spur_px: int) -> np.ndarray:
    """Printable version of the strokes, restricted to the top colour.

    Args:
        strokes: Unwidened stroke mask.
        top: Top colour after widening the other features.
        min_px: Minimum groove width in pixels.
        spur_px: Stub limit.

    Returns:
        Bool mask of the engraved floor; neighbouring grooves closer
        than the minimum merge instead of leaving ridges between them.
    """
    if not strokes.any():  # nothing to engrave
        return strokes
    radius = painted_radius_px(min_px)  # disc of the groove
    centre = thin_centre_lines(strokes, min_px, spur_px)  # skeletons
    reach = strokes | centre  # the strokes themselves
    if centre.any():  # discs along the thin strokes
        reach |= distance_inside(~centre) <= radius
    engraved = reach & top  # engraving only replaces the top colour
    size = 2 * int(np.ceil(radius)) + 1  # odd kernel width
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    closed = cv2.morphologyEx(engraved.astype(np.uint8), cv2.MORPH_CLOSE, disc)
    return closed.astype(bool) & (engraved | top)
