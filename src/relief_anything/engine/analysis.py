"""Suggest the palette: colours, height order and two-colour split.

Usage: ``analyze_image(path, options) -> Analysis``. Palette order is
the height order, the first colour is the base plate.
"""
import numpy as np  # colour statistics

from relief_anything.contracts import (
    MAX_COLOURS,
    MIN_COLOURS,
    Analysis,
    AnalyzeOptions,
    PaletteColour,
    ReliefError,
)
from relief_anything.engine import settings  # thresholds
from relief_anything.engine.colour import (
    format_hex,
    lab_to_rgb,
    lightness_of,
    nearest_centre,
    rgb_to_lab,
)
from relief_anything.engine.palette import ColourGroup, reduce_groups
from relief_anything.engine.photo import quantise_groups
from relief_anything.engine.study import Study, colour_groups, study_image

GROUND_DARK_L = 30.0  # outline colours are at least this dark
GROUND_SHARE = 0.05  # and cover at least this part of the motif
DARK_L = 50.0  # "dark" colours suit as ground
RELIEF_FRACTION = 0.55  # share of the lightness range for the relief side


def check_options(options: AnalyzeOptions) -> None:
    """Refuse impossible colour counts.

    Args:
        options: Analysis options.

    Returns:
        None; raises ReliefError.
    """
    count = options.max_colours  # 0 = automatic
    if count and not MIN_COLOURS <= count <= MAX_COLOURS:
        raise ReliefError("invalid_request", "max_colours out of range")


def suggested_groups(study: Study, max_colours: int) -> list:
    """Colour groups limited to the wanted number.

    Args:
        study: Image study.
        max_colours: Upper limit, 0 chooses automatically.

    Returns:
        ColourGroup list, largest area first.
    """
    if study.mode == "photo":  # photos are quantised
        return quantise_groups(study.lab, study.inside, max_colours)
    return reduce_groups(colour_groups(study), max_colours or MAX_COLOURS)


def base_addition(study: Study, motif: ColourGroup) -> ColourGroup:
    """Invent the ground colour for a motif of a single colour.

    Args:
        study: Image study.
        motif: The only colour of the motif.

    Returns:
        Removed border colour if it contrasts, else black or white.
    """
    if not study.background.removed:  # one colour covers everything
        raise ReliefError("single_colour", "image has only one colour")
    ground = study.background.colour_lab  # the colour that was removed
    if ground is None or np.linalg.norm(
            ground - motif.centre) < settings.ACCENT_DELTA_E:
        white = motif.centre[0] < 50  # contrast to the motif
        ground = np.array([100.0 if white else 0.0, 0.0, 0.0], np.float32)
    ground = np.asarray(ground, np.float32)  # own copy of the colour
    return ColourGroup(ground, ground[None], 0)


def base_index(study: Study, groups: list) -> int:
    """Choose the colour that suits as ground.

    Args:
        study: Image study.
        groups: Colours of the motif.

    Returns:
        Index of the base colour.
    """
    total = max(sum(group.count for group in groups), 1)  # motif pixels
    light = [float(group.centre[0]) for group in groups]  # Lab L
    outlines = [index for index, group in enumerate(groups)
                if light[index] < GROUND_DARK_L
                and group.count >= GROUND_SHARE * total]
    if outlines:  # black ground and outlines
        return min(outlines, key=lambda index: light[index])
    if not study.background.removed:  # the picture's own background
        return border_index(study, groups)
    dark = [index for index in range(len(groups)) if light[index] < DARK_L]
    candidates = dark or range(len(groups))  # largest dark one first
    return max(candidates, key=lambda index: groups[index].count)


def border_index(study: Study, groups: list) -> int:
    """Colour that fills most of the image border.

    Args:
        study: Image study.
        groups: Colours.

    Returns:
        Index into ``groups``.
    """
    lab = study.lab  # analysis image
    ring = np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])
    centres = np.array([group.centre for group in groups])
    owner, _ = nearest_centre(ring, centres)  # colour of each pixel
    return int(np.bincount(owner, minlength=len(groups)).argmax())


def shading_spread(study: Study, groups: list) -> list:
    """Lightness range inside every colour (metallic surfaces).

    Args:
        study: Image study.
        groups: Colours.

    Returns:
        One L range per group.
    """
    centres = np.concatenate([group.shades for group in groups])
    shade_owner = np.concatenate([
        np.full(len(group.shades), index)
        for index, group in enumerate(groups)])  # shade -> group
    owner, distance = nearest_centre(study.lab, centres)  # per pixel
    colour = shade_owner[owner]  # group of every pixel
    valid = study.inside & (distance < settings.SAME_COLOUR_DELTA_E)
    spreads = []  # result per group
    for index in range(len(groups)):  # percentiles ignore stray pixels
        values = study.lab[..., 0][valid & (colour == index)]
        spreads.append(float(np.subtract(*np.percentile(values, [95, 5])))
                       if len(values) else 0.0)
    return spreads


