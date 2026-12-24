"""Fixed builds whose output files are held as golden records.

Usage: ``record_case(case, folder)`` builds one case and describes its files;
``golden_renew.py`` stores the descriptions in ``golden/*.json``.
"""

from __future__ import annotations

import json  # golden records
from collections.abc import Iterator  # context manager type
from contextlib import contextmanager  # restore OpenCV afterwards
from dataclasses import dataclass, field  # case description
from pathlib import Path  # examples and records

import cv2  # its optimised paths depend on the CPU
import numpy as np  # drawn raster inputs
from golden_fingerprint import file_records
from PIL import Image  # raster inputs as PNG

from relief_anything.contracts import AnalyzeOptions, ReliefRequest
from relief_anything.engine import analyze_image, build_variant
from relief_anything.export import get_printer, write_variant

ROOT = Path(__file__).resolve().parents[2]  # repository
GOLDEN_DIR = Path(__file__).resolve().parent / "golden"
# One Bambu, one Prusa and one generic printer cover all file writers.
PRINTERS = ("bambu_p2s", "prusa_mk4s", "creality_ender3v3")
NEUTRAL_KINDS = ("generic_3mf", "stl_zip")  # the same for every printer


@dataclass(frozen=True)
class Case:
    """One input with its build options."""

    name: str  # also the name of the golden file
    image: str  # example file name, or a key of DRAWINGS
    options: dict = field(default_factory=dict)  # fields of ReliefRequest
    printers: tuple[str, ...] = PRINTERS


def draw_photo() -> np.ndarray:
    """A photo-like picture from integer arithmetic, equal on every machine.

    Args: none. Returns: (H, W, 3) uint8.
    """
    rows, columns = np.mgrid[0:300, 0:420]
    # Soft colour ramps with a bright disc and fine grain on top.
    red = columns * 255 // 419
    green = rows * 255 // 299
    blue = 255 - (red + green) // 2
    pixels = np.stack([red, green, blue], axis=2)
    # The disc is a second, brighter motif inside the ramps.
    disc = (columns - 260) ** 2 + (rows - 130) ** 2 < 80**2
    pixels[disc] = (pixels[disc] + 3 * 255) // 4
    # Integer arithmetic instead of a random generator keeps it reproducible.
    grain = (columns * 7919 + rows * 104729) % 23 - 11
    return np.clip(pixels + grain[:, :, None], 0, 255).astype(np.uint8)


def draw_badge() -> np.ndarray:
    """A grainy flat logo on white, so the background has to be removed.

    Args: none. Returns: (H, W, 3) uint8.
    """
    rows, columns = np.mgrid[0:400, 0:400]
    distance = (columns - 200) ** 2 + (rows - 200) ** 2
    pixels = np.full((400, 400, 3), 255, dtype=np.int64)
    # Three rings and a bar with thin lines inside.
    pixels[distance < 170**2] = (20, 20, 20)
    pixels[distance < 150**2] = (230, 180, 40)
    pixels[distance < 90**2] = (190, 30, 40)
    # A light bar across the inner rings, dark hairlines in the centre.
    pixels[(abs(rows - 200) < 18) & (distance < 150**2)] = (250, 250, 250)
    pixels[(columns % 60 < 3) & (distance < 90**2)] = (20, 20, 20)
    grain = (columns * 7919 + rows * 104729) % 9 - 4
    return np.clip(pixels + grain[:, :, None], 0, 255).astype(np.uint8)


