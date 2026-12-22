"""Find the flat colours of an image in Lab, without any AI.

Usage: ``find_colour_groups(lab, inside) -> list[ColourGroup]``. A
group is one printable colour; it keeps every shade that belongs to it
(metallic highlights, gradient steps) so classification can use them.
Everything here is deterministic.
"""
from dataclasses import dataclass  # group container

import cv2  # connected components, morphology
import numpy as np  # histogram maths

from relief_anything.engine import settings  # thresholds
from relief_anything.engine.colour import distances_to, nearest_centre
from relief_anything.engine.shading import merge_shades  # gradients


@dataclass(frozen=True, eq=False)
class ColourGroup:
    """One colour of the image with all its shades."""

    centre: np.ndarray  # Lab of the most frequent shade
    shades: np.ndarray  # (K, 3) Lab colours that belong to it
    count: int  # pixels covered by all shades


def flat_pixels(lab: np.ndarray, inside: np.ndarray) -> np.ndarray:
    """Pixels whose neighbourhood has (almost) the same colour.

    Args:
        lab: Image in Lab.
        inside: Material mask.

    Returns:
        Bool mask without edges and anti-aliasing fringes.
    """
    flat = inside.copy()  # start with all material pixels
    limit = settings.FLAT_GRADIENT_DELTA_E ** 2  # squared, no root needed
    step_down = ((lab[1:] - lab[:-1]) ** 2).sum(axis=2) < limit
    step_right = ((lab[:, 1:] - lab[:, :-1]) ** 2).sum(axis=2) < limit
    flat[1:] &= step_down  # equal to the upper neighbour
    flat[:-1] &= step_down  # equal to the lower neighbour
    flat[:, 1:] &= step_right  # equal to the left neighbour
    flat[:, :-1] &= step_right  # equal to the right neighbour
    return flat


def histogram_colours(pixels: np.ndarray) -> list:
    """Cluster colours by their histogram peaks (leader clustering).

    Args:
        pixels: Array (N, 3) of Lab colours.

    Returns:
        List of (centre, count), most frequent first.
    """
    if len(pixels) == 0:  # no flat pixel in the whole image
        return []
    bins = np.floor(pixels / settings.HISTOGRAM_STEP).astype(np.int64) + 64
    keys = (bins[:, 0] << 16) | (bins[:, 1] << 8) | bins[:, 2]  # one int
    _, inverse, counts = np.unique(keys, return_inverse=True,
                                   return_counts=True)
    means = np.stack([np.bincount(inverse, pixels[:, axis]) / counts
                      for axis in range(3)], axis=1)  # colour per bin
    order = np.argsort(-counts, kind="stable")  # densest peak first
    centres: list = []  # accepted peaks
    for index in order:  # later bins join an earlier peak or open one
        if centres and np.linalg.norm(
                np.array(centres) - means[index],
                axis=1).min() < settings.SAME_COLOUR_DELTA_E:
            continue
        centres.append(means[index])
    return refine_centres(means, counts, np.array(centres, np.float32))


def refine_centres(means: np.ndarray, counts: np.ndarray,
                   centres: np.ndarray) -> list:
    """Recompute every peak as the mean of the bins closest to it.

    Args:
        means: Bin colours (B, 3).
        counts: Pixels per bin.
        centres: Peak colours (K, 3).

    Returns:
        List of (centre, count), most frequent first.
    """
    owner, distance = nearest_centre(means.astype(np.float32), centres)
    found = []  # refined clusters
    for number in range(len(centres)):  # each peak with its bins
        close = (owner == number) & (distance < settings.SAME_COLOUR_DELTA_E)
        if not close.any():  # everything moved elsewhere
            continue
        weight = counts[close]  # pixels behind every bin
        mean = (means[close] * weight[:, None]).sum(axis=0) / weight.sum()
        total = int(counts[owner == number].sum())  # including outliers
        found.append((mean.astype(np.float32), total))
    return sorted(found, key=lambda entry: -entry[1])


