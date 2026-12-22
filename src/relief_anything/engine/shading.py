"""Merge the shades of one colour (metallic surfaces, soft gradients).

Usage: ``merge_shades(lab, owner, centres, flat_share)``. Two touching
colours of the same hue are shades of each other when pixels lead
smoothly from one to the other, or when one never forms a flat area.
Flat two-tone artwork keeps both colours: its border is a sharp edge.
"""
import numpy as np  # border statistics

from relief_anything.engine import settings  # thresholds

NEUTRAL_MAX_L_SPAN = 35.0  # greys further apart stay two colours
CHROMA_MAX_HUE_SPAN = 45.0  # widest hue fan of one merged colour
HIGHLIGHT_LIGHTNESS = 80.0  # very light, faintly tinted highlights
SHADE_ONLY_MAX_L_SPAN = 55.0  # a shadow can be this much darker
SHADE_ONLY_FLAT_SHARE = 0.2  # fewer flat pixels: never an own surface
CONTINUUM_SHARE = 0.2  # smooth in-between pixels that prove a gradient
CONTINUUM_DELTA_E = 12.0  # in-between pixels lie this close to the line
MIN_BORDER_STEPS = 20  # shorter common borders prove nothing
MIN_BORDER_SHARE = 0.03  # of the smaller colour's whole border
SAMPLE_STRIDE = 3  # every third smooth pixel is enough evidence


def hue_of(centre: np.ndarray) -> float | None:
    """Hue angle of a Lab colour.

    Args:
        centre: Lab colour.

    Returns:
        Degrees, or None for colours too grey to have a hue.
    """
    if np.hypot(centre[1], centre[2]) < settings.NEUTRAL_CHROMA:
        return None
    return float(np.degrees(np.arctan2(centre[2], centre[1])))


def hue_turn(first: float, second: float) -> float:
    """Shortest angle between two hues.

    Args:
        first: Degrees.
        second: Degrees.

    Returns:
        0 to 180 degrees.
    """
    return abs((first - second + 180.0) % 360.0 - 180.0)


def compatible(first: np.ndarray, second: np.ndarray,
               first_shade_only: bool, second_shade_only: bool) -> bool:
    """Check whether two colours can be shades of one material.

    Args:
        first: Lab colour.
        second: Lab colour.
        first_shade_only: The first one never forms a flat surface.
        second_shade_only: Same for the second one.

    Returns:
        True for the same hue, close greys, or a highlight.
    """
    hue_one, hue_two = hue_of(first), hue_of(second)  # None = grey
    span = abs(float(first[0] - second[0]))  # lightness distance
    if hue_one is None and hue_two is None:  # two greys
        return span <= NEUTRAL_MAX_L_SPAN
    if hue_one is None or hue_two is None:  # grey next to a colour
        grey, faint = ((first, first_shade_only) if hue_one is None
                       else (second, second_shade_only))  # white field?
        return (faint and float(grey[0]) >= HIGHLIGHT_LIGHTNESS
                and span <= NEUTRAL_MAX_L_SPAN)
    return hue_turn(hue_one, hue_two) <= settings.SHADING_HUE_DEGREES


def soft_pixels(lab: np.ndarray) -> np.ndarray:
    """Pixels without a sharp edge next to them.

    Args:
        lab: Image in Lab.

    Returns:
        Bool mask.
    """
    soft = np.ones(lab.shape[:2], bool)  # until a sharp step is found
    limit = settings.SHADING_STEP_DELTA_E ** 2  # squared distance
    down = ((lab[1:] - lab[:-1]) ** 2).sum(axis=2) < limit
    right = ((lab[:, 1:] - lab[:, :-1]) ** 2).sum(axis=2) < limit
    soft[1:] &= down  # smooth towards the upper neighbour
    soft[:-1] &= down  # and the lower one
    soft[:, 1:] &= right  # towards the left
    soft[:, :-1] &= right  # and the right
    return soft


def border_statistics(lab: np.ndarray, owner: np.ndarray,
                      count: int) -> tuple:
    """Count smooth and all pixel steps between every two colours.

    Args:
        lab: Image in Lab.
        owner: Colour index per pixel, -1 outside.
        count: Number of colours.

    Returns:
        (soft, total) matrices (count, count).
    """
    soft = np.zeros(count * count, np.int64)  # smooth steps per pair
    total = np.zeros(count * count, np.int64)  # all steps per pair
    for axis in (0, 1):  # vertical, then horizontal neighbours
        here = [slice(None)] * 2  # first pixel of a step
        there = [slice(None)] * 2  # second pixel of a step
        here[axis], there[axis] = slice(None, -1), slice(1, None)
        one, two = owner[tuple(here)], owner[tuple(there)]
        edge = (one != two) & (one >= 0) & (two >= 0)  # inside the motif
        keys = one[edge].astype(np.int64) * count + two[edge]  # pair id
        difference = lab[tuple(here)][edge] - lab[tuple(there)][edge]
        smooth = (np.linalg.norm(difference, axis=1)
                  < settings.SHADING_STEP_DELTA_E)  # no real edge
        total += np.bincount(keys, minlength=count * count)
        soft += np.bincount(keys[smooth], minlength=count * count)
    soft, total = soft.reshape(count, count), total.reshape(count, count)
    return soft + soft.T, total + total.T


