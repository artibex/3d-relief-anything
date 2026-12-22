"""Where models and prime towers stand on the plates.

Usage: ``place(spec, size_mm, tower)`` returns the model and tower corner
on one plate, ``check_fit`` answers whether a relief fits at all, and
``plate_origin`` gives the position of a plate in Bambu's plate grid.
"""

from __future__ import annotations

import math  # plate grid columns
from dataclasses import dataclass  # placement record

from relief_anything.contracts import ReliefError, VariantId
from relief_anything.export.catalogue import PrinterSpec

EDGE_MARGIN_MM = 3.0  # model keeps this distance to every bed edge
BACK_MARGIN_MM = 5.0  # model distance to the back edge when pushed back
FRONT_MARGIN_MM = 9.0  # tower corner to the front edge, its ribs reach 5 mm out
TOWER_X_MM = 15.0  # tower corner x when it stands in front of the model
BESIDE_TOWER_X_MM = 7.0  # tower corner x when it stands left of the model
TOWER_GAP_MM = 4.0  # free space wanted between tower and model
EXCLUDE_CLEARANCE_MM = 4.0  # distance to a blocked bed area
PLATE_GAP_FACTOR = 1.2  # Bambu places plates 1.2 plate sizes apart
TOLERANCE_MM = 1e-6  # ignores float noise at exact limits

# Reserved tower squares (mm) from the tower corner, measured on slices of the
# written projects (Bambu Studio 02.09: at most 28 mm layers, 51 mm 8 parts).
BAMBU_LAYER_TOWER_MM = 32.0  # one change per layer at most
BAMBU_PARTS_TOWER_MM = 28.0  # up to two filaments inside one layer
BAMBU_PARTS_STEP_MM = 4.5  # more space for every further filament
# PrusaSlicer's wipe tower: fixed width, depth grows with the filament count.
PRUSA_TOWER_WIDTH_MM = 66.0
PRUSA_TOWER_BASE_DEPTH_MM = 24.0
PRUSA_TOWER_STEP_MM = 14.0


@dataclass(frozen=True)
class Placement:
    """Lower-left corners on one plate, in plate coordinates."""

    model: tuple[float, float]
    tower: tuple[float, float] | None  # None when no tower is printed


def tower_size(
    spec: PrinterSpec, variant: VariantId, filament_count: int
) -> tuple[float, float] | None:
    """Room the prime tower needs.

    Args: spec printer; variant; filament_count filaments of the variant.
    Returns: (width, depth) in mm, or None when no tower is printed.
    """
    if filament_count < 2:
        return None
    extra = filament_count - 2  # filaments beyond the first pair
    if spec.is_bambu:
        side = BAMBU_LAYER_TOWER_MM
        # Parts print several colours per layer and need a larger tower.
        if variant == "parts":
            side = BAMBU_PARTS_TOWER_MM + BAMBU_PARTS_STEP_MM * extra
        return side, side
    # Other printers change the filament by hand (M600) in layer variants.
    if variant != "parts":
        return None
    depth = PRUSA_TOWER_BASE_DEPTH_MM + PRUSA_TOWER_STEP_MM * extra
    return PRUSA_TOWER_WIDTH_MM, depth


def _tower_corner_x(spec: PrinterSpec, preferred: float) -> float:
    """Tower x that avoids a blocked front-left area.

    Args: spec printer; preferred x in mm. Returns: x in mm.
    """
    width = spec.exclude_mm[0]
    return max(preferred, width + EXCLUDE_CLEARANCE_MM) if width else preferred


def _place_front(
    spec: PrinterSpec, size: tuple[float, float], tower: tuple[float, float]
) -> Placement | None:
    """Tower front-left, model behind it, centred when there is room.

    Args: spec printer; size model (w, d); tower (w, d).
    Returns: Placement in bed coordinates, or None if it does not fit.
    """
    bed_x, bed_y = spec.info.bed_mm
    lowest = FRONT_MARGIN_MM + tower[1] + TOWER_GAP_MM  # behind the tower
    highest = bed_y - BACK_MARGIN_MM - size[1]
    too_wide = size[0] > bed_x - 2 * EDGE_MARGIN_MM + TOLERANCE_MM
    if too_wide or highest < lowest - TOLERANCE_MM:
        return None
    # Centred in y unless the tower needs the room.
    y_mm = min(max((bed_y - size[1]) / 2, lowest), highest)
    tower_x = _tower_corner_x(spec, TOWER_X_MM)
    return Placement(((bed_x - size[0]) / 2, y_mm), (tower_x, FRONT_MARGIN_MM))