def blends_of(lab: np.ndarray, centres: np.ndarray) -> np.ndarray:
    """Mark colours that are a mix of two known colours.

    Args:
        lab: Array (N, 3) of colours.
        centres: Known colours (K, 3).

    Returns:
        Bool array (N,): close to the line between two centres.
    """
    mixed = np.zeros(len(lab), bool)  # result
    for first in range(len(centres)):  # every pair once
        for second in range(first + 1, len(centres)):
            axis = centres[second] - centres[first]  # mixing direction
            span = float(axis @ axis)  # squared length
            if span < 1e-6:  # identical colours
                continue
            part = np.clip((lab - centres[first]) @ axis / span, 0.0, 1.0)
            rest = lab - centres[first] - part[:, None] * axis  # off the line
            mixed |= np.linalg.norm(rest, axis=1) < settings.BLEND_DELTA_E
    return mixed


def thin_colours(lab: np.ndarray, inside: np.ndarray,
                 flat_found: list, outer: np.ndarray) -> list:
    """Colours that exist only as thin lines without flat pixels.

    Args:
        lab: Image in Lab.
        inside: Material mask.
        flat_found: (centre, count) list of the flat colours.
        outer: (M, 3) removed background colour, may be empty.

    Returns:
        Extended list including distinct colours of thin features.
    """
    pixels = lab[inside]  # material only
    if flat_found:  # skip what the flat colours already explain
        centres = np.array([centre for centre, _ in flat_found], np.float32)
        _, distance = nearest_centre(pixels, centres)
        pixels = pixels[distance > settings.ACCENT_DELTA_E]
        anchors = np.concatenate([centres, outer])  # mixing partners
        pixels = pixels[~blends_of(pixels, anchors)]  # fringes stay out
    return flat_found + histogram_colours(pixels)


def patch_size(member: np.ndarray, eroded: bool) -> int:
    """Largest connected area of a colour.

    Args:
        member: Bool mask of one colour.
        eroded: Remove one pixel of border first (fringes vanish).

    Returns:
        Pixel count of the biggest part.
    """
    image = member.astype(np.uint8)  # cv2 input
    if eroded:  # a 1-2 px fringe does not survive this
        image = cv2.erode(image, np.ones((3, 3), np.uint8))
    count, _, stats, _ = cv2.connectedComponentsWithStats(image, connectivity=8)
    return int(stats[1:, cv2.CC_STAT_AREA].max()) if count > 1 else 0


def keep_colour(index: int, centres: np.ndarray, shares: np.ndarray,
                member: np.ndarray, flat: np.ndarray,
                outer: np.ndarray) -> bool:
    """Decide whether one candidate is a real colour of the image.

    Args:
        index: Candidate, ordered by share (largest first).
        centres: All candidate colours.
        shares: Area share of every candidate.
        member: Pixels close to this candidate.
        flat: Pixels inside flat areas.
        outer: (M, 3) removed background colour, may be empty.

    Returns:
        False for noise and anti-aliasing fringes.
    """
    if shares[index] < settings.MIN_COLOUR_SHARE:  # a few stray pixels
        return False
    if shares[index] >= settings.ACCENT_SHARE:  # large enough by itself
        return True
    bigger = centres[:index][shares[:index] >= settings.ACCENT_SHARE]
    if not len(bigger):  # nothing to compare with
        return patch_size(member, False) >= settings.MIN_PATCH_PX
    nearest = np.linalg.norm(bigger - centres[index], axis=1).min()
    if nearest < settings.ACCENT_DELTA_E:  # a variation, not an accent
        return False
    anchors = np.concatenate([bigger, outer])  # mixing partners
    if blends_of(centres[index][None], anchors)[0]:  # maybe a fringe
        member = member & flat  # a real colour has a flat surface
    return patch_size(member, False) >= settings.MIN_PATCH_PX


def real_colours(lab: np.ndarray, inside: np.ndarray, candidates: list,
                 flat: np.ndarray, outer: np.ndarray) -> np.ndarray:
    """Drop noise and fringe colours from the candidate list.

    Args:
        lab: Image in Lab.
        inside: Material mask.
        candidates: (centre, count) list.
        flat: Pixels inside flat areas.
        outer: (M, 3) removed background colour, may be empty.

    Returns:
        Colours (K, 3), largest area first; never empty.
    """
    centres = np.array([centre for centre, _ in candidates], np.float32)
    owner, distance = nearest_centre(lab, centres)  # who is closest
    close = inside & (distance < settings.SAME_COLOUR_DELTA_E)
    shares = np.bincount(owner[close], minlength=len(centres)) / max(
        int(close.sum()), 1)  # area share of every candidate
    order = np.argsort(-shares, kind="stable")  # biggest first
    centres, shares = centres[order], shares[order]
    owner, _ = nearest_centre(lab, centres)  # indices in the new order
    kept = [index for index in range(len(centres))
            if keep_colour(index, centres, shares,
                           close & (owner == index), flat, outer)]
    return centres[kept or [0]]