def continuum(samples: np.ndarray, first: np.ndarray,
              second: np.ndarray) -> int:
    """Count smooth pixels halfway between two colours.

    Args:
        samples: Lab colours of pixels without sharp edges.
        first: Lab colour.
        second: Lab colour.

    Returns:
        Number of pixels in the middle of the connecting line.
    """
    axis = second - first  # direction from one shade to the other
    span = float(axis @ axis)  # squared length
    if span < 1e-6:  # identical colours
        return 0
    position = (samples - first) @ axis / span  # 0 at first, 1 at second
    middle = samples[(position > 0.3) & (position < 0.7)]  # in between
    part = ((middle - first) @ axis / span)[:, None] * axis  # projection
    off_line = np.linalg.norm(middle - first - part, axis=1)  # deviation
    return int((off_line < CONTINUUM_DELTA_E).sum())


class ShadeGraph:
    """Decides which touching colours are shades of one surface."""

    def __init__(self, lab: np.ndarray, owner: np.ndarray,
                 centres: np.ndarray, flat_share: np.ndarray) -> None:
        """Collect the evidence once.

        Args:
            lab: Image in Lab.
            owner: Colour index per pixel, -1 outside.
            centres: Colours (K, 3).
            flat_share: Share of flat pixels per colour.

        Returns:
            None.
        """
        self.centres = centres  # candidate colours
        self.shade_only = flat_share < SHADE_ONLY_FLAT_SHARE  # per colour
        self.counts = np.bincount(owner[owner >= 0], minlength=len(centres))
        self.soft, self.total = border_statistics(lab, owner, len(centres))
        smooth = lab[(owner >= 0) & soft_pixels(lab)]  # no sharp edges
        self.samples = smooth[::SAMPLE_STRIDE]  # regular subsample

    def touching(self, first: int, second: int) -> bool:
        """True if two colours have a real common border.

        Args:
            first: Colour index.
            second: Colour index.

        Returns:
            bool.
        """
        smaller = min(self.total[first].sum(), self.total[second].sum())
        needed = max(MIN_BORDER_STEPS, MIN_BORDER_SHARE * smaller)
        return bool(self.total[first, second] >= needed)

    def strength(self, first: int, second: int) -> float:
        """Evidence that two colours are one shaded surface.

        Args:
            first: Colour index.
            second: Colour index.

        Returns:
            0 for no evidence, larger values are merged first.
        """
        one, two = self.centres[first], self.centres[second]
        faint = bool(self.shade_only[first]), bool(self.shade_only[second])
        if not compatible(one, two, *faint) or not self.touching(
                first, second):
            # incompatible colours never merge
            return 0.0
        soft = self.soft[first, second] / self.total[first, second]
        if soft >= settings.SHADING_SOFT_SHARE:  # the border is a ramp
            return 1.0 + float(soft)
        smaller = max(int(min(self.counts[first], self.counts[second])), 1)
        between = (SAMPLE_STRIDE * continuum(self.samples, one, two)
                   / smaller)  # scaled back to all pixels
        if between >= CONTINUUM_SHARE:  # many pixels lead across
            return 1.0 + min(between, 1.0)
        span = abs(float(one[0] - two[0]))  # lightness distance
        shadow = any(faint) and span <= SHADE_ONLY_MAX_L_SPAN
        return 0.5 if shadow else 0.0


def fits_group(members: list, centres: np.ndarray) -> bool:
    """Check that a chain of small steps did not cross hues or greys.

    Args:
        members: Member indices of the joined group.
        centres: Colour table.

    Returns:
        False when the group spans too much.
    """
    colours = centres[members]  # the joined fan
    hues = [hue for hue in map(hue_of, colours) if hue is not None]
    if not hues:  # pure grey group
        return float(np.ptp(colours[:, 0])) <= NEUTRAL_MAX_L_SPAN
    turns = [hue_turn(one, two) for one in hues for two in hues]
    return max(turns) <= CHROMA_MAX_HUE_SPAN


def merge_shades(lab: np.ndarray, owner: np.ndarray, centres: np.ndarray,
                 flat_share: np.ndarray) -> list:
    """Group the colours that are shades of each other.

    Args:
        lab: Image in Lab.
        owner: Colour index per pixel, -1 outside.
        centres: Colours (K, 3).
        flat_share: Share of flat pixels per colour.

    Returns:
        List of member index lists, main colour first.
    """
    graph = ShadeGraph(lab, owner, centres, flat_share)  # evidence
    pairs = [(graph.strength(first, second), first, second)
             for first in range(len(centres))
             for second in range(first + 1, len(centres))]
    group_of = {index: [index] for index in range(len(centres))}  # start
    for strength, first, second in sorted(pairs, key=lambda pair: -pair[0]):
        one, two = group_of[first], group_of[second]
        if strength <= 0 or one is two or not fits_group(one + two, centres):
            continue  # no evidence or the group would drift too far
        one.extend(two)  # join the member lists
        for member in two:  # all members point to the joined list
            group_of[member] = one
    unique = {id(group): group for group in group_of.values()}  # once each
    # the main colour is the biggest member that forms flat areas
    return [sorted(group, key=lambda index: (graph.shade_only[index],
                                             -graph.counts[index]))
            for group in unique.values()]