def _place_beside(
    spec: PrinterSpec, size: tuple[float, float], tower: tuple[float, float]
) -> Placement | None:
    """Tower front-left, model to the right of it (tall portraits).

    Args: spec printer; size model (w, d); tower (w, d).
    Returns: Placement in bed coordinates, or None if it does not fit.
    """
    bed_x, bed_y = spec.info.bed_mm
    tower_x = _tower_corner_x(spec, BESIDE_TOWER_X_MM)
    # The model may move between the tower and the right edge.
    leftmost = tower_x + tower[0] + TOWER_GAP_MM
    rightmost = bed_x - EDGE_MARGIN_MM - size[0]
    # Beside the tower the whole bed depth is available.
    too_deep = size[1] > bed_y - 2 * EDGE_MARGIN_MM + TOLERANCE_MM
    if too_deep or rightmost < leftmost - TOLERANCE_MM:
        return None
    # Centred in x unless that would hit the tower.
    x_mm = min(max((bed_x - size[0]) / 2, leftmost), rightmost)
    return Placement((x_mm, (bed_y - size[1]) / 2), (tower_x, FRONT_MARGIN_MM))


def _place_alone(spec: PrinterSpec, size: tuple[float, float]) -> Placement | None:
    """Centred model without a tower.

    Args: spec printer; size model (w, d).
    Returns: Placement in bed coordinates, or None if it does not fit.
    """
    bed = spec.info.bed_mm
    # Both sides keep the edge margin.
    limit = [bed[axis] - 2 * EDGE_MARGIN_MM + TOLERANCE_MM for axis in (0, 1)]
    if size[0] > limit[0] or size[1] > limit[1]:
        return None
    return Placement(((bed[0] - size[0]) / 2, (bed[1] - size[1]) / 2), None)


def place(
    spec: PrinterSpec,
    size_mm: tuple[float, float],
    tower: tuple[float, float] | None,
) -> Placement | None:
    """Model and tower position of a plate.

    Args: spec printer; size_mm model (width, depth); tower (w, d) or None.
    Returns: Placement in plate coordinates, or None if it does not fit.
    """
    if tower is None:
        found = _place_alone(spec, size_mm)
    else:
        found = _place_front(spec, size_mm, tower) or _place_beside(
            spec, size_mm, tower
        )
    # The caller turns this into a readable error.
    if found is None:
        return None
    # The usable bed may start inside the plate (dual nozzle printers).
    shift_x, shift_y = spec.origin_mm
    model = (found.model[0] + shift_x, found.model[1] + shift_y)
    # The tower moves with the usable bed as well.
    if found.tower is None:
        return Placement(model, None)
    return Placement(model, (found.tower[0] + shift_x, found.tower[1] + shift_y))


def largest_fit(
    spec: PrinterSpec,
    size_mm: tuple[float, float],
    tower: tuple[float, float] | None,
) -> tuple[float, float]:
    """Largest size with the same aspect ratio that fits.

    Args: spec printer; size_mm wanted (width, depth); tower (w, d) or None.
    Returns: (width, depth) in mm, (0, 0) when nothing fits.
    """
    low, high = 0.0, max(spec.info.bed_mm) / max(size_mm)
    # Bisect the scale; 30 steps are far below 0.01 mm.
    for _ in range(30):
        scale = (low + high) / 2
        # Fitting sizes raise the lower end of the search.
        if place(spec, (size_mm[0] * scale, size_mm[1] * scale), tower):
            low = scale
        else:
            high = scale
    return size_mm[0] * low, size_mm[1] * low


def require_placement(
    spec: PrinterSpec,
    size_mm: tuple[float, float],
    variant: VariantId,
    filament_count: int,
) -> Placement:
    """Placement of a plate, or a clear error.

    Args: spec printer; size_mm model (w, d); variant; filament_count.
    Returns: Placement; raises ReliefError plate_too_small.
    """
    tower = tower_size(spec, variant, filament_count)
    found = place(spec, size_mm, tower)
    if found is None:
        width, depth = largest_fit(spec, size_mm, tower)
        # Round down so that the suggested size really fits.
        raise ReliefError(
            "plate_too_small",
            f"largest size for this printer and variant: "
            f"{math.floor(width)} x {math.floor(depth)} mm",
        )
    return found


def plate_columns(count: int) -> int:
    """Plates per row in Bambu's plate grid (see PartPlateList).

    Args: count number of plates. Returns: column count.
    """
    root = math.sqrt(count)  # the grid is roughly square
    rounded = math.floor(root + 0.5)  # rounds half up like C
    return rounded + 1 if root > rounded else rounded


def plate_origin(index: int, count: int, spec: PrinterSpec) -> tuple[float, float]:
    """Position of a plate in the project's coordinates.

    Args: index 0-based plate; count plates in the project; spec printer.
    Returns: (x, y); further rows lie at negative y.
    """
    row, column = divmod(index, plate_columns(count))
    # Bambu counts plates row by row from the top left.
    stride_x = spec.plate_mm[0] * PLATE_GAP_FACTOR
    stride_y = spec.plate_mm[1] * PLATE_GAP_FACTOR
    return column * stride_x, -row * stride_y
