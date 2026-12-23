"""Colour schemes of the variants and the height plan on the layer grid.

Usage: ``colour_scheme(palette, variant)`` before classifying,
``height_plan(scheme, used, engraved, request)`` afterwards. Every top
surface lies at ``first_layer + n * layer``.
"""
import math  # whole layers
from dataclasses import dataclass  # plan containers

import numpy as np  # lookup tables

from relief_anything.contracts import (
    ColourChange,
    Filament,
    PaletteColour,
    ReliefError,
    ReliefRequest,
)
from relief_anything.engine import settings  # thicknesses
from relief_anything.engine.colour import format_hex, lightness_of, parse_hex

LAYER_EPSILON = 1e-6  # float slack when counting layers


@dataclass(frozen=True, eq=False)
class Scheme:
    """Which palette colours a variant prints, and with which filament."""

    class_of_colour: np.ndarray  # palette index -> class id
    hexes: tuple  # filament colour per class
    notes: tuple = ()  # stable warning codes


@dataclass(frozen=True, eq=False)
class HeightPlan:
    """Levels of one variant, shared by all of its plates."""

    filaments: tuple  # Filament objects in print order
    level_of_class: np.ndarray  # class id -> level
    filament_of_level: tuple  # filament index per level
    tops: tuple  # flat top height per level, ascending
    engraved_level: int | None  # recess inside the top colour
    colour_changes: tuple  # ColourChange per filament switch

    @property
    def top_level(self) -> int:
        """Index of the highest level. Returns: int."""
        return len(self.tops) - 1


def relief_members(palette: tuple) -> tuple:
    """Palette indices printed in the relief filament of "two".

    Args:
        palette: Palette from base to top.

    Returns:
        (indices, True when the choice had to be repaired).
    """
    chosen = [index for index, colour in enumerate(palette)
              if index and colour.two_colour_group == "relief"]
    if chosen:  # the normal case
        return chosen, False
    light = [lightness_of(parse_hex(c.filament_hex)) for c in palette]
    others = range(1, len(palette))  # never the base plate itself
    return [max(others, key=lambda i: abs(light[i] - light[0]))], True


def colour_scheme(palette: tuple, variant: str) -> Scheme:
    """Map the palette to the classes of one variant.

    Args:
        palette: PaletteColour tuple from base to top.
        variant: ``two``, ``swap`` or ``parts``.

    Returns:
        Scheme.
    """
    table = np.zeros(256, np.uint8)  # everything is base by default
    if variant != "two":  # one class per palette colour
        table[:len(palette)] = np.arange(len(palette))
        hexes = tuple(format_hex(parse_hex(c.filament_hex)) for c in palette)
        return Scheme(table, hexes)
    members, repaired = relief_members(palette)  # raised side
    table[members] = 1  # everything else stays in the base class
    hexes = (format_hex(parse_hex(palette[0].filament_hex)),
             format_hex(parse_hex(palette[max(members)].filament_hex)))
    notes = ("two_colour_relief_added",) if repaired else ()
    return Scheme(table, hexes, notes)


def band_layers(colour_hex: str, below_hex: str, layer_mm: float,
                relief_scale: float = 1.0) -> int:
    """Thickness of one colour band in layers.

    Args:
        colour_hex: Filament of the band.
        below_hex: Filament underneath.
        layer_mm: Layer height.
        relief_scale: Factor on the thickness, at least 1.

    Returns:
        Number of layers; light over dark needs more to stay opaque.
    """
    light = lightness_of(parse_hex(colour_hex))  # of the new band
    below = lightness_of(parse_hex(below_hex))  # of what shows through
    needs_cover = (light >= settings.LIGHT_LIGHTNESS
                   and light - below >= settings.LIGHT_CONTRAST_L)
    thickness = (settings.LIGHT_BAND_MM if needs_cover
                 else settings.COLOUR_BAND_MM)
    return math.ceil(thickness * relief_scale / layer_mm - LAYER_EPSILON)


def height_on_grid(layers: int, first_layer_mm: float,
                   layer_mm: float) -> float:
    """Height after the first layer plus a number of layers.

    Args:
        layers: Layers above the first one.
        first_layer_mm: First layer height.
        layer_mm: Height of all other layers.

    Returns:
        Height in mm.
    """
    return round(first_layer_mm + layers * layer_mm, 6)


def level_bands(scheme: Scheme, used: tuple, engraved: bool,
                request: ReliefRequest, layer_mm: float) -> list:
    """List the levels as (class or None, layer count, filament).

    Args:
        scheme: Colour scheme.
        used: Present class ids, ascending, starting with 0.
        engraved: True when a recess level is needed.
        request: Build request.
        layer_mm: Layer height.

    Returns:
        List of tuples from bottom to top.
    """
    base = max(1, round((request.base_mm - request.first_layer_mm)
                        / layer_mm))  # base plate on the grid
    bands = [(0, base, 0)]  # the first filament is the base
    for number in range(1, len(used)):  # every further colour
        here, below = scheme.hexes[used[number]], scheme.hexes[used[number - 1]]
        layers = band_layers(here, below, layer_mm, request.relief_scale)
        bands.append((used[number], layers, number))
    if engraved:  # floor of the recess, then the flat top (never scaled)
        top_class, layers, filament = bands.pop()
        depth = max(1, round(settings.ENGRAVE_DEPTH_MM / layer_mm))
        bands.append((None, layers, filament))  # engraved floor
        bands.append((top_class, depth, filament))  # flat surface
    return bands


