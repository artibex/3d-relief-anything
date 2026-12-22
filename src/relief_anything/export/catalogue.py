"""Printer catalogue read from ``resources/printers.json``.

Usage: ``list_printers()`` and ``get_printer(id, bed_mm)`` for the web
service; ``get_spec(printer)`` gives the export modules the extra data
of a printer (Bambu template, plate size, blocked bed area).
"""

from __future__ import annotations

import json  # the catalogue is a data file
import math  # reject non-finite bed sizes
from dataclasses import dataclass, replace  # immutable catalogue entries
from functools import cache  # read the file once
from pathlib import Path  # locate the package data

from relief_anything.contracts import PrinterInfo, ReliefError

RESOURCE_DIR = Path(__file__).resolve().parent / "resources"  # packaged files
CUSTOM_ID = "custom"  # the entry with a free bed size
MIN_BED_MM = 50.0  # smallest custom bed that can hold a relief
MAX_BED_MM = 1000.0  # larger values are certainly typing errors


@dataclass(frozen=True)
class PrinterSpec:
    """One catalogue entry: public data plus what the export needs."""

    info: PrinterInfo  # the part shown to the user
    source: str  # where bed size and height come from
    template: str  # Bambu template key, "" for other printers
    plate_mm: tuple[float, float]  # full plate, decides Bambu's plate grid
    origin_mm: tuple[float, float]  # corner of the usable bed on the plate
    exclude_mm: tuple[float, float]  # blocked front-left rectangle
    tool_changer: bool  # one nozzle per filament, such as the Prusa XL

    @property
    def is_bambu(self) -> bool:
        """True when a complete Bambu project can be written.

        Args: none. Returns: bool.
        """
        return bool(self.template)


def _pair(values: list) -> tuple[float, float]:
    """Turn a JSON pair into floats.

    Args: values two numbers. Returns: (x, y).
    """
    return float(values[0]), float(values[1])


def _spec_from_entry(entry: dict, sources: dict) -> PrinterSpec:
    """Build one spec from its JSON record.

    Args: entry printer record; sources source key -> description.
    Returns: PrinterSpec.
    """
    bed_mm = _pair(entry["bed_mm"])
    template = entry.get("template", "")  # only Bambu printers have one
    info = PrinterInfo(
        printer_id=entry["id"],
        vendor=entry["vendor"],
        name=entry["name"],
        bed_mm=bed_mm,
        height_mm=float(entry["height_mm"]),
        has_full_project=bool(template),
    )
    # Most printers use the whole plate and block nothing.
    return PrinterSpec(
        info=info,
        source=sources[entry["source"]],
        template=template,
        plate_mm=_pair(entry.get("plate_mm", bed_mm)),
        origin_mm=_pair(entry.get("origin_mm", (0, 0))),
        exclude_mm=_pair(entry.get("exclude_mm", (0, 0))),
        tool_changer=entry.get("tool_changer", False),
    )


@cache
def catalogue() -> dict[str, PrinterSpec]:
    """All printers in catalogue order.

    Args: none. Returns: printer id -> spec; "custom" comes last.
    """
    document = json.loads((RESOURCE_DIR / "printers.json").read_text(encoding="utf-8"))
    specs = [
        _spec_from_entry(entry, document["sources"]) for entry in document["printers"]
    ]
    return {spec.info.printer_id: spec for spec in specs}


def list_printers() -> tuple[PrinterInfo, ...]:
    """Printers offered to the user.

    Args: none. Returns: PrinterInfo tuple; the last entry is "custom".
    """
    return tuple(spec.info for spec in catalogue().values())


def _checked_bed(bed_mm: tuple[float, float]) -> tuple[float, float]:
    """Validate a user's bed size.

    Args: bed_mm (width, depth).
    Returns: the size as floats; raises ReliefError invalid_bed_size.
    """
    try:
        width, depth = (float(value) for value in bed_mm)
    except (TypeError, ValueError) as error:
        raise ReliefError("invalid_bed_size", "two numbers are required") from error
    # Non-finite values would slip through plain range comparisons.
    for value in (width, depth):
        if not math.isfinite(value) or not MIN_BED_MM <= value <= MAX_BED_MM:
            raise ReliefError(
                "invalid_bed_size",
                f"each side must be {MIN_BED_MM:.0f} to {MAX_BED_MM:.0f} mm",
            )
    return width, depth


def get_printer(
    printer_id: str, bed_mm: tuple[float, float] | None = None
) -> PrinterInfo:
    """Look up a printer.

    Args: printer_id catalogue id; bed_mm bed size, used for "custom" only.
    Returns: PrinterInfo; raises ReliefError unknown_printer.
    """
    spec = catalogue().get(printer_id)
    if spec is None:
        raise ReliefError("unknown_printer", "not in the printer catalogue")
    # Only the custom entry takes the size from the request.
    if printer_id == CUSTOM_ID and bed_mm is not None:
        return replace(spec.info, bed_mm=_checked_bed(bed_mm))
    return spec.info


def get_spec(printer: PrinterInfo) -> PrinterSpec:
    """Catalogue data of a printer, keeping a custom bed size.

    Args: printer value returned by get_printer.
    Returns: PrinterSpec whose info is the given printer.
    """
    get_printer(printer.printer_id)  # raises for a foreign id
    spec = catalogue()[printer.printer_id]
    if printer.printer_id != CUSTOM_ID:
        return spec
    # A custom bed is its own plate.
    bed_mm = _checked_bed(printer.bed_mm)
    return replace(spec, info=printer, plate_mm=bed_mm)
