"""Purge (flush) volumes of Bambu projects.

Usage: ``flush_matrix(colours, machine_settings)`` reproduces the values
Bambu Studio's export writes: measured volumes for colours close to a
Bambu PLA colour, otherwise the colour distance formula of
``FlushVolCalc.cpp``, plus the volume left in the nozzle. Checked
against the CLI export key by key in the slicer tests.
"""

from __future__ import annotations

import colorsys  # RGB to HSV
import math  # filament cross section
from functools import cache  # parse each table once

import numpy as np  # single precision as in the original
from skimage.color import deltaE_ciede2000, rgb2lab  # colour matching

from relief_anything.export.catalogue import RESOURCE_DIR

MAX_FLUSH_MM3 = 900  # upper limit of the slicer
MIN_FORMULA_MM3 = 60  # floor of the formula before the nozzle volume
MATCH_DELTA_E = 5.0  # a colour this close counts as the measured colour
DUAL_BLACK_FACTOR = 1.3  # dual nozzle printers purge more towards pure black
FILAMENT_AREA_MM2 = math.pi * 1.75**2 / 4  # 1.75 mm filament
# Dataset id of the printer preset -> table file, data includes nozzle volume.
DATASETS = {
    "0": ("flush_data_standard.txt", False),
    "1": ("flush_data_dual_standard.txt", True),
}


def _channels(colour: str) -> list[np.float32]:
    """RGB channels of "#RRGGBB" from 0 to 1.

    Args: colour hex string. Returns: three single precision values.
    """
    return [np.float32(int(colour[i : i + 2], 16)) / np.float32(255) for i in (1, 3, 5)]


def _luminance(channels: list[np.float32]) -> np.float32:
    """Perceived brightness. Args: channels RGB. Returns: 0 to 1."""
    red, green, blue = (float(value) for value in channels)
    return np.float32(red * 0.3 + green * 0.59 + blue * 0.11)


def _hue_distance(source: tuple, target: tuple) -> np.float32:
    """Distance of two colours in the hue-saturation-value cone.

    Args: source and target HSV triples. Returns: distance up to 1.2.
    """
    points = [
        (np.cos(np.radians(hue * 360)) * s * v, np.sin(np.radians(hue * 360)) * s * v)
        for hue, s, v in (source, target)
    ]
    distance = np.hypot(points[0][0] - points[1][0], points[0][1] - points[1][1])
    return np.float32(min(1.2, distance))


def formula_volume(source: str, target: str) -> int:
    """Purge volume estimated from the two colours alone.

    Args: source and target "#RRGGBB". Returns: mm3 without nozzle volume.
    """
    old, new = _channels(source), _channels(target)
    old_hsv = colorsys.rgb_to_hsv(*(float(value) for value in old))
    new_hsv = colorsys.rgb_to_hsv(*(float(value) for value in new))
    # Hue and saturation decide the first side of the triangle.
    hue_distance = _hue_distance(old_hsv, new_hsv)
    # Going brighter needs much more purging than going darker.
    old_light, new_light = _luminance(old), _luminance(new)
    if new_light >= old_light:
        light_part = (new_light - old_light) ** np.float32(0.7) * np.float32(560)
    else:
        light_part = (old_light - new_light) * np.float32(80)
        # Purging towards a dark colour hides most hue differences.
        value_mix = np.float32(0.67 * new_hsv[2] + 0.33 * old_hsv[2])
        hue_distance = min(value_mix, hue_distance)
    hue_part = np.float32(230) * hue_distance
    # Third side of a triangle with 120 degrees between both parts.
    cosine = np.float32(np.cos(np.radians(120)))
    squared = hue_part**2 + light_part**2 - 2 * hue_part * light_part * cosine
    return max(int(np.sqrt(squared)), MIN_FORMULA_MM3)