def height_plan(scheme: Scheme, used: tuple, engraved: bool,
                request: ReliefRequest, layer_mm: float) -> HeightPlan:
    """Heights, filaments and colour changes of one variant.

    Args:
        scheme: Colour scheme.
        used: Class ids that occur, ascending, starting with 0.
        engraved: True when any plate has engraved strokes.
        request: Build request.
        layer_mm: Layer height of this variant.

    Returns:
        HeightPlan.
    """
    if len(used) < 2:  # a flat slab is no relief
        raise ReliefError("single_colour", "only the base colour is left")
    level_of_class = np.zeros(256, np.uint8)  # unused stay at the base
    tops, filament_of_level, engraved_level = [], [], None
    total = 0  # layers above the first one
    for level, (class_id, layers, filament) in enumerate(
            level_bands(scheme, used, engraved, request, layer_mm)):
        total += layers  # bands stack on each other
        tops.append(height_on_grid(total, request.first_layer_mm, layer_mm))
        filament_of_level.append(filament)  # printed colour of the band
        if class_id is None:  # the recess belongs to the top colour
            engraved_level = level
        else:  # pixels of this class end here
            level_of_class[class_id] = level
    filaments = tuple(
        Filament(f"Colour {number + 1}", scheme.hexes[class_id])
        for number, class_id in enumerate(used))
    changes = tuple(  # first layer of every new colour
        ColourChange(round(tops[level - 1] + layer_mm, 6),
                     filament_of_level[level])
        for level in range(1, len(tops))
        if filament_of_level[level] != filament_of_level[level - 1])
    return HeightPlan(filaments, level_of_class, tuple(filament_of_level),
                      tuple(tops), engraved_level, changes)


def check_palette(palette: tuple) -> None:
    """Refuse palettes that cannot be printed.

    Args:
        palette: PaletteColour tuple.

    Returns:
        None; raises ReliefError.
    """
    if not 2 <= len(palette) <= 8:  # two to two four-slot units
        raise ReliefError("invalid_request", "palette needs 2 to 8 colours")
    for colour in palette:  # every entry must be a colour
        if not isinstance(colour, PaletteColour):
            raise ReliefError("invalid_request", "palette entry")
        parse_hex(colour.filament_hex)  # raises for bad hex codes
        channels = colour.source_rgb  # image colour
        if len(channels) != 3 or not all(0 <= v <= 255 for v in channels):
            raise ReliefError("invalid_request", "bad source colour")


def check_request(request: ReliefRequest, variant: str) -> None:
    """Validate the numbers of a request before any work.

    Args:
        request: Build request.
        variant: Wanted variant.

    Returns:
        None; raises ReliefError.
    """
    check_palette(request.palette)  # colours first
    limits = (  # value, lowest, highest, name
        (request.margin_mm, 0.0, 60.0, "margin_mm"),
        (request.frame_mm, 0.0, 30.0, "frame_mm"),
        (request.base_mm, settings.MIN_BASE_MM, settings.MAX_BASE_MM,
         "base_mm"),
        (request.min_feature_mm, 0.1, 5.0, "min_feature_mm"),
        (request.first_layer_mm, 0.05, 0.6, "first_layer_mm"),
        (request.layer_mm, 0.04, 0.6, "layer_mm"),
        (request.parts_layer_mm, 0.04, 0.6, "parts_layer_mm"),
        (request.relief_scale, settings.MIN_RELIEF_SCALE,
         settings.MAX_RELIEF_SCALE, "relief_scale"),
        (request.texture_mm, 0.0, settings.MAX_TEXTURE_MM, "texture_mm"),
        *((side, settings.MIN_LONG_SIDE_MM, settings.MAX_LONG_SIDE_MM,
           "long_sides_mm") for side in request.long_sides_mm))
    for value, low, high, name in limits:  # NaN fails as well
        if not low <= value <= high:
            raise ReliefError("invalid_request", f"{name} out of range")
    if variant not in ("two", "swap", "parts"):  # closed set
        raise ReliefError("invalid_request", "unknown variant")
    if not request.long_sides_mm or len(request.long_sides_mm) > 6:
        raise ReliefError("invalid_request", "one to six sizes")
    if request.outline not in ("motif", "rectangle", "rounded", "circle"):
        # the web form offers exactly these shapes
        raise ReliefError("invalid_request", "unknown outline")
