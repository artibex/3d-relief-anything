"""Which pixels are material: alpha channel or uniform border colour.

Usage: ``detect_background(rgb, alpha, mode)`` once, then
``foreground_mask(...)``. The mask is a plain bool array, so another
source (for example a segmentation model) can supply it instead.
"""
from dataclasses import dataclass  # detection result

import cv2  # connected components, median
import numpy as np  # masks
from scipy import ndimage as ndi  # nearest inside pixel

from relief_anything.engine import settings  # thresholds
from relief_anything.engine.colour import distances_to, rgb_to_lab

BORDER_WIDTH_SHARE = 0.008  # ring width relative to the short side


@dataclass(frozen=True)
class Background:
    """How the outside of the motif is recognised."""

    from_alpha: bool  # the alpha channel decides
    colour_lab: np.ndarray | None  # removed border colour, if any

    @property
    def removed(self) -> bool:
        """True if anything counts as outside. Returns: bool."""
        return self.from_alpha or self.colour_lab is not None


def has_transparency(alpha: np.ndarray) -> bool:
    """Check whether the alpha channel really cuts something out.

    Args:
        alpha: Uint8 alpha channel.

    Returns:
        True if a visible share of pixels is transparent.
    """
    share = float((alpha < settings.ALPHA_OPAQUE).mean())  # see-through
    return share >= settings.MIN_TRANSPARENT_SHARE


def border_colour(rgb: np.ndarray, share_needed: float) -> np.ndarray | None:
    """Find the colour that fills the image border.

    Args:
        rgb: Image (H, W, 3) uint8.
        share_needed: Part of the border that must have this colour.

    Returns:
        Lab colour, or None when the border is not uniform enough.
    """
    smooth = cv2.medianBlur(rgb, 3)  # ignore speckle noise
    width = max(2, round(min(rgb.shape[:2]) * BORDER_WIDTH_SHARE))
    ring = np.concatenate([  # the four sides of the frame
        smooth[:width].reshape(-1, 3), smooth[-width:].reshape(-1, 3),
        smooth[width:-width, :width].reshape(-1, 3),
        smooth[width:-width, -width:].reshape(-1, 3)])
    lab = rgb_to_lab(ring.reshape(-1, 1, 3))[:, 0]  # perceptual distances
    centre = np.median(lab, axis=0)  # robust first guess
    for _ in range(2):  # refine on the matching pixels
        near = distances_to(lab, centre[None])[:, 0]
        near = near < settings.BACKGROUND_DELTA_E  # same colour
        if not near.any():  # median of a two-colour border
            return None
        centre = lab[near].mean(axis=0)
    return centre if float(near.mean()) >= share_needed else None


def detect_background(rgb: np.ndarray, alpha: np.ndarray,
                      mode: str) -> Background:
    """Decide how the background is recognised.

    Args:
        rgb: Image (H, W, 3) uint8.
        alpha: Alpha channel.
        mode: ``auto``, ``keep`` or ``remove``.

    Returns:
        The detection result. Real transparency is always respected,
        because transparent pixels have no colour that could be kept.
    """
    if has_transparency(alpha):  # the author already cut it out
        return Background(True, None)
    if mode == "keep":  # the whole picture is material
        return Background(False, None)
    share = (settings.BORDER_SHARE_FORCED if mode == "remove"
             else settings.BORDER_SHARE_AUTO)  # stricter on its own
    return Background(False, border_colour(rgb, share))


def connected_to_border(candidates: np.ndarray) -> np.ndarray:
    """Keep only the candidate areas that touch the image border.

    Args:
        candidates: Bool mask of background coloured pixels.

    Returns:
        Bool mask; enclosed areas of the same colour are not part of it.
    """
    padded = np.pad(candidates, 1, constant_values=True)  # one outer ring
    _, labels = cv2.connectedComponents(
        padded.astype(np.uint8), connectivity=4)  # ring = one component
    return labels[1:-1, 1:-1] == labels[0, 0]


def foreground_mask(lab: np.ndarray, alpha: np.ndarray,
                    background: Background,
                    motif_colours: np.ndarray | None = None) -> np.ndarray:
    """Material pixels of the image.

    Args:
        lab: Image in Lab.
        alpha: Alpha channel.
        background: Result of ``detect_background``.
        motif_colours: Lab colours of the motif; with them the border
            of a removed colour lies halfway through the anti-aliasing.

    Returns:
        Bool mask.
    """
    if background.from_alpha:  # transparency is exact
        return alpha >= settings.ALPHA_OPAQUE
    if background.colour_lab is None:  # nothing removed
        return np.ones(alpha.shape, bool)
    distance = distances_to(lab, background.colour_lab[None])[..., 0]
    candidates = distance < settings.BACKGROUND_DELTA_E  # surely outside
    if motif_colours is not None and len(motif_colours):  # refine edges
        far = distances_to(motif_colours, background.colour_lab[None])[:, 0]
        others = motif_colours[far >= settings.BACKGROUND_DELTA_E]
        if len(others):  # closer to the background than to the motif
            nearest = distances_to(lab, others).min(axis=-1)
            candidates |= ((distance < nearest)
                           & (distance < settings.BACKGROUND_REACH_DELTA_E))
    return ~connected_to_border(candidates)


def fill_outside(rgb: np.ndarray, inside: np.ndarray) -> np.ndarray:
    """Give outside pixels the colour of the nearest material pixel.

    Args:
        rgb: Image (H, W, 3).
        inside: Material mask.

    Returns:
        Copy without foreign colours that later blurs could pull in.
    """
    if inside.all() or not inside.any():  # nothing to replace
        return rgb
    _, nearest = ndi.distance_transform_edt(~inside, return_indices=True)
    return rgb[nearest[0], nearest[1]]  # inside pixels map to themselves
