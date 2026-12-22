"""Small white specks on a shaded gold surface are its highlights.

Usage: ``absorb_highlights(...)`` after classification. Metallic artwork
paints glints in cream or white; printed as white dots they look like
dirt, so they stay part of the metal (reference rule).
"""
import numpy as np  # masks
from scipy import ndimage as ndi  # ring around a speck

from relief_anything.engine import settings  # sizes
from relief_anything.engine.classify import small_parts

NEUTRAL_CHROMA_LIMIT = 12.0  # a glint has almost no colour
GOLD_HUES = (55.0, 105.0)  # Lab hue angles of brass, bronze and gold
GOLD_MIN_CHROMA = 20.0  # greyer surfaces are not metallic yellow
GOLD_LIGHTNESS = (35.0, 90.0)  # range of a gold tone


def is_white(colour: np.ndarray) -> bool:
    """True for a neutral, very light Lab colour.

    Args:
        colour: Lab colour.

    Returns:
        bool.
    """
    return bool(colour[0] > settings.WHITE_LIGHTNESS
                and np.hypot(colour[1], colour[2]) < NEUTRAL_CHROMA_LIMIT)


def is_gold(colour: np.ndarray) -> bool:
    """True for a brass, bronze or gold like Lab colour.

    Args:
        colour: Lab colour.

    Returns:
        bool.
    """
    hue = float(np.degrees(np.arctan2(colour[2], colour[1])))  # angle
    low, high = GOLD_LIGHTNESS  # neither shadow nor cream
    return (GOLD_HUES[0] <= hue <= GOLD_HUES[1]
            and float(np.hypot(colour[1], colour[2])) >= GOLD_MIN_CHROMA
            and low <= float(colour[0]) <= high)


def speck_ids(labels: np.ndarray, white: int, gold: np.ndarray,
              px_mm: float, max_px: float) -> np.ndarray:
    """White parts that are glints inside the gold surface.

    Args:
        labels: Class map.
        white: White class id.
        gold: Bool mask of the gold class.
        px_mm: Pixel pitch.
        max_px: Largest glint in pixels.

    Returns:
        Bool mask of the pixels to repaint.
    """
    ring_px = max(2, round(settings.HIGHLIGHT_RING_MM / px_mm))
    parts, _, small = small_parts(labels == white, max_px)  # candidates
    found = np.zeros(labels.shape, bool)  # result
    windows = ndi.find_objects(parts)  # bounding box of every part
    for index in small.tolist():
        window = tuple(slice(max(s.start - ring_px, 0), s.stop + ring_px)
                       for s in windows[index - 1])  # part and ring
        part = parts[window] == index  # this speck only
        ring = ndi.binary_dilation(part, iterations=ring_px) & ~part
        share = gold[window][ring].mean() if ring.any() else 0.0
        if share >= settings.HIGHLIGHT_GOLD_SHARE:  # surrounded by gold
            found[window] |= part
    return found


def absorb_highlights(classes: np.ndarray, class_colours: list,
                      shaded: list, px_mm: float,
                      motif_px: int) -> np.ndarray:
    """Repaint glints with the gold class around them.

    Args:
        classes: Class map.
        class_colours: Lab colour per class id.
        shaded: Class ids whose surface is shaded (metallic).
        px_mm: Pixel pitch.
        motif_px: Area of the motif, so the limit fits every print size.

    Returns:
        New class map (the old one if nothing applies).
    """
    golds = [value for value in shaded if is_gold(class_colours[value])]
    whites = [value for value, colour in enumerate(class_colours)
              if is_white(colour)]  # candidates for glints
    max_px = settings.HIGHLIGHT_MAX_SHARE * motif_px  # speck limit
    out = classes  # copied only when something changes
    for gold in golds:  # usually exactly one
        for white in whites:
            glints = speck_ids(out, white, out == gold, px_mm, max_px)
            if glints.any():  # keep the caller's array intact
                out = np.where(glints, gold, out).astype(np.uint8)
    return out
