"""Test double of relief_anything.export: four printers and small text files.

Usage: pass ``Backends(engine="fake_engine", export="fake_export")``.
"""
from __future__ import annotations

from dataclasses import replace  # the entered bed
from pathlib import Path  # output folder

from relief_anything.contracts import LIMITS, OutputFile, PrinterInfo, ReliefError

# Entries of the real catalogue; a contract test compares them.
PRINTERS = (
    PrinterInfo("bambu_p2s", "Bambu Lab", "P2S", (256.0, 256.0), 256.0, True),
    PrinterInfo("bambu_a1mini", "Bambu Lab", "A1 mini", (180.0, 180.0), 180.0, True),
    PrinterInfo("prusa_mk4s", "Prusa", "MK4S", (250.0, 210.0), 220.0, False),
    PrinterInfo(
        "custom", "Custom", "Custom bed size", (220.0, 220.0), 250.0, False
    ),
)


def list_printers() -> tuple[PrinterInfo, ...]:
    """Return the known printers.

    Returns:
        Printers, the custom entry last.
    """
    return PRINTERS


def get_printer(printer_id: str, bed_mm=None) -> PrinterInfo:
    """Look up a printer.

    Args:
        printer_id: Id of the list.
        bed_mm: Bed of the custom printer, without it the default applies.

    Returns:
        The printer, with the given bed for "custom".

    Raises:
        ReliefError: Unknown id or a bed outside the limits.
    """
    for printer in PRINTERS:
        if printer.printer_id != printer_id:
            continue
        # Catalogue printers have a fixed bed.
        if printer_id != "custom" or bed_mm is None:
            return printer
        # The same range as the real export.
        lowest, highest = LIMITS["bed_mm"]
        if not all(lowest <= side <= highest for side in bed_mm):
            raise ReliefError("invalid_bed_size")
        # The entered bed replaces the default.
        return replace(printer, bed_mm=(float(bed_mm[0]), float(bed_mm[1])))
    raise ReliefError("unknown_printer")


def check_fit(printer, size_mm, variant: str, filament_count: int) -> bool:
    """Compare the plate with the bed.

    Args:
        printer: Target printer.
        size_mm: Width and depth.
        variant: Unused by the fake.
        filament_count: Unused by the fake.

    Returns:
        True when both sides fit.
    """
    return size_mm[0] <= printer.bed_mm[0] and size_mm[1] <= printer.bed_mm[1]


def write_variant(model, printer, stem: str, out_dir: Path) -> list[OutputFile]:
    """Write a description and a mesh dump instead of real 3MF files.

    Args:
        model: Variant to describe.
        printer: Target printer.
        stem: Start of the file names.
        out_dir: Output folder.

    Returns:
        The two written files.
    """
    # Like the real export: the parts version needs room and may not fit.
    too_big = any(
        not check_fit(printer, plate.size_mm[:2], model.variant, len(model.filaments))
        for plate in model.plates
    )
    if too_big and model.variant == "parts":
        raise ReliefError("plate_too_small", "largest size: 180 x 180 mm")
    kind = "bambu_3mf" if printer.has_full_project else "generic_3mf"
    # Readable content, so tests can check the options.
    project = out_dir / f"{stem}_{model.variant}_{printer.printer_id}.3mf"
    lines = [f"{model.variant} {printer.printer_id} {printer.bed_mm}"]
    lines += [filament.hex for filament in model.filaments]
    lines += [str(change.print_z_mm) for change in model.colour_changes]
    # Same input gives the same bytes.
    project.write_text("\n".join(lines))
    meshes = out_dir / f"{stem}_{model.variant}_stl.zip"
    meshes.write_bytes(
        b"".join(
            part.vertices.tobytes() + part.faces.tobytes()
            for plate in model.plates
            for part in plate.parts
        )
    )
    return [
        OutputFile(project, kind, model.variant),
        OutputFile(meshes, "stl_zip", model.variant),
    ]
