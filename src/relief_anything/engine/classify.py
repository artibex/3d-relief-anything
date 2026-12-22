"""Assign every material pixel to a palette colour.

Usage: ``classify_pixels(lab, inside, shades)``. Certain pixels lie
close to a shade of a colour; the anti-aliasing fringe takes the class
of the nearest certain pixel, with the reference rules: a bright fringe
never turns black, a dark fringe never turns white.
"""
from dataclasses import dataclass  # shade table

import cv2  # blur, connected components
import numpy as np  # label maps
from scipy import ndimage as ndi  # nearest certain pixel

from relief_anything.engine import settings  # thresholds
from relief_anything.engine.colour import nearest_centre
from relief_anything.engine.raster import present_labels

UNKNOWN = 255  # label of pixels that are not yet classified
MERGE_ROUNDS = 3  # merged parts may create new small parts
NEUTRAL_WHITE_CHROMA = 12.0  # a "white" has hardly any colour


@dataclass(frozen=True, eq=False)
class Shades:
    """Which Lab colours belong to which palette colour."""

    centres: np.ndarray  # (K, 3) Lab of every known shade
    owners: np.ndarray  # (K,) palette index of every shade
    mains: np.ndarray  # (n, 3) Lab of the n palette colours

    @property
    def count(self) -> int:
        """Number of palette colours. Returns: int."""
        return len(self.mains)


def fill_nearest(labels: np.ndarray, targets: np.ndarray,
                 sources: np.ndarray) -> np.ndarray:
    """Give the target pixels the label of the nearest source pixel.

    Args:
        labels: Label map.
        targets: Pixels to fill.
        sources: Pixels that may be copied from.

    Returns:
        New label map; unchanged when there is no source at all.
    """
    if not targets.any() or not sources.any():  # nothing to do
        return labels
    indices = ndi.distance_transform_edt(
        ~sources, return_distances=False, return_indices=True)
    out = labels.copy()  # keep the caller's array
    out[targets] = labels[indices[0][targets], indices[1][targets]]
    return out


def resolve_fringe(certain: np.ndarray, lightness: np.ndarray,
                   inside: np.ndarray, shades: Shades) -> np.ndarray:
    """Classify the anti-aliasing fringe and odd colours.

    Args:
        certain: Label map with UNKNOWN holes.
        lightness: Lab L of the image.
        inside: Material mask.
        shades: Shade table.

    Returns:
        Label map without holes inside the motif.
    """
    black = shades.mains[:, 0] < settings.DARK_LIGHTNESS  # per colour
    white = ((shades.mains[:, 0] > settings.WHITE_LIGHTNESS)
             & (np.hypot(shades.mains[:, 1], shades.mains[:, 2])
                < NEUTRAL_WHITE_CHROMA))  # neutral and very light
    unknown = inside & (certain == UNKNOWN)  # still undecided
    bright = unknown & (lightness >= settings.FRINGE_BRIGHT_L)
    known = inside & (certain != UNKNOWN)  # pixels with a sure class
    out = certain  # filled in two steps
    for targets, barred in ((bright, black), (unknown & ~bright, white)):
        allowed = known & ~np.isin(certain, np.flatnonzero(barred))
        if not allowed.any():  # the rule would leave no source
            allowed = known
        filled = fill_nearest(certain, targets, allowed)
        out = np.where(targets, filled, out)  # merge both results
    return out.astype(np.uint8)


def classify_pixels(lab: np.ndarray, inside: np.ndarray,
                    shades: Shades) -> tuple:
    """Classify a flat image.

    Args:
        lab: Smoothed working image in Lab.
        inside: Material mask.
        shades: Shade table.

    Returns:
        (label map, certain map); outside pixels are class 0 in the
        first and UNKNOWN in the second.
    """
    nearest, distance = nearest_centre(lab, shades.centres)  # per pixel
    owner = shades.owners.astype(np.uint8)[nearest]  # palette class
    certain = np.where(inside & (distance < settings.CORE_DELTA_E),
                       owner, UNKNOWN).astype(np.uint8)  # sure pixels
    labels = resolve_fringe(certain, lab[..., 0], inside, shades)
    leftover = inside & (labels == UNKNOWN)  # no sure pixel anywhere
    labels = np.where(leftover, owner, labels)  # plain nearest colour
    return np.where(inside, labels, 0).astype(np.uint8), certain


def smooth_labels(labels: np.ndarray, sigma_px: float) -> np.ndarray:
    """Round off staircase borders of enlarged or noisy images.

    Args:
        labels: Label map.
        sigma_px: Blur radius of the class probabilities.

    Returns:
        New label map: the strongest blurred class wins.
    """
    best = np.zeros(labels.shape, np.float32)  # strongest so far
    out = labels.copy()  # default keeps the old class
    for value in present_labels(labels):  # one probability field each
        field = cv2.GaussianBlur((labels == value).astype(np.float32),
                                 (0, 0), sigma_px)
        wins = field > best  # ties keep the lower class
        best[wins] = field[wins]  # new strongest value
        out[wins] = value  # and its class
    return out


def small_parts(mask: np.ndarray, min_px: float) -> tuple:
    """Connected parts of a mask that are smaller than the limit.

    Args:
        mask: Bool mask.
        min_px: Smallest allowed area in pixels.

    Returns:
        (component map, component count, ids of the small parts).
    """
    count, parts, stats, _ = cv2.connectedComponentsWithStats(
        mask.astype(np.uint8), connectivity=4)
    small = np.flatnonzero(stats[1:, cv2.CC_STAT_AREA] < min_px) + 1
    return parts, count, small


def merge_small_components(labels: np.ndarray, min_px: float,
                           certain: np.ndarray | None = None) -> np.ndarray:
    """Relabel tiny parts to the class of their surroundings.

    Args:
        labels: Label map.
        min_px: Smallest part area in pixels.
        certain: Optional core map; parts with enough sure pixels of
            their own class (claws, gems, dots) are kept.

    Returns:
        Cleaned copy.
    """
    out = labels.copy()  # result map
    for _ in range(MERGE_ROUNDS):
        changed = False  # did this pass relabel anything?
        for value in present_labels(out):  # every class on its own
            parts, count, small = small_parts(out == value, min_px)
            if certain is not None and small.size:  # protect real parts
                hits = np.bincount(parts[certain == value], minlength=count)
                protect = max(min_px / 3, settings.PROTECT_CORE_PX)
                small = small[hits[small] < protect]
            if not small.size:  # class is clean
                continue
            mask = np.isin(parts, small)  # all tiny parts of this class
            out = fill_nearest(out, mask, ~mask & (out != value))
            changed = True  # another pass may be needed
        if not changed:  # converged
            break
    return out