@cache
def _table(file_name: str) -> tuple[tuple[str, ...], np.ndarray, dict]:
    """Read a measured flush table.

    Args: file_name file in resources/bambu.
    Returns: colours, their Lab values, (source, target) -> mm3.
    """
    lines = (RESOURCE_DIR / "bambu" / file_name).read_text().splitlines()
    colours = tuple(lines[1].split())  # second line lists the measured colours
    pairs = {}
    for line in lines[3:]:
        if line.strip():
            # Direction matters: A to B differs from B to A.
            source, target, volume = line.split()
            pairs[source, target] = int(volume)
    return colours, _lab(colours), pairs


def _lab(colours: tuple[str, ...]) -> np.ndarray:
    """CIELAB values of hex colours. Args: colours. Returns: (N, 3)."""
    rgb = [[int(c[i : i + 2], 16) / 255 for i in (1, 3, 5)] for c in colours]
    return rgb2lab(np.array([rgb]))[0]


def _measured_colour(colour: str, colours: tuple, lab: np.ndarray) -> str | None:
    """The measured colour that stands for a filament colour.

    Args: colour filament hex; colours and lab of the table.
    Returns: table colour, or None when none is close enough.
    """
    distances = deltaE_ciede2000(np.broadcast_to(_lab((colour,))[0], lab.shape), lab)
    nearest = int(np.argmin(distances))
    return colours[nearest] if distances[nearest] < MATCH_DELTA_E else None


def nozzle_minimum(settings: dict) -> int:
    """Filament left in the nozzle that every change has to push out.

    Args: settings project settings of the printer.
    Returns: mm3; less when the filament is pulled back before cutting.
    """
    volume = float(settings["nozzle_volume"][0])
    # "2" = the printer can pull the filament back before cutting it.
    if settings["enable_long_retraction_when_cut"] != "2":
        return int(volume)
    switched_on = settings["filament_long_retractions_when_cut"][0]
    distance = settings["filament_retraction_distances_when_cut"][0]
    # "nil" means the filament preset keeps the printer's own value.
    if switched_on == "nil":
        switched_on = settings["long_retractions_when_cut"][0]
    if distance == "nil":
        distance = settings["retraction_distances_when_cut"][0]
    # The retracted piece stays solid and needs no purging.
    if switched_on == "1":
        volume -= FILAMENT_AREA_MM2 * float(distance)
    return int(volume)


def _pair_volume(
    source: str, target: str, measured: int | None, minimum: int, included: bool
) -> int:
    """Purge volume of one change between two different filaments.

    Args: source and target hex; measured table value or None; minimum left in
    the nozzle; included True when the table holds it. Returns: mm3, uncapped.
    """
    if measured is not None:  # dual nozzle tables contain the nozzle volume
        return measured + (0 if included else minimum)
    volume = formula_volume(source, target)
    if included and target.upper() == "#000000":
        # Observed in the CLI export of the H2D.
        volume = int(volume * DUAL_BLACK_FACTOR)
    return volume + minimum


def flush_matrix(colours: list[str], settings: dict) -> list[str]:
    """Flush volumes for every filament pair and nozzle.

    Args: colours one hex per filament; settings printer settings.
    Returns: flat row-major list of strings, one block per nozzle.
    """
    file_name, included = DATASETS[settings["nozzle_flush_dataset"][0]]
    table_colours, table_lab, pairs = _table(file_name)
    # Match every colour once, not once per pair.
    minimum = nozzle_minimum(settings)
    matches = [_measured_colour(c, table_colours, table_lab) for c in colours]
    block = []
    for row, source in enumerate(colours):
        for column, target in enumerate(colours):
            measured = pairs.get((matches[row], matches[column]))
            # A filament needs no purge after itself.
            volume = 0 if row == column else _pair_volume(
                source, target, measured, minimum, included)
            block.append(str(min(volume, MAX_FLUSH_MM3)))
    # Both nozzles of a dual nozzle printer get the same block.
    return block * len(settings["nozzle_diameter"])
