"""Turn one print size into class, outline and texture maps.

Usage: ``classify_plate(task) -> PlateMaps``. This is the whole 2D
stage: classification, thin features, engraving and outline. The
preview stops here; the build continues with the geometry.
"""
from dataclasses import dataclass  # task and result containers

import cv2  # erosion for the shading measure
import numpy as np  # label maps

from relief_anything.contracts import ReliefError, ReliefRequest
from relief_anything.engine import settings  # limits
from relief_anything.engine.classify import (
    UNKNOWN,
    Shades,
    classify_pixels,
    fill_nearest,
    merge_small_components,
    smooth_labels,
)
from relief_anything.engine.colour import nearest_centre
from relief_anything.engine.engrave import (
    StrokeMaps,
    find_strokes,
    widen_strokes,
)
from relief_anything.engine.highlights import absorb_highlights

# levels and glints of the variant
from relief_anything.engine.levels import Scheme
from relief_anything.engine.outline import (
    build_outline,
    drop_specks,
    motif_bounds,
)
from relief_anything.engine.parallel import limit_threads
from relief_anything.engine.study import Study

# thin lines and the scaled image
from relief_anything.engine.widen import widen_mask, widen_thin_features
from relief_anything.engine.working import Working, working_image

PHOTO_SMOOTHING_PX = 2.0  # rounds the noisy borders of photo areas
SMOOTHING_PER_FACTOR = 0.45  # border blur per source pixel enlargement


@dataclass(frozen=True, eq=False)
class PlateTask:
    """Everything needed to classify one size; picklable."""

    study: Study  # image facts
    shades: Shades  # palette shades
    request: ReliefRequest  # user choices
    scheme: Scheme  # classes of the variant
    long_side_mm: float  # size of this plate
    max_px: int = 0  # preview limit, 0 = print resolution
    workers: int = 1  # cores for this plate


@dataclass(frozen=True, eq=False)
class PlateMaps:
    """2D description of one plate."""

    long_side_mm: float  # requested size
    px_mm: float  # exact pixel pitch
    classes: np.ndarray  # class per pixel, 0 = base
    outline: np.ndarray  # material of the plate
    rim: np.ndarray  # raised frame
    engraved: np.ndarray  # recess inside the top colour
    textured: np.ndarray  # pixels whose shading shapes the surface
    lightness: np.ndarray  # Lab L of the image
    warnings: tuple  # stable codes


def source_labels(work: Working, task: PlateTask) -> tuple:
    """Palette index of every motif pixel.

    Args:
        work: Working image.
        task: Plate task.

    Returns:
        (palette index map, certain map).
    """
    photo = task.study.mode == "photo"  # photos have no anti-aliasing
    if photo:  # plain nearest colour
        owner, _ = nearest_centre(work.lab, task.shades.mains)
        labels = np.where(work.inside, owner, 0).astype(np.uint8)
        certain = np.where(work.inside, labels, UNKNOWN).astype(np.uint8)
    else:  # reference rules for flat art
        labels, certain = classify_pixels(work.lab, work.inside, task.shades)
    sigma = PHOTO_SMOOTHING_PX if photo else 0.0  # staircase removal
    if work.factor > settings.UPSCALE_SMOOTHING_FROM:  # enlarged image
        sigma = max(sigma, SMOOTHING_PER_FACTOR * work.factor)
    if sigma:  # round off the borders
        labels = smooth_labels(labels, sigma)
    return labels, certain


def feature_widths(task: PlateTask, classes: tuple, px_mm: float) -> dict:
    """Minimum line width of every class in pixels.

    Args:
        task: Plate task.
        classes: Class ids.
        px_mm: Pixel pitch.

    Returns:
        Class id to width.
    """
    narrow = task.request.min_feature_mm  # nozzle limit of the user
    if task.study.mode == "photo":  # photos need calmer shapes
        narrow = max(narrow, settings.PHOTO_MIN_FEATURE_MM)
    light = np.array([colour_l for colour_l in class_lightness(task)])
    widths = {}  # result
    for value in classes:  # raised light lines need more width
        raised = value > 0 and light[value] >= settings.LIGHT_LIGHTNESS
        dark_base = light[value] - light[0] >= settings.LIGHT_CONTRAST_L
        width = (max(narrow, settings.LIGHT_MIN_FEATURE_MM)
                 if raised and dark_base else narrow)
        widths[value] = width / px_mm  # in pixels
    return widths