def find_colour_groups(lab: np.ndarray, inside: np.ndarray,
                       ground: np.ndarray | None = None) -> list:
    """Find all printable colours of an image.

    Args:
        lab: Image in Lab, already denoised.
        inside: Material mask.
        ground: Removed background colour, it explains edge fringes.

    Returns:
        ColourGroup list, largest area first.
    """
    outer = np.empty((0, 3), np.float32) if ground is None \
        else np.asarray(ground, np.float32)[None]  # extra mixing partner
    flat = flat_pixels(lab, inside)  # sure colour samples
    candidates = thin_colours(lab, inside, histogram_colours(lab[flat]),
                              outer)
    if not candidates:  # only unexplainable pixels: use everything
        candidates = histogram_colours(lab[inside])
    centres = real_colours(lab, inside, candidates, flat, outer)
    owner, _ = nearest_centre(lab, centres)  # every pixel gets one
    owner = np.where(inside, owner.astype(np.int16), -1)  # outside = -1
    counts = np.bincount(owner[inside], minlength=len(centres))
    flat_counts = np.bincount(owner[flat], minlength=len(centres))
    share = flat_counts / np.maximum(counts, 1)  # flat part per colour
    groups = [build_group(members, centres, counts, outer)
              for members in merge_shades(lab, owner, centres, share)]
    return sorted(groups, key=lambda group: -group.count)


def build_group(members: list, centres: np.ndarray, counts: np.ndarray,
                outer: np.ndarray) -> ColourGroup:
    """Make one group and drop edge mixtures from its shades.

    Args:
        members: Colour indices, main colour first.
        centres: Colour table.
        counts: Pixels per colour.
        outer: (M, 3) removed background colour, may be empty.

    Returns:
        ColourGroup; shades that are a mix with a foreign colour would
        claim the anti-aliasing fringe of that border and are left out.
    """
    others = [index for index in range(len(centres)) if index not in members]
    anchors = np.concatenate([centres[others], outer])  # foreign colours
    main = centres[members[0]]  # visible colour of the group
    shades = [main]  # always a shade of itself
    for member in members[1:]:  # test the shade against every foreigner
        pairs = [np.stack([main, anchor]) for anchor in anchors]
        if not any(blends_of(centres[member][None], pair)[0]
                   for pair in pairs):
            shades.append(centres[member])
    return ColourGroup(main, np.array(shades), int(counts[members].sum()))


def reduce_groups(groups: list, limit: int) -> list:
    """Merge the most similar colours until at most ``limit`` remain.

    Args:
        groups: ColourGroup list.
        limit: Largest number of colours.

    Returns:
        New list, largest area first.
    """
    groups = list(groups)  # keep the caller's list
    total = max(sum(group.count for group in groups), 1)  # for shares
    while len(groups) > limit:  # one merge per round
        centres = np.array([group.centre for group in groups])
        distance = distances_to(centres, centres)  # all pairs
        share = np.array([group.count for group in groups]) / total
        weight = np.minimum(share[:, None], share[None, :]) ** 0.25
        cost = distance * weight  # small and similar colours go first
        np.fill_diagonal(cost, np.inf)  # never with itself
        first, second = sorted(divmod(int(cost.argmin()), len(groups)))
        groups[first] = join_groups(groups[first], groups[second])
        del groups[second]  # absorbed
    return sorted(groups, key=lambda group: -group.count)


def join_groups(first: ColourGroup, second: ColourGroup) -> ColourGroup:
    """Combine two colours; the larger one gives the visible colour.

    Args:
        first: One group.
        second: Other group.

    Returns:
        Group with the shades of both.
    """
    major = first if first.count >= second.count else second  # dominant
    return ColourGroup(major.centre,
                       np.concatenate([first.shades, second.shades]),
                       first.count + second.count)
