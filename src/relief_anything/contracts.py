"""Shared data types between image engine, 3MF export and web service.

Usage: ``from relief_anything.contracts import ReliefRequest``. This
module holds plain data only, so each package can be built and tested
without importing the others.
"""
from __future__ import annotations

from collections.abc import Callable  # type of the progress callback
from dataclasses import dataclass, field  # plain data containers
from pathlib import Path  # output file locations
from types import MappingProxyType  # read-only table
from typing import Literal, NamedTuple  # closed sets of values, pairs with names

import numpy as np  # mesh arrays

# "two": base colour + one relief colour, one filament change.
# "swap": every colour is one height band, one change per colour.
# "parts": one body per colour, clean walls, many filament changes.
VariantId = Literal["two", "swap", "parts"]
VARIANTS: tuple[VariantId, ...] = ("two", "swap", "parts")

# "flat" suits logos and arms, "photo" reduces noise before splitting.
ImageMode = Literal["auto", "flat", "photo"]
# "auto" removes a uniform border colour or uses the alpha channel.
# "subject" cuts out the main subject with the optional photo model; the
# caller resolves it to a cut-out image before the engine is called.
BackgroundMode = Literal["auto", "keep", "remove", "subject"]
# "motif" follows the silhouette, the others are backing plates.
OutlineShape = Literal["motif", "rectangle", "rounded", "circle"]
# Side of the two-colour version that a palette colour belongs to.
TwoColourGroup = Literal["base", "relief"]

MIN_COLOURS = 2  # a relief needs a base and one more colour
MAX_COLOURS = 8  # two four-slot filament units
MAX_SIZES = 6  # plates of one build


class Range(NamedTuple):
    """Smallest and largest accepted value of one setting, both included."""

    lowest: float
    highest: float


# The only place for bounds: engine, export, API, CLI and page (/api/config) read it.
LIMITS = MappingProxyType({
    "colours": Range(MIN_COLOURS, MAX_COLOURS),
    "long_sides_mm": Range(20.0, 600.0),  # smaller cannot show colours
    "bed_mm": Range(50.0, 1000.0),  # each side of the own printer bed
    "margin_mm": Range(0.0, 60.0),
    "frame_mm": Range(0.0, 30.0),
    "base_mm": Range(0.6, 10.0),  # a thinner plate breaks
    "min_feature_mm": Range(0.2, 3.0),
    "texture_mm": Range(0.0, 1.5),  # higher shading relief breaks off
    "relief_scale": Range(1.0, 3.0),  # thinner bands let the colour below shine
    "first_layer_mm": Range(0.08, 0.6),
    "layer_mm": Range(0.04, 0.4),
    "parts_layer_mm": Range(0.04, 0.4),
})

# Receives a fraction from 0 to 1 and a stable step key for the UI.
ProgressCallback = Callable[[float, str], None]


class ReliefError(Exception):
    """Expected failure with a stable code that the UI translates."""

    def __init__(self, code: str, detail: str = "") -> None:
        """Store the reason. Args: code UI key; detail English text."""
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code  # e.g. "image_too_small"
        self.detail = detail  # log text, never a server path


@dataclass(frozen=True)
class PaletteColour:
    """One printed colour; palette order is the height order."""

    source_rgb: tuple[int, int, int]  # colour as found in the image
    filament_hex: str  # "#RRGGBB" shown in the slicer
    area_share: float  # share of the printed area, 0 to 1
    two_colour_group: TwoColourGroup  # side in the "two" variant
    # Image colours the user merged into this entry; they classify like source_rgb.
    merged_rgbs: tuple[tuple[int, int, int], ...] = ()


@dataclass(frozen=True)
class AnalyzeOptions:
    """Input of the colour analysis."""

    max_colours: int = 0  # 0 = choose automatically
    mode: ImageMode = "auto"
    background: BackgroundMode = "auto"


@dataclass(frozen=True)
class Analysis:
    """Suggested palette and facts about an uploaded image."""

    width_px: int
    height_px: int
    mode: ImageMode  # resolved mode, never "auto"
    background_removed: bool
    palette: tuple[PaletteColour, ...]  # bottom (base) to top
    warnings: tuple[str, ...] = ()  # stable codes, e.g. "low_resolution"


