"""One closed body per filament, for formats without height changes.

Usage: ``colour_bodies(model, plate)``. Layer variants have one mesh whose
colour depends on the height, so it is cut at the colour changes; parts
variants already hold one mesh per colour.
"""

from __future__ import annotations

from dataclasses import dataclass  # plain record

import numpy as np  # mesh arrays
from manifold3d import Error, Manifold, Mesh64  # exact cutting and union

from relief_anything.contracts import (
    MeshPart,
    PlateModel,
    ReliefError,
    VariantModel,
)
from relief_anything.export.bands import Band, height_bands

MIN_BODY_MM3 = 1e-3  # smaller cut remnants are numerical noise


@dataclass(frozen=True, eq=False)
class Body:
    """A closed mesh printed with one filament."""

    filament_index: int
    vertices: np.ndarray  # (N, 3) float64 in mm
    faces: np.ndarray  # (M, 3) vertex ids, outward winding


def _solid(part: MeshPart) -> Manifold:
    """Load a part into manifold3d.

    Args: part closed mesh.
    Returns: Manifold; raises ReliefError invalid_mesh for open meshes.
    """
    mesh = Mesh64(
        vert_properties=np.array(part.vertices, dtype=np.float64, order="C"),
        tri_verts=np.array(part.faces, dtype=np.uint64, order="C"),
    )
    # manifold3d reports open or inverted meshes by status.
    solid = Manifold(mesh)
    if solid.status() != Error.NoError:
        raise ReliefError("invalid_mesh", f"{part.name} is not a closed solid")
    return solid


def _body(filament_index: int, solid: Manifold) -> Body:
    """Read the mesh back from manifold3d.

    Args: filament_index; solid. Returns: Body.
    """
    mesh = solid.to_mesh64()
    return Body(filament_index, mesh.vert_properties[:, :3], mesh.tri_verts)


def _cut_band(solid: Manifold, band: Band) -> Manifold:
    """The piece of a solid inside one height band.

    Args: solid; band height range. Returns: Manifold, maybe empty.
    """
    if band.z_low > 0:
        solid = solid.trim_by_plane((0.0, 0.0, 1.0), band.z_low)
    # Keep what lies below the upper change.
    if np.isfinite(band.z_high):
        solid = solid.trim_by_plane((0.0, 0.0, -1.0), -band.z_high)
    return solid


def _band_solids(model: VariantModel, plate: PlateModel) -> dict[int, list]:
    """Cut every mesh of a layer variant at the colour changes.

    Args: model layer variant; plate. Returns: filament -> solids.
    """
    solids: dict[int, list] = {}
    for part in plate.parts:
        whole = _solid(part)
        for band in height_bands(model, part.filament_index):
            piece = _cut_band(whole, band)
            # A band above the model leaves nothing behind.
            if piece.volume() > MIN_BODY_MM3:
                solids.setdefault(band.filament_index, []).append(piece)
    return solids


def _merged(filament_index: int, solids: list[Manifold]) -> Body:
    """Unite all pieces of one filament.

    Args: filament_index; solids non-empty list. Returns: Body.
    """
    total = solids[0]
    # A filament can own several bands or parts.
    for solid in solids[1:]:
        total = total + solid
    return _body(filament_index, total)


def colour_bodies(model: VariantModel, plate: PlateModel) -> list[Body]:
    """The bodies of a plate, one per filament, lowest filament first.

    Args: model variant; plate one of its plates. Returns: list of Body.
    """
    if model.variant != "parts":
        solids = _band_solids(model, plate)
        return [_merged(index, solids[index]) for index in sorted(solids)]
    # Parts variant: the meshes are already separated by colour.
    grouped: dict[int, list[MeshPart]] = {}
    for part in plate.parts:
        grouped.setdefault(part.filament_index, []).append(part)
    bodies = []
    for index in sorted(grouped):
        parts = grouped[index]
        # A single part is passed on untouched, without rebuilding its mesh.
        if len(parts) == 1:
            bodies.append(Body(index, parts[0].vertices, parts[0].faces))
        else:
            bodies.append(_merged(index, [_solid(part) for part in parts]))
    return bodies