def class_lightness(task: PlateTask) -> list:
    """Lab lightness of the image colour behind every class.

    Args:
        task: Plate task.

    Returns:
        One L per class id.
    """
    table = task.scheme.class_of_colour[:task.shades.count]  # per colour
    light = []  # one entry per class
    for value in range(int(table.max()) + 1):  # classes are contiguous
        members = np.flatnonzero(table == value)  # palette colours
        member = members[-1] if value else members[0]  # visible one
        light.append(float(task.shades.mains[member, 0]))
    return light


def is_shaded(lightness: np.ndarray, area: np.ndarray) -> bool:
    """Tell a metallic or modelled surface from a flat design area.

    Args:
        lightness: Lab L of the image.
        area: Pixels of the colour.

    Returns:
        True if the lightness varies clearly away from the edges.
    """
    inner = cv2.erode(area.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    values = lightness[inner]  # without anti-aliasing
    if len(values) < settings.MIN_PATCH_PX:  # too small to judge
        return False
    low, high = np.percentile(values, [5, 95])  # ignore stray pixels
    return float(high - low) >= settings.TEXTURE_EVEN_L_RANGE


def engraving_strokes(task: PlateTask, work: Working, classes: np.ndarray,
                      source: np.ndarray, top_colour: int) -> np.ndarray:
    """Fine dark strokes of a shaded, light top colour.

    Args:
        task: Plate task.
        work: Working image.
        classes: Unwidened class map.
        source: Palette index map.
        top_colour: Palette index of the top colour.

    Returns:
        Bool mask, empty when the rule does not apply.
    """
    none = np.zeros(classes.shape, bool)  # default: nothing to engrave
    present = np.unique(classes[work.inside])  # classes of the motif
    light = class_lightness(task)  # per class
    top = int(present.max())  # highest class
    dark = int(min(present, key=lambda value: light[value]))  # ink colour
    if light[top] - light[dark] < settings.ENGRAVE_CONTRAST_L:
        return none  # nothing that would read as black spots
    top_source = (source == top_colour) & work.inside  # the metal
    if not is_shaded(work.lab[..., 0], top_source):
        return none  # flat artwork: thin lines are drawing
    dark_colour = int(np.flatnonzero(
        task.scheme.class_of_colour[:task.shades.count] == dark)[
            np.argmin(task.shades.mains[np.flatnonzero(
                task.scheme.class_of_colour[:task.shades.count] == dark), 0])])
    maps = StrokeMaps(
        dark=(classes == dark) & work.inside, top=classes == top,
        foreign=(classes == dark) & (source != dark_colour))
    x0, y0, x1, y1 = motif_bounds(work.inside)  # size independent limits
    return find_strokes(maps, max(x1 - x0, y1 - y0))


def without_glints(task: PlateTask, work: Working, classes: np.ndarray,
                   source: np.ndarray) -> np.ndarray:
    """Give the glints of metallic surfaces back to the metal.

    Args:
        task: Plate task.
        work: Working image.
        classes: Class map.
        source: Palette index map.

    Returns:
        Class map.
    """
    if task.study.mode == "photo":  # photos keep their highlights
        return classes
    table = task.scheme.class_of_colour[:task.shades.count]  # variant
    colours, shaded = [], []  # per class
    for value in range(int(table.max()) + 1):
        members = np.flatnonzero(table == value)  # palette colours
        member = int(members[-1] if value else members[0])  # visible one
        colours.append(task.shades.mains[member])
        if is_shaded(work.lab[..., 0], (source == member) & work.inside):
            shaded.append(value)  # metallic or modelled surface
    return absorb_highlights(classes, colours, shaded, work.px_mm,
                             int(work.inside.sum()))


def widened_classes(task: PlateTask, work: Working, motif: np.ndarray,
                    source: np.ndarray, certain: np.ndarray) -> tuple:
    """Clean and widen the classes of the motif.

    Args:
        task: Plate task.
        work: Working image.
        motif: Motif mask after widening its silhouette.
        source: Palette index map.
        certain: Certain palette pixels.

    Returns:
        (class map, engraved mask, palette index of the top colour).
    """
    source = fill_nearest(source, motif & ~work.inside, work.inside)
    table = task.scheme.class_of_colour  # variant mapping
    classes = np.where(motif, table[source], 0).astype(np.uint8)
    known = np.where(certain == UNKNOWN, UNKNOWN, table[certain])
    area = (settings.PHOTO_MIN_AREA_MM2 if task.study.mode == "photo"
            else settings.MIN_AREA_MM2)  # speck limit
    min_px = area / work.px_mm ** 2  # in pixels
    classes = merge_small_components(classes, min_px, known)
    classes = without_glints(task, work, classes, source)  # gold shine
    top = int(classes[motif].max())  # highest class that exists
    members = np.flatnonzero(table[:task.shades.count] == top)
    top_colour = int(members.max())  # the visible colour of that class
    strokes = engraving_strokes(task, work, classes, source, top_colour)
    classes[strokes] = top  # never widen them to dark spots
    spur = int(settings.SPUR_LENGTH_MM / work.px_mm)  # stub limit
    widths = feature_widths(task, range(int(classes.max()) + 1), work.px_mm)
    classes = widen_thin_features(classes, widths, spur, task.workers)
    classes = merge_small_components(classes, min_px, known)
    engraved = widen_strokes(
        strokes, classes == top,
        task.request.min_feature_mm / work.px_mm, spur)
    # everything later steps need from the classes
    return classes, engraved, top_colour


def classify_plate(task: PlateTask) -> PlateMaps:
    """Run the 2D stage for one size.

    Args:
        task: Plate task.

    Returns:
        PlateMaps.
    """
    limit_threads(task.workers)  # no oversubscription
    request = task.request  # user choices
    work = working_image(task.study, task.shades, request,
                         task.long_side_mm, task.max_px)
    source, certain = source_labels(work, task)  # palette indices
    spur = int(settings.SPUR_LENGTH_MM / work.px_mm)  # stub limit
    motif = widen_mask(work.inside, request.min_feature_mm / work.px_mm, spur)
    motif = drop_specks(motif, settings.MIN_ISLAND_MM2 / work.px_mm ** 2)
    classes, engraved, top_colour = widened_classes(
        task, work, motif, source, certain)
    plate = build_outline(
        motif, request.outline, max(request.margin_mm, 0.0) / work.px_mm,
        request.frame_mm / work.px_mm, work.px_mm)
    classes[~motif] = 0  # margin and bridges are base plate
    classes[~plate.mask] = 0  # nothing outside
    top = int(classes.max())  # highest class on the plate
    if top == 0:  # everything melted into the base colour
        raise ReliefError("single_colour", "only the base colour is left")
    classes[plate.rim] = top  # the frame has the top colour
    engraved &= motif & plate.mask & ~plate.rim & (classes == top)
    textured = ((source == top_colour) & work.inside & (classes == top)
                & ~plate.rim & ~engraved)  # only real top colour pixels
    x0, y0, x1, y1 = motif_bounds(plate.mask)  # exact final size
    px_mm = task.long_side_mm / max(x1 - x0, y1 - y0)
    return PlateMaps(
        task.long_side_mm, px_mm, classes, plate.mask, plate.rim, engraved,
        textured, work.lab[..., 0].astype(np.float32),
        plate_warnings(task, work, plate.bridged))


def plate_warnings(task: PlateTask, work: Working, bridged: bool) -> tuple:
    """Stable warning codes of one plate.

    Args:
        task: Plate task.
        work: Working image.
        bridged: True when parts were connected.

    Returns:
        Tuple of codes.
    """
    found = []  # collected codes
    if task.study.effects_removed:  # the plate shows the drawing without them
        found.append("effects_removed")
    coarse = work.source_pitch_mm > settings.LOW_RESOLUTION_PITCH_MM
    if coarse and not task.study.vector:  # same answer at any resolution
        found.append("low_resolution")  # soft edges at this size
    background = task.study.background  # what was recognised
    if task.request.background != "keep" and not background.removed:
        found.append("background_not_removed")  # rectangular motif
    if bridged:  # separate parts were joined
        found.append("parts_bridged")
    return tuple(found)
