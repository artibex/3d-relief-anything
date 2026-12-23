"""Turn a raw mask into a clean cut-out: stray pieces away, no colour fringe.

Usage: ``mask = drop_stray_parts(mask)``, then ``colours = clean_colours(rgb, mask)``.
The colour estimate is the blur fusion of BiRefNet's ``refine_foreground``
(Photoroom fast-foreground-estimation), written here with OpenCV only.
"""
from __future__ import annotations

import cv2  # components and box blurs
import numpy as np  # arrays
from scipy import ndimage as ndi  # nearest pixel further inside

from relief_anything.engine.background import fill_outside  # nearest subject colour
from relief_anything.engine.settings import ALPHA_OPAQUE  # what counts as material

# Pieces below this share of the largest piece are dropped. Measured on 10 photos:
# specks reach at most 1.4 %, further real objects start at 12 %.
MIN_PART_SHARE = 0.02
MATERIAL = ALPHA_OPAQUE / 255.0  # the engine cuts the mask at this value
EDGE_REACH_PX = 5  # soft border around a dropped piece that goes with it
# Window sizes of the two passes of the official refinement.
COARSE_BLUR_PX = 90
FINE_BLUR_PX = 6
TINY = 1e-5  # avoids a division by zero
# The mask edge is uncertain by about one network pixel: this much of the rim
# takes its colour from further inside (long side / divisor, at least the minimum).
RIM_DIVISOR = 700
MIN_RIM_PX = 2


def drop_stray_parts(mask: np.ndarray) -> np.ndarray:
    """Remove separate pieces that are tiny beside the largest one.

    They would only be joined to the subject by visible bridges in the print.

    Args:
        mask: Float32 (H, W) 0..1.

    Returns:
        The mask with those pieces set to 0.
    """
    material = (mask >= MATERIAL).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(material, connectivity=8)
    if count <= 2:  # nothing or one piece; label 0 is the outside
        return mask
    areas = stats[1:, cv2.CC_STAT_AREA]
    stray = np.flatnonzero(areas < MIN_PART_SHARE * areas.max()) + 1
    if not stray.size:
        # The common case: nothing is far smaller than the main piece.
        return mask
    dropped = np.isin(labels, stray)
    reach = np.ones((2 * EDGE_REACH_PX + 1,) * 2, np.uint8)
    # The soft border goes too, but never a pixel of a kept piece.
    border = cv2.dilate(dropped.astype(np.uint8), reach).astype(bool)
    kept = material.astype(bool) & ~dropped
    return np.where(border & ~kept, 0.0, mask).astype(np.float32)


def _fuse(
    image: np.ndarray,
    front: np.ndarray,
    back: np.ndarray,
    alpha: np.ndarray,
    window: int,
) -> tuple[np.ndarray, np.ndarray]:
    """One blur fusion pass of the foreground estimate.

    Args:
        image: Photo (H, W, 3) float32 0..1.
        front: Current foreground estimate.
        back: Current background estimate.
        alpha: Mask (H, W, 1) float32 0..1.
        window: Edge length of the box blur.

    Returns:
        (new foreground, blurred background).
    """
    box = (window, window)
    blurred_alpha = cv2.blur(alpha, box)[:, :, None]
    near_front = cv2.blur(front * alpha, box) / (blurred_alpha + TINY)
    # Local mean of the colours that the mask calls background.
    near_back = cv2.blur(back * (1 - alpha), box) / ((1 - blurred_alpha) + TINY)
    # What the pixel adds beyond the local mix belongs to the foreground.
    detail = image - alpha * near_front - (1 - alpha) * near_back
    return np.clip(near_front + alpha * detail, 0.0, 1.0), near_back


def repaint_rim(colours: np.ndarray, material: np.ndarray) -> np.ndarray:
    """Give the outermost pixels of the subject the colour just inside of them.

    A mask that is a little too wide keeps a line of background; the estimate
    cannot see that in opaque pixels. The line is far thinner than a printed one.

    Args:
        colours: Image (H, W, 3) uint8.
        material: Bool mask of the subject.

    Returns:
        Copy with the rim repainted; thin parts without an inside keep theirs.
    """
    rim = max(MIN_RIM_PX, round(max(material.shape) / RIM_DIVISOR))
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rim + 1,) * 2)
    core = cv2.erode(material.astype(np.uint8), disc).astype(bool)
    # A subject thinner than the rim has no inside to copy from.
    if not core.any():
        return colours
    distance, nearest = ndi.distance_transform_edt(~core, return_indices=True)
    # Spokes and whiskers lie far from any core and stay as they are.
    repaint = material & ~core & (distance <= 2 * rim)
    painted = colours.copy()
    painted[repaint] = colours[nearest[0][repaint], nearest[1][repaint]]
    return painted


def clean_colours(rgb: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Remove the background colour that shines through at the edge.

    Outside pixels get the nearest subject colour, so that later scaling in the
    engine cannot pull the old background back in.

    Args:
        rgb: Photo (H, W, 3) uint8.
        mask: Float32 (H, W) 0..1.

    Returns:
        Colours (H, W, 3) uint8.
    """
    image = rgb.astype(np.float32) / 255.0
    alpha = mask[:, :, None].astype(np.float32)
    front, back = _fuse(image, image, image, alpha, COARSE_BLUR_PX)
    # A small window afterwards restores the detail near the edge.
    front, _ = _fuse(image, front, back, alpha, FINE_BLUR_PX)
    colours = np.rint(front * 255.0).astype(np.uint8)
    material = mask >= MATERIAL
    # Rim first, so the outside is filled with the repainted colours.
    return fill_outside(repaint_rim(colours, material), material)