@dataclass(frozen=True)
class ReliefRequest:
    """Everything the user can choose for one build."""

    palette: tuple[PaletteColour, ...]  # bottom (base) to top
    printer_id: str = "bambu_p2s"
    bed_mm: tuple[float, float] | None = None  # only for "custom"
    variants: tuple[VariantId, ...] = VARIANTS
    long_sides_mm: tuple[float, ...] = (160.0,)  # one plate per size
    mode: ImageMode = "auto"
    background: BackgroundMode = "auto"
    outline: OutlineShape = "motif"
    margin_mm: float = 4.0  # base border around the motif
    frame_mm: float = 0.0  # raised rim in the top colour, 0 = none
    base_mm: float = 2.0  # thickness of the base plate
    min_feature_mm: float = 0.45  # thinnest printable line
    texture_mm: float = 0.6  # shading relief in the top colour, 0 = flat
    relief_scale: float = 1.0  # colour band thickness, 1 to 3 times normal
    first_layer_mm: float = 0.2
    layer_mm: float = 0.12  # layer variants "two" and "swap"
    parts_layer_mm: float = 0.2  # variant "parts"


@dataclass(frozen=True, eq=False)
class SurfacePreview:
    """Height picture of one plate for the live 3D view, without a mesh.

    Height of a pixel in mm: ``tops_mm[level] + texture / 255 * texture_mm``.
    """

    levels: np.ndarray  # (H, W) uint8 level ids, 255 = outside the plate
    texture: np.ndarray  # (H, W) uint8 shading, 0 = flat
    tops_mm: tuple[float, ...]  # flat top per level, ascending
    level_filaments: tuple[int, ...]  # filament index per level
    filament_hexes: tuple[str, ...]  # "#RRGGBB", base first
    size_mm: tuple[float, float]  # width and height of the picture
    notes: tuple[str, ...] = ()  # stable warning codes


@dataclass(frozen=True)
class Filament:
    """One filament slot of a variant."""

    name: str  # neutral name such as "Colour 1"
    hex: str  # "#RRGGBB"


@dataclass(frozen=True)
class ColourChange:
    """Filament change at the start of a height band."""

    print_z_mm: float  # top of the first layer in the new colour
    filament_index: int  # 0-based index into the filaments


@dataclass(frozen=True, eq=False)
class MeshPart:
    """One closed mesh with its filament, in model coordinates."""

    name: str
    filament_index: int  # 0-based index into the filaments
    vertices: np.ndarray  # (N, 3) float64 in mm
    faces: np.ndarray  # (M, 3) integer vertex ids, outward winding


@dataclass(frozen=True, eq=False)
class PlateModel:
    """One size; all parts share the origin x = y = z = 0."""

    title: str  # e.g. "160 mm"
    size_mm: tuple[float, float, float]
    parts: tuple[MeshPart, ...]  # exactly one for layer variants


@dataclass(frozen=True, eq=False)
class VariantModel:
    """Printable result of one variant, independent of file formats."""

    variant: VariantId
    filaments: tuple[Filament, ...]
    plates: tuple[PlateModel, ...]
    # Layer heights the filament changes are aligned to.
    first_layer_mm: float
    layer_mm: float
    colour_changes: tuple[ColourChange, ...] = ()  # empty for "parts"
    notes: tuple[str, ...] = ()  # stable warning codes


@dataclass(frozen=True)
class PrinterInfo:
    """Printer data for the UI and the plate layout."""

    printer_id: str  # e.g. "bambu_p2s", "prusa_mk4s", "custom"
    vendor: str
    name: str
    bed_mm: tuple[float, float]
    height_mm: float
    has_full_project: bool  # True = print settings are in the 3MF


@dataclass(frozen=True)
class OutputFile:
    """One file offered for download."""

    path: Path
    kind: str  # "bambu_3mf", "prusa_3mf", "generic_3mf", "stl_zip", ...
    variant: VariantId


@dataclass
class BuildResult:
    """Outcome of one job."""

    files: list[OutputFile] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
