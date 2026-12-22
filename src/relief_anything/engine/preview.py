"""Prepare what all plates of a build share, and render the preview.

Usage: ``prepare_job(path, request, variant)`` then
``render_preview(path, request, variant) -> PNG bytes``.
"""
from dataclasses import dataclass  # job container

import cv2  # PNG encoding
import numpy as np  # images

from relief_anything.contracts import ReliefError, ReliefRequest
from relief_anything.engine import settings  # preview size
from relief_anything.engine.classify import Shades
from relief_anything.engine.colour import parse_hex, rgb_to_lab
from relief_anything.engine.levels import Scheme, check_request, colour_scheme
from relief_anything.engine.plate import PlateMaps, PlateTask, classify_plate

# the same image study as the analysis
from relief_anything.engine.study import Study, colour_groups, study_image

ENGRAVED_TINT = 0.8  # the recess looks darker in the preview
RIM_SHADE = 0.9  # the raised frame gets a faint edge in the preview


@dataclass(frozen=True, eq=False)
class Job:
    """Size independent input of one build."""

    study: Study  # image facts
    shades: Shades  # palette shades
    scheme: Scheme  # classes of the variant


def known_colours(palette: tuple) -> tuple:
    """Image colours of every entry, colours merged into it included.

    Args:
        palette: PaletteColour tuple from base to top.

    Returns:
        (Lab colours, palette index of every colour); the entries' own
        colours come first, in palette order.
    """
    colours = [colour.source_rgb for colour in palette]
    owners = list(range(len(palette)))  # every entry owns its colour
    for index, colour in enumerate(palette):  # then the merged ones
        colours.extend(colour.merged_rgbs)
        owners.extend([index] * len(colour.merged_rgbs))
    pixels = np.array(colours, np.uint8).reshape(-1, 1, 3)  # an image column
    return rgb_to_lab(pixels)[:, 0], np.array(owners)


def shade_table(study: Study, palette: tuple) -> Shades:
    """Assign every colour of the image to a palette entry.

    Args:
        study: Image study.
        palette: PaletteColour tuple from base to top.

    Returns:
        Shade table. Image colours that the user's palette does not
        contain go to the most similar entry, with all their shades.
    """
    known, known_owners = known_colours(palette)  # merged ones included
    mains = known[:len(palette)]  # the entries' own colours
    centres, owners = [known], [known_owners]  # certain from the start
    if study.mode != "photo":  # flat art: add metallic shades
        for group in colour_groups(study):  # same result as the analysis
            nearest = np.linalg.norm(known - group.centre, axis=1).argmin()
            centres.append(group.shades)  # all of them together
            owners.append(np.full(len(group.shades), known_owners[nearest]))
    return Shades(np.concatenate(centres).astype(np.float32),
                  np.concatenate(owners), mains)


def prepare_job(path, request: ReliefRequest, variant: str) -> Job:
    """Validate the request and study the image.

    Args:
        path: Upload location.
        request: Build request.
        variant: ``two``, ``swap`` or ``parts``.

    Returns:
        Job.
    """
    check_request(request, variant)  # cheap checks first
    study = study_image(path, request.mode, request.background)
    if len({colour.source_rgb for colour in request.palette}) < 2:
        raise ReliefError("single_colour", "palette has one image colour")
    return Job(study, shade_table(study, request.palette),
               colour_scheme(request.palette, variant))


def preview_colours(job: Job) -> np.ndarray:
    """Filament colour of every class.

    Args:
        job: Prepared job.

    Returns:
        Uint8 array (classes, 3) in RGB.
    """
    return np.array([parse_hex(code) for code in job.scheme.hexes], np.uint8)


def paint_preview(job: Job, maps: PlateMaps) -> np.ndarray:
    """Top view in filament colours.

    Args:
        job: Prepared job.
        maps: Plate maps at preview resolution.

    Returns:
        RGBA image, cropped to the plate, transparent outside.
    """
    image = preview_colours(job)[maps.classes].astype(np.float32)  # colours
    image[maps.engraved] *= ENGRAVED_TINT  # visible but same colour
    image[maps.rim] *= RIM_SHADE  # the frame is higher
    alpha = np.where(maps.outline, 255, 0).astype(np.uint8)  # outside
    rows = np.flatnonzero(maps.outline.any(axis=1))  # plate extent
    cols = np.flatnonzero(maps.outline.any(axis=0))
    rgba = np.dstack([image.astype(np.uint8), alpha])  # 4 channels
    return rgba[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]


def encode_png(rgba: np.ndarray) -> bytes:
    """Encode an RGBA image.

    Args:
        rgba: Image.

    Returns:
        PNG bytes, at most the preview size on the long side.
    """
    limit = settings.PREVIEW_MAX_PX  # long side limit
    scale = limit / max(rgba.shape[:2])  # only ever shrink
    if scale < 1:  # rounding added a pixel or two
        size = (max(1, int(rgba.shape[1] * scale)),
                max(1, int(rgba.shape[0] * scale)))
        rgba = cv2.resize(rgba, size, interpolation=cv2.INTER_AREA)
    ok, data = cv2.imencode(".png", cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA))
    if not ok:  # practically impossible
        raise ReliefError("internal_error", "preview encoding failed")
    return data.tobytes()


def render_preview(path, request: ReliefRequest, variant: str) -> bytes:
    """PNG of the top view of one variant, without any meshing.

    Args:
        path: Upload location.
        request: Build request.
        variant: ``two``, ``swap`` or ``parts``.

    Returns:
        PNG bytes, transparent outside the plate.
    """
    job = prepare_job(path, request, variant)  # validated
    maps = classify_plate(PlateTask(
        job.study, job.shades, request, job.scheme,
        request.long_sides_mm[0], max_px=settings.PREVIEW_MAX_PX))
    return encode_png(paint_preview(job, maps))
