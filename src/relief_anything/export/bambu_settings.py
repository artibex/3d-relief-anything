"""Fill a Bambu project template for one variant.

Usage: ``project_settings(template_key, choice)`` returns the complete
content of ``Metadata/project_settings.config`` without any slicer.
"""

from __future__ import annotations

import json  # template files
from dataclasses import dataclass  # the choices of one build
from functools import cache  # read each template once

from relief_anything.export.catalogue import RESOURCE_DIR
from relief_anything.export.flush import flush_matrix

BED_TYPE = "Textured PEI Plate"  # the standard plate of all Bambu printers
# enable_support with manual tree support creates no support but silences
# the slicer's false "floating regions" warning on relief details.
SUPPORT_SETTINGS = {"enable_support": "1", "support_type": "tree(manual)"}
STANDARD_NOZZLE = "Standard#1"  # one standard nozzle per dual-nozzle extruder


@dataclass(frozen=True)
class SettingsChoice:
    """What differs from the template in one project."""

    parts: bool  # colour by part: standard process instead of the fine one
    colours: tuple[str, ...]  # "#RRGGBB" per filament
    layer_mm: float
    first_layer_mm: float
    towers: tuple[tuple[float, float], ...]  # prime tower corner per plate


@cache
def load_template(key: str) -> dict:
    """Read a packaged template.

    Args: key template key of the printer. Returns: template dict.
    """
    return json.loads(
        (RESOURCE_DIR / "bambu" / f"{key}.json").read_text(encoding="utf-8")
    )


def format_mm(value: float) -> str:
    """Shortest text of a length, as the slicer writes it.

    Args: value mm. Returns: string without trailing zeros.
    """
    return f"{round(float(value), 4):g}"


def _base_settings(template: dict, parts: bool, count: int) -> dict:
    """Template settings of the chosen process for `count` filaments.

    Args: template; parts process switch; count filament slots.
    Returns: new settings dict.
    """
    settings = dict(template["layers"])
    if parts:
        settings.update(template["parts"])
    # Per-filament settings are one block per slot, all slots alike.
    for key, stride in template["per_filament"].items():
        if len(settings[key]) != stride:
            raise ValueError(f"template block size of {key} is wrong")
        settings[key] = settings[key] * count
    # This list numbers the slots, once per nozzle variant.
    variants = len(settings["filament_self_index"])
    settings["filament_self_index"] = [
        str(slot + 1) for slot in range(count) for _ in range(variants)
    ]
    return settings


def _changed_values(settings: dict, choice: SettingsChoice) -> dict:
    """Process settings that differ from the system preset.

    Args: settings template state; choice of this build.
    Returns: key -> new value.
    """
    wanted = {
        "layer_height": format_mm(choice.layer_mm),
        "initial_layer_print_height": format_mm(choice.first_layer_mm),
        **SUPPORT_SETTINGS,
    }
    return {key: value for key, value in wanted.items() if settings[key] != value}


def project_settings(template_key: str, choice: SettingsChoice) -> dict:
    """Complete project settings of one variant.

    Args: template_key printer template; choice of this build.
    Returns: dict for Metadata/project_settings.config.
    """
    template = load_template(template_key)
    count = len(choice.colours)
    # Template first, then what this build changes.
    settings = _base_settings(template, choice.parts, count)
    changed = _changed_values(settings, choice)
    settings.update(changed)
    # Studio keeps only the listed keys when it reloads the system preset.
    settings["different_settings_to_system"] = [";".join(sorted(changed))] + [""] * (
        count + 1
    )
    settings["inherits_group"] = [""] * (count + 2)
    settings["filament_colour"] = [colour.upper() for colour in choice.colours]
    settings["flush_volumes_matrix"] = flush_matrix(list(choice.colours), settings)
    # Bed and tower positions, one tower per plate.
    settings["curr_bed_type"] = BED_TYPE
    settings["wipe_tower_x"] = [format_mm(x) for x, _ in choice.towers]
    settings["wipe_tower_y"] = [format_mm(y) for _, y in choice.towers]
    # Dual nozzle printers cannot be sliced without knowing the fitted nozzles,
    # which Studio otherwise reads from a connected printer.
    nozzle_count = len(settings["nozzle_diameter"])
    if nozzle_count > 1:
        settings["extruder_nozzle_stats"] = [STANDARD_NOZZLE] * nozzle_count
    return settings
