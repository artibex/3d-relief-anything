"""3MF and STL export of relief variants, without any slicer.

Usage::

    from relief_anything.export import get_printer, write_variant
    files = write_variant(model, get_printer("bambu_p2s"), "logo", out_dir)

Bambu printers get one multi-plate Bambu Studio project with all print
settings. Other printers get a PrusaSlicer project per size. Every
printer also gets a neutral coloured 3MF per size and one STL archive.
"""

from __future__ import annotations

import re  # validate colour codes
from dataclasses import replace  # shift meshes without touching the input
from pathlib import Path  # output folder

import numpy as np  # mesh bounds

# Data types shared with the engine and the web service.
from relief_anything.contracts import (
    MAX_COLOURS,
    OutputFile,
    PlateModel,
    PrinterInfo,
    ReliefError,
    VariantId,
    VariantModel,
)

# One writer module per file format.
from relief_anything.export.bambu_project import write_bambu_project
from relief_anything.export.bodies import colour_bodies
from relief_anything.export.catalogue import (
    PrinterSpec,
    get_printer,
    get_spec,
    list_printers,
)

# Placement, naming and the other writers.
from relief_anything.export.generic_3mf import write_generic_3mf
from relief_anything.export.layout import (
    Placement,
    place,
    require_placement,
    tower_size,
)

# File names, the other writers and the STL archive.
from relief_anything.export.naming import safe_name
from relief_anything.export.prusa_project import write_prusa_project
from relief_anything.export.stl_zip import write_stl_zip

# The public functions of the function contract.
__all__ = ["check_fit", "get_printer", "list_printers", "write_variant"]

HEX_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")  # the only accepted notation
ORIGIN_TOLERANCE_MM = 1e-6  # meshes closer to the origin are not moved


def check_fit(
    printer: PrinterInfo,
    size_mm: tuple[float, float],
    variant: VariantId,
    filament_count: int,
) -> bool:
    """Whether a relief fits the printer, including the prime tower.

    Args: printer; size_mm (width, depth); variant; filament_count.
    Returns: bool.
    """
    spec = get_spec(printer)
    tower = tower_size(spec, variant, filament_count)
    return place(spec, size_mm, tower) is not None


def _check_model(model: VariantModel) -> None:
    """Refuse models the file formats cannot express.

    Args: model variant. Returns: nothing; raises ReliefError.
    """
    if len(model.filaments) > MAX_COLOURS:
        raise ReliefError("too_many_colours", f"at most {MAX_COLOURS} filaments")
    # Colours end up in XML and settings, so only one notation.
    for filament in model.filaments:
        if not HEX_COLOUR.fullmatch(filament.hex):
            raise ReliefError("invalid_colour", "filament colours must be #RRGGBB")
    # Every index must point at an existing filament.
    used = [part.filament_index for plate in model.plates for part in plate.parts]
    used += [change.filament_index for change in model.colour_changes]
    # An empty plate would give a file no slicer opens.
    if not model.plates or not all(plate.parts for plate in model.plates):
        raise ReliefError("empty_model", "a plate has no mesh")
    if any(not 0 <= index < len(model.filaments) for index in used):
        raise ReliefError("invalid_mesh", "unknown filament index")


def _anchored(plate: PlateModel) -> tuple[PlateModel, tuple[float, float]]:
    """A plate whose lowest corner is at x = y = 0, and its true size.

    Args: plate. Returns: (plate, (width, depth)).
    """
    low = np.min([part.vertices.min(axis=0) for part in plate.parts], axis=0)
    high = np.max([part.vertices.max(axis=0) for part in plate.parts], axis=0)
    # The layout needs the true extent, not the declared one.
    size = (float(high[0] - low[0]), float(high[1] - low[1]))
    if np.abs(low[:2]).max() <= ORIGIN_TOLERANCE_MM:
        return plate, size
    # Shift copies only; the input model stays untouched.
    offset = np.array([low[0], low[1], 0.0])
    parts = tuple(
        replace(part, vertices=part.vertices - offset) for part in plate.parts
    )
    return replace(plate, parts=parts), size


def _size_labels(plates: tuple[PlateModel, ...]) -> list[str]:
    """Unique file name label of every plate.

    Args: plates. Returns: labels such as "160_mm".
    """
    labels: list[str] = []
    for number, plate in enumerate(plates, start=1):
        label = safe_name(plate.title, f"plate_{number}")
        # Two plates of equal title must not overwrite each other.
        if label in labels:
            label = f"{label}_{number}"
        labels.append(label)
    return labels


def _write_projects(
    model: VariantModel,
    spec: PrinterSpec,
    placements: list[Placement],
    bodies: list,
    base: Path,
) -> list[OutputFile]:
    """The slicer projects of the chosen printer.

    Args: model; spec printer; placements and bodies per plate; base output
    path without suffix. Returns: written files.
    """
    # Bambu takes all plates in one project.
    if spec.is_bambu:
        # The printer id tells the projects of one folder apart.
        path = base.with_name(f"{base.name}_{spec.info.printer_id}.3mf")
        write_bambu_project(path, model, spec, placements)
        return [OutputFile(path, "bambu_3mf", model.variant)]
    files = []
    # PrusaSlicer gets one project per size.
    labels = _size_labels(model.plates)
    # Placement and bodies follow the plate order.
    for index, plate in enumerate(model.plates):
        # One project per size.
        path = base.with_name(f"{base.name}_{labels[index]}_prusa.3mf")
        write_prusa_project(path, model, plate, spec, placements[index], bodies[index])
        files.append(OutputFile(path, "prusa_3mf", model.variant))
    return files


def _write_neutral(model: VariantModel, bodies: list, base: Path) -> list[OutputFile]:
    """Files that every slicer can read.

    Args: model; bodies per plate; base output path without suffix.
    Returns: written files.
    """
    labels = _size_labels(model.plates)
    # The neutral files do not depend on the printer.
    files = []
    for index, plate in enumerate(model.plates):
        # Same label as the STL folder.
        path = base.with_name(f"{base.name}_{labels[index]}_colour.3mf")
        write_generic_3mf(path, model, plate, bodies[index])
        files.append(OutputFile(path, "generic_3mf", model.variant))
    # One archive holds the STL files of all sizes.
    archive = base.with_name(f"{base.name}_stl.zip")
    write_stl_zip(archive, model, labels, bodies)
    return [*files, OutputFile(archive, "stl_zip", model.variant)]


def write_variant(
    model: VariantModel, printer: PrinterInfo, stem: str, out_dir: Path
) -> list[OutputFile]:
    """Write all files of one variant.

    Args: model printable result; printer; stem file name start (any
    text); out_dir target folder. Returns: written files, project first;
    raises ReliefError (plate_too_small and others).
    """
    _check_model(model)
    spec = get_spec(printer)
    # All later steps work on meshes that start at the origin.
    anchored = [_anchored(plate) for plate in model.plates]
    model = replace(model, plates=tuple(plate for plate, _ in anchored))
    # Check every plate before the first file is written.
    placements = [
        require_placement(spec, size, model.variant, len(model.filaments))
        for _, size in anchored
    ]
    # Cut once; every neutral and Prusa file reuses the bodies.
    bodies = [colour_bodies(model, plate) for plate in model.plates]
    out_dir.mkdir(parents=True, exist_ok=True)
    # The stem is user text, so it is reduced to a safe name.
    base = out_dir / f"{safe_name(stem)}_{model.variant}"
    projects = _write_projects(model, spec, placements, bodies, base)
    return projects + _write_neutral(model, bodies, base)