def height_order(study: Study, groups: list) -> list:
    """Order the colours from the base plate to the top.

    Args:
        study: Image study.
        groups: Colours of the motif.

    Returns:
        Indices into ``groups``, bottom first.
    """
    if study.mode == "photo":  # dark low, light high: a real relief
        return sorted(range(len(groups)),
                      key=lambda index: float(groups[index].centre[0]))
    base = base_index(study, groups)  # ground colour
    rest = sorted((index for index in range(len(groups)) if index != base),
                  key=lambda index: -groups[index].count)  # large low
    if not rest:  # single colour, handled by the caller
        return [base]
    spreads = shading_spread(study, groups)  # where texture would live
    shaded = max(rest, key=lambda index: spreads[index])
    if spreads[shaded] >= settings.TEXTURE_EVEN_L_RANGE * 2:
        rest.remove(shaded)  # only the top colour is textured
        rest.append(shaded)
    return [base] + rest


def two_colour_groups(colours: list) -> list:
    """Split the colours for the two-colour variant by lightness.

    Args:
        colours: RGB triples, base first.

    Returns:
        ``base`` or ``relief`` per colour.
    """
    light = [lightness_of(rgb) for rgb in colours]  # Lab L per colour
    offsets = [value - light[0] for value in light]  # against the base
    upwards = max(offsets) >= -min(offsets)  # side with more contrast
    signed = [value if upwards else -value for value in offsets]
    limit = RELIEF_FRACTION * max(signed)  # far enough from the base
    groups = ["relief" if value >= limit and value > 0 else "base"
              for value in signed]
    groups[0] = "base"  # the base plate is the base colour
    if len(colours) > 1 and "relief" not in groups:  # equal lightness
        groups[-1] = "relief"
    return groups


def default_filament(rgb: tuple) -> str:
    """Filament colour suggested for an image colour.

    Args:
        rgb: Measured colour.

    Returns:
        Hex code; near black and near white are made pure.
    """
    lab = rgb_to_lab(np.array(rgb, np.uint8).reshape(1, 3))[0]  # measured
    if lab[0] < 12:  # printers have real black
        return "#000000"
    if lab[0] > 91 and np.hypot(lab[1], lab[2]) < 9:  # and real white
        return "#FFFFFF"
    return format_hex(rgb)


def palette_entries(groups: list) -> tuple:
    """Turn ordered colour groups into palette colours.

    Args:
        groups: ColourGroups from base to top.

    Returns:
        Tuple of PaletteColour.
    """
    colours = [tuple(int(value) for value in rgb) for rgb in
               lab_to_rgb(np.array([group.centre for group in groups]))]
    total = max(sum(group.count for group in groups), 1)  # motif pixels
    split = two_colour_groups(colours)  # suggestion for "two"
    return tuple(
        PaletteColour(rgb, default_filament(rgb), group.count / total, side)
        for rgb, group, side in zip(colours, groups, split, strict=True))


def analysis_warnings(study: Study, base_added: bool,
                      background_mode: str) -> tuple:
    """Stable warning codes of an analysis.

    Args:
        study: Image study.
        base_added: True when the ground colour was invented.
        background_mode: Mode the user asked for.

    Returns:
        Tuple of codes.
    """
    found = []  # collected codes
    if study.effects_removed:  # the drawing looks different from the file
        found.append("effects_removed")
    long_side = max(study.size)  # source resolution
    if not study.vector and long_side < settings.LOW_RESOLUTION_PX:
        found.append("low_resolution")  # edges will be soft
    if background_mode != "keep" and not study.background.removed:
        found.append("background_not_removed")  # rectangle instead
    if base_added:  # single colour motif
        found.append("base_colour_added")
    return tuple(found)


def analyze_image(path, options: AnalyzeOptions) -> Analysis:
    """Suggest a palette for an upload.

    Args:
        path: PNG, JPEG, WebP or SVG file.
        options: Colour count, mode and background wishes.

    Returns:
        Analysis with the palette from base to top.
    """
    check_options(options)  # before any work
    study = study_image(path, options.mode, options.background)
    groups = suggested_groups(study, options.max_colours)  # motif colours
    base_added = len(groups) < MIN_COLOURS  # needs a ground colour
    if base_added:  # the ground goes below the motif colour
        groups = [base_addition(study, groups[0]), groups[0]]
    else:  # sort by suitability
        groups = [groups[index] for index in height_order(study, groups)]
    width, height = study.size  # oriented source size
    return Analysis(
        width_px=width, height_px=height, mode=study.mode,
        background_removed=study.background.removed,
        palette=palette_entries(groups),
        warnings=analysis_warnings(study, base_added, options.background))
