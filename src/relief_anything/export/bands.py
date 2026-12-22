"""Height bands and layer numbers of a variant.

Usage: ``height_bands(model, plate_part_filament)`` tells which filament
prints which height range; ``layer_number(z, first, layer)`` converts a
print height into the layer count shown by slicers.
"""

from __future__ import annotations

from dataclasses import dataclass  # plain record

from relief_anything.contracts import VariantModel


@dataclass(frozen=True)
class Band:
    """One height range printed with one filament."""

    z_low: float  # bottom of the first layer of the band
    z_high: float  # top of the last layer, inf for the highest band
    filament_index: int  # 0-based


def layer_number(print_z: float, first_layer_mm: float, layer_mm: float) -> int:
    """1-based number of the layer whose top is at print_z.

    Args: print_z layer top; first_layer_mm and layer_mm layer heights.
    Returns: layer number.
    """
    return round((print_z - first_layer_mm) / layer_mm) + 1


def height_bands(model: VariantModel, base_filament: int) -> list[Band]:
    """The bands of a layer variant from bottom to top.

    Args: model variant with colour_changes; base_filament filament of
    the plate's mesh, which prints until the first change.
    Returns: list of Band; one band when there are no changes.
    """
    changes = sorted(model.colour_changes, key=lambda change: change.print_z_mm)
    # A change names the first new layer's top; its band starts one layer lower.
    starts = [0.0] + [
        round(change.print_z_mm - model.layer_mm, 6) for change in changes
    ]
    filaments = [base_filament] + [change.filament_index for change in changes]
    ends = starts[1:] + [float("inf")]
    return [
        Band(low, high, filament)
        for low, high, filament in zip(starts, ends, filaments, strict=True)
    ]
