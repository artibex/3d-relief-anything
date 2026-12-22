"""Small printable test models built with manifold3d.

Usage: ``stepped_model("swap", 4, (160.0, 100.0))`` returns a
VariantModel of nested rectangular steps, one plate per long side.
"""

from __future__ import annotations

from manifold3d import Manifold

from relief_anything.contracts import (
    ColourChange,
    Filament,
    MeshPart,
    PlateModel,
    VariantModel,
)

# Eight clearly different filament colours, darkest base first.
COLOURS = ("#101010", "#FFFFFF", "#C12E1F", "#0A2989",
           "#F4EE2A", "#00AE42", "#FF6A13", "#5E43B7")  # fmt: skip
BASE_MM = 2.0  # base plate, on the grid of 0.12 and 0.2 mm layers
STEP_MM = 0.6  # height of every further colour, also on both grids
FIRST_LAYER_MM = 0.2
LAYER_MM = 0.12  # variants "two" and "swap"
PARTS_LAYER_MM = 0.2  # variant "parts"


def _block(width: float, depth: float, inset: float, z_low: float, z_high: float):
    """Axis aligned box inset from the plate border.

    Args: width, depth plate size; inset distance to each border; z range.
    Returns: Manifold.
    """
    size = (width - 2 * inset, depth - 2 * inset, z_high - z_low)
    return Manifold.cube(size).translate((inset, inset, z_low))


def _part(name: str, filament: int, solid: Manifold) -> MeshPart:
    """Turn a manifold into a mesh part.

    Args: name; filament index; solid. Returns: MeshPart.
    """
    mesh = solid.to_mesh64()
    return MeshPart(name, filament, mesh.vert_properties[:, :3], mesh.tri_verts)


def _tops(count: int) -> list[float]:
    """Top height of every colour.

    Args: count colours. Returns: list of mm.
    """
    return [round(BASE_MM + STEP_MM * k, 4) for k in range(count)]


def layer_plate(count: int, width: float, depth: float) -> tuple[MeshPart, ...]:
    """One solid stepped pyramid; colour comes from height only.

    Args: count colours; width, depth in mm. Returns: a single part.
    """
    step = min(width, depth) / (2 * count + 2)  # ring width of one colour
    tops = _tops(count)
    solid = _block(width, depth, 0.0, 0.0, tops[0])
    # Each further colour is a smaller slab on top.
    for k in range(1, count):
        solid += _block(width, depth, k * step, tops[k - 1], tops[k])
    return (_part("relief", 0, solid),)


def colour_parts(count: int, width: float, depth: float) -> tuple[MeshPart, ...]:
    """Base plate plus one ring column per further colour.

    Args: count colours; width, depth in mm. Returns: one part per colour.
    """
    step = min(width, depth) / (2 * count + 2)
    tops = _tops(count)
    parts = [_part("colour_1", 0, _block(width, depth, 0.0, 0.0, tops[0]))]
    for k in range(1, count):
        column = _block(width, depth, k * step, tops[0], tops[k])
        # Everything inside the next ring belongs to the higher colours.
        if k + 1 < count:
            column -= _block(width, depth, (k + 1) * step, tops[0], tops[-1])
        parts.append(_part(f"colour_{k + 1}", k, column))
    return tuple(parts)


def stepped_model(
    variant: str, count: int, long_sides: tuple[float, ...] = (120.0,),
    aspect: float = 0.7,
) -> VariantModel:  # fmt: skip
    """A complete variant with one plate per long side.

    Args: variant id; count colours (2 for "two"); long_sides mm per plate;
    aspect depth divided by width. Returns: VariantModel.
    """
    parts_mode = variant == "parts"
    layer_mm = PARTS_LAYER_MM if parts_mode else LAYER_MM
    # Both builders share the tops, so heights agree.
    build = colour_parts if parts_mode else layer_plate
    tops = _tops(count)
    plates = tuple(
        PlateModel(
            title=f"{side:g} mm",
            size_mm=(side, side * aspect, tops[-1]),
            parts=build(count, side, side * aspect),
        )
        for side in long_sides
    )
    # print_z is the top of the first layer printed in the new colour.
    changes = () if parts_mode else tuple(
        ColourChange(round(tops[k - 1] + layer_mm, 4), k) for k in range(1, count)
    )  # fmt: skip
    return VariantModel(
        variant=variant,
        filaments=tuple(Filament(f"Colour {k + 1}", COLOURS[k]) for k in range(count)),
        plates=plates,
        first_layer_mm=FIRST_LAYER_MM,
        layer_mm=layer_mm,
        colour_changes=changes,
    )