def draw_engraved() -> np.ndarray:
    """A shaded gold field with fur-like strokes, which become engravings.

    Args: none. Returns: (H, W, 3) uint8.
    """
    pixels = np.zeros((600, 800, 3), dtype=np.int64)
    ramp = np.arange(640)[:, None]  # curved metal from dark to light
    dark, light = np.array((170, 125, 45)), np.array((250, 215, 130))
    # The metal field sits inside a black frame.
    pixels[60:540, 80:720] = dark + ramp * (light - dark) // 639
    # Two flat fields give the palette a red and a black.
    pixels[120:301, 120:321] = (190, 30, 40)
    pixels[360:501, 120:321] = (20, 20, 20)
    # Thirty short slanted strokes in rows of six.
    for number in range(30):
        x, y = 360 + 55 * (number % 6), 100 + 75 * (number // 6)
        # Each stroke is two pixels wide and slanted.
        for step in range(16):
            pixels[y + step, x + 2 * step // 3 : x + 2 * step // 3 + 2] = (20, 20, 20)
    return pixels.astype(np.uint8)


DRAWINGS = {
    "photo.png": draw_photo,
    "badge.png": draw_badge,
    "engraved.png": draw_engraved,
}
CASES = (
    # Every shipped example with the default options.
    *(
        Case(path.stem, path.name, {"long_sides_mm": (80.0,)})
        for path in sorted((ROOT / "examples").glob("*.svg"))
    ),
    # The options of the plate: backing shape, rim, two sizes, taller relief.
    Case(
        "options",
        "logo.svg",
        {
            "outline": "rounded",
            "margin_mm": 6.0,
            "frame_mm": 3.0,
            "base_mm": 3.0,
            "relief_scale": 2.0,
            "long_sides_mm": (60.0, 180.0),
        },
        ("bambu_p2s", "prusa_mk4s"),
    ),
    # The raster paths: photo smoothing with texture, background removal, and
    # fine strokes that are engraved into shaded metal.
    Case("photo", "photo.png", {"long_sides_mm": (80.0,)}, ("prusa_mk4s",)),
    Case("badge", "badge.png", {"long_sides_mm": (80.0,)}, ("bambu_p2s",)),
    Case("engraved", "engraved.png", {"long_sides_mm": (120.0,)}, ("bambu_p2s",)),
    # Two nozzles: another printer preset, flush table and filament map.
    Case("dual_nozzle", "badge.png", {"long_sides_mm": (80.0,)}, ("bambu_h2d",)),
)


def input_image(case: Case, folder: Path) -> Path:
    """The image of a case, drawn when it is no example.

    Args: case; folder for drawn images. Returns: image path.
    """
    draw = DRAWINGS.get(case.image)
    if draw is None:
        return ROOT / "examples" / case.image
    # Drawn inputs are stored as lossless PNG.
    path = folder / case.image
    Image.fromarray(draw()).save(path)
    return path


@contextmanager
def portable_image_library() -> Iterator[None]:
    """Run OpenCV without its CPU specific shortcuts, then restore them.

    SIMD and IPP paths change some meshes from one CPU type to the next; the
    plain paths give the records the same result on every x86 machine.

    Args: none. Returns: context manager.
    """
    optimised, ipp = cv2.useOptimized(), cv2.ipp.useIPP()
    cv2.setUseOptimized(False)
    cv2.ipp.setUseIPP(False)
    try:
        yield
    finally:
        # Other tests keep the fast paths.
        cv2.setUseOptimized(optimised)
        cv2.ipp.setUseIPP(ipp)


def record_case(case: Case, folder: Path) -> dict[str, dict]:
    """Build one case and describe the palette and every written file.

    Args: case; folder for input and output. Returns: key -> record.
    """
    with portable_image_library():
        return _record_build(case, folder)


def _record_build(case: Case, folder: Path) -> dict[str, dict]:
    """Analyse, build and write one case.

    Args: case; folder for input and output. Returns: key -> record.
    """
    image = input_image(case, folder)
    request = ReliefRequest(palette=(), **case.options)
    # The suggested palette is what run_build would use.
    options = AnalyzeOptions(mode=request.mode, background=request.background)
    analysis = analyze_image(image, options)
    request = ReliefRequest(palette=analysis.palette, **case.options)
    # What the analysis suggests is part of the output a user sees.
    records = {
        "analysis": {
            "mode": analysis.mode,
            "background_removed": analysis.background_removed,
            "warnings": list(analysis.warnings),
        },
        **{
            f"palette/{index}": {
                "hex": colour.filament_hex,
                "share": round(colour.area_share, 4),
                "group": colour.two_colour_group,
            }
            for index, colour in enumerate(analysis.palette)
        },
    }
    # Each variant is built once and written for every printer of the case.
    for variant in request.variants:
        model = build_variant(image, request, variant, lambda *_: None)
        records[f"notes/{variant}"] = {"codes": list(model.notes)}
        # One output folder per printer, names would collide otherwise.
        for printer_id in case.printers:
            printer = get_printer(printer_id)
            files = write_variant(model, printer, case.name, folder / printer_id)
            _add_files(records, printer_id, files)
    # JSON turns the tuples into lists when the records are stored.
    return records


def _add_files(records: dict, printer_id: str, files: list) -> None:
    """Add the written files of one printer to the records.

    Args: records to extend; printer_id; files of write_variant.
    Returns: nothing; raises when a neutral file differs between printers.
    """
    for output in files:
        # Projects belong to a printer, the neutral files to none.
        owner = "any" if output.kind in NEUTRAL_KINDS else printer_id
        for entry, record in file_records(output.path).items():
            key = f"{owner}/{output.path.name}/{entry}"
            previous = records.setdefault(key, record)
            # A neutral file must be the same for every printer.
            if previous != record:
                raise AssertionError(f"{key} depends on the printer")


def golden_text(records: dict) -> str:
    """One line per record, so a changed output gives a readable diff.

    Args: records. Returns: JSON text.
    """
    lines = [
        f"{json.dumps(key)}: {json.dumps(value, sort_keys=True)}"
        for key, value in records.items()
    ]
    return "{\n" + ",\n".join(lines) + "\n}\n"
