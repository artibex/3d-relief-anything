"""Photo handling: detect photos, smooth them, quantise their colours.

Usage: ``detect_mode(lab, inside)``, ``smooth_image(rgb, mode)`` and
``quantise_groups(lab, inside, max_colours)``. No randomness.
"""
import cv2  # edge preserving filters
import numpy as np  # clustering maths

from relief_anything.engine import settings  # thresholds
from relief_anything.engine.colour import nearest_centre
from relief_anything.engine.palette import ColourGroup

UNIFORM_DELTA_E = 1.0  # smaller steps: the same colour
SOFT_DELTA_E = 8.0  # steps below this are gentle changes
SHARP_DELTA_E = 15.0  # steps above this are edges of a drawing
SAMPLE_LIMIT = 60_000  # pixels used to fit the photo colours
KMEANS_ROUNDS = 25  # fixed number of refinement rounds
GOOD_ERROR_DELTA_E = 9.0  # mean distance that needs no further colour
AUTO_MAX_PHOTO_COLOURS = 6  # beyond this the print gets busy


def largest_steps(lab: np.ndarray) -> np.ndarray:
    """Largest colour step from every pixel to its four neighbours.

    Args:
        lab: Image in Lab.

    Returns:
        Float32 array of Lab distances.
    """
    steps = np.zeros(lab.shape[:2], np.float32)  # result
    down = np.linalg.norm(lab[1:] - lab[:-1], axis=2)  # vertical steps
    right = np.linalg.norm(lab[:, 1:] - lab[:, :-1], axis=2)  # horizontal
    steps[1:] = down  # each step counts for both of its pixels
    steps[:-1] = np.maximum(steps[:-1], down)
    steps[:, 1:] = np.maximum(steps[:, 1:], right)
    steps[:, :-1] = np.maximum(steps[:, :-1], right)
    return steps


def detect_mode(lab: np.ndarray, inside: np.ndarray) -> str:
    """Decide between flat art and photo by measurement.

    Flat art consists of uniform areas with sharp edges; in a photo the
    colour changes a little almost everywhere and sharp edges are rare.

    Args:
        lab: Image in Lab, denoised.
        inside: Material mask.

    Returns:
        ``photo`` or ``flat``.
    """
    steps = largest_steps(lab)[inside]  # material only
    if not len(steps):  # empty images are handled elsewhere
        return "flat"
    uniform = float((steps < UNIFORM_DELTA_E).mean())  # flat areas
    soft = float(((steps >= UNIFORM_DELTA_E)
                  & (steps < SOFT_DELTA_E)).sum())  # gentle changes
    sharp = float((steps > SHARP_DELTA_E).sum())  # real edges
    gentle = soft / max(soft + sharp, 1.0)  # share of the changes
    photographic = (gentle > settings.PHOTO_SOFT_SHARE
                    and uniform < settings.PHOTO_UNIFORM_SHARE)
    return "photo" if photographic else "flat"


def smooth_image(rgb: np.ndarray, mode: str) -> np.ndarray:
    """Remove noise while edges and thin lines survive.

    Args:
        rgb: Image (H, W, 3) uint8.
        mode: ``flat``, ``photo`` or ``auto`` (treated as flat).

    Returns:
        Filtered copy.
    """
    if mode != "photo":  # mild: only JPEG noise goes away
        return cv2.bilateralFilter(rgb, 5, 24.0, 2.0)
    calm = cv2.medianBlur(rgb, 5)  # grain and speckles
    for _ in range(3):  # repeated small steps flatten textures
        calm = cv2.bilateralFilter(calm, 7, 40.0, 5.0)
    return calm


def initial_centres(sample: np.ndarray, count: int) -> np.ndarray:
    """Spread starting colours: farthest point from the chosen ones.

    Args:
        sample: Lab pixels (N, 3).
        count: Number of colours.

    Returns:
        Colours (count, 3).
    """
    mean = sample.mean(axis=0)  # start next to the average colour
    centres = [sample[np.argmin(((sample - mean) ** 2).sum(axis=1))]]
    distance = ((sample - centres[0]) ** 2).sum(axis=1)  # to nearest
    while len(centres) < count:  # one colour per round
        weights = distance.copy()  # far colours are wanted
        weights[weights > np.quantile(weights, 0.995)] = 0  # no outliers
        centres.append(sample[int(weights.argmax())])
        distance = np.minimum(distance,
                              ((sample - centres[-1]) ** 2).sum(axis=1))
    return np.array(centres, np.float32)


def k_means(sample: np.ndarray, count: int) -> tuple:
    """Deterministic Lloyd iteration.

    Args:
        sample: Lab pixels (N, 3).
        count: Number of colours.

    Returns:
        (centres, mean distance of the sample).
    """
    centres = initial_centres(sample, count)  # no random seeds
    for _ in range(KMEANS_ROUNDS):
        owner, _ = nearest_centre(sample, centres)  # assignment step
        for number in range(count):  # update step
            members = sample[owner == number]
            if len(members):  # an empty colour keeps its place
                centres[number] = members.mean(axis=0)
    _, distance = nearest_centre(sample, centres)  # final error
    return centres, float(distance.mean())


def quantise_groups(lab: np.ndarray, inside: np.ndarray,
                    max_colours: int) -> list:
    """Reduce a photo to a few colours.

    Args:
        lab: Smoothed image in Lab.
        inside: Material mask.
        max_colours: Upper limit, 0 chooses by the remaining error.

    Returns:
        ColourGroup list, largest area first.
    """
    pixels = lab[inside]  # material only
    stride = max(1, len(pixels) // SAMPLE_LIMIT)  # regular subsample
    sample = pixels[::stride]
    distinct = len(np.unique(np.round(sample / 2.0), axis=0))  # variety
    limit = min(max_colours or AUTO_MAX_PHOTO_COLOURS, distinct)
    for count in range(min(2, limit), limit + 1):  # smallest good k
        centres, error = k_means(sample, count)
        if not max_colours and error <= GOOD_ERROR_DELTA_E:
            break
    owner, _ = nearest_centre(pixels, centres)  # real area shares
    counts = np.bincount(owner, minlength=len(centres))
    order = [index for index in np.argsort(-counts, kind="stable")
             if counts[index]]  # colours that really occur
    return [ColourGroup(centres[index], centres[index][None],
                        int(counts[index])) for index in order]
