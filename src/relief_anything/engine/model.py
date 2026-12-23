"""Turn the 2D maps of one plate into its printable meshes.

Usage: ``build_plate(task) -> PlateModel``. Layer variants give one body;
``parts`` gives one body per filament that shares its walls with its
neighbours.
"""
from dataclasses import dataclass  # task container

import numpy as np  # level maps
from manifold3d import Manifold  # solids

from relief_anything.contracts import MeshPart, PlateModel, ReliefError
from relief_anything.engine import settings  # texture minimum
from relief_anything.engine.levels import HeightPlan
from relief_anything.engine.meshfix import finished_mesh, solid_arrays

# cores and caps
from relief_anything.engine.parallel import limit_threads, thread_map
from relief_anything.engine.plate import PlateMaps
from relief_anything.engine.solid import band_stack, slab, textured_skin, union
from relief_anything.engine.texture import (
    TextureGrid,
    shading_height_map,
    texture_grid,
)

# label maps to polygons
from relief_anything.engine.vectorise import level_masks

LAYER_PART_NAME = "relief"  # the single body of a layer variant


@dataclass(frozen=True, eq=False)
class GeometryTask:
    """Input of the geometry stage of one plate; picklable."""

    maps: PlateMaps  # 2D description
    plan: HeightPlan  # heights and filaments
    variant: str  # "two", "swap" or "parts"
    texture_mm: float  # height of the shading relief, 0 = flat
    workers: int = 1  # cores for this plate


def level_map(maps: PlateMaps, plan: HeightPlan) -> np.ndarray:
    """Height level of every pixel.

    Args:
        maps: Plate maps.
        plan: Height plan.

    Returns:
        Uint8 level map.
    """
    levels = plan.level_of_class[maps.classes]  # class -> level
    if plan.engraved_level is not None:  # recess inside the top colour
        levels[maps.engraved] = plan.engraved_level
    return levels


def shaded_area(maps: PlateMaps, levels: np.ndarray,
                plan: HeightPlan) -> tuple:
    """Pixels that carry the texture and their relative height.

    Args:
        maps: Plate maps.
        levels: Level map.
        plan: Height plan.

    Returns:
        (height map 0..1, or None for an even colour; bool area).
    """
    area = maps.textured & (levels == plan.top_level)  # top only
    return shading_height_map(maps.lightness, area), area


def skin_grid(task: GeometryTask, levels: np.ndarray,
              origin: np.ndarray) -> TextureGrid | None:
    """Height field of the texture, if the top colour is shaded.

    Args:
        task: Geometry task.
        levels: Level map.
        origin: Model origin in image millimetres.

    Returns:
        TextureGrid or None.
    """
    if task.texture_mm <= settings.TEXTURE_MIN_MM:  # switched off
        return None
    maps = task.maps  # 2D description
    height_map, area = shaded_area(maps, levels, task.plan)
    if height_map is None:  # evenly coloured: stays flat
        return None
    return texture_grid(height_map, area, maps.px_mm, maps.long_side_mm,
                        origin, task.texture_mm)


def part_solids(masks: list, regions: list, plan: HeightPlan,
                skin: Manifold | None) -> list:
    """One solid per filament: base plate plus one column per colour.

    Args:
        masks: Nested masks.
        regions: Disjoint level regions.
        plan: Height plan.
        skin: Texture solid of the top colour, or None.

    Returns:
        List of (filament index, Manifold) in print order.
    """
    base_top = plan.tops[0]  # all columns stand on the base plate
    columns: dict = {plan.filament_of_level[0]: [
        slab(masks[0], 0.0, base_top)]}  # the whole base plate
    for level in range(1, len(plan.tops)):  # one column per level
        region = regions[level]  # own area of this level
        if not region.is_empty:  # level may be absent on this plate
            columns.setdefault(plan.filament_of_level[level], []).append(
                slab(region, base_top, plan.tops[level]))
    if skin is not None:  # texture belongs to the top colour
        columns.setdefault(plan.filament_of_level[-1], []).append(skin)
    return [(filament, union(pieces))
            for filament, pieces in sorted(columns.items())]


def plate_solids(task: GeometryTask) -> list:
    """All boolean solids of one plate.

    Args:
        task: Geometry task.

    Returns:
        List of (filament index, Manifold).
    """
    plan = task.plan  # heights
    levels = level_map(task.maps, plan)  # pixel heights
    masks, regions, origin = level_masks(
        levels, task.maps.outline, task.maps.px_mm, len(plan.tops),
        task.workers)  # nested vector masks
    grid = skin_grid(task, levels, origin)  # shading relief
    top_mask = masks[plan.top_level]  # outline of the top colour
    skin = (textured_skin(top_mask, plan.tops[-1], grid)
            if grid is not None and not top_mask.is_empty else None)
    if task.variant == "parts":  # one body per colour
        return part_solids(masks, regions, plan, skin)
    stack = band_stack(masks, plan.tops)  # flat bands
    return [(0, stack if skin is None else union([stack, skin]))]


def finish_arrays(arrays: tuple) -> tuple:
    """Clean one mesh of a plate.

    Args:
        arrays: (vertices, faces, flat heights).

    Returns:
        (vertices, faces).
    """
    return finished_mesh(*arrays)


def build_plate(task: GeometryTask) -> PlateModel:
    """Model one size.

    Args:
        task: Geometry task.

    Returns:
        PlateModel whose parts start at x = y = z = 0.
    """
    limit_threads(task.workers)  # no oversubscription
    solids = plate_solids(task)  # boolean results
    planes = (0.0, *task.plan.tops)  # the flat surfaces of the model
    arrays = [(*solid_arrays(solid), planes) for _, solid in solids]
    meshes = thread_map(finish_arrays, arrays, task.workers)  # cleanup
    parts = []  # finished parts
    for (filament, _), (vertices, faces) in zip(solids, meshes, strict=True):
        if not len(faces):  # nothing of this colour survived
            continue
        name = (f"colour_{filament + 1}" if task.variant == "parts"
                else LAYER_PART_NAME)
        parts.append(MeshPart(name, filament, vertices, faces))
    if not parts:  # cannot happen with a non-empty outline
        raise ReliefError("empty_motif", "no geometry")
    low = np.min([part.vertices.min(axis=0) for part in parts], axis=0)
    high = np.max([part.vertices.max(axis=0) for part in parts], axis=0)
    size = tuple(float(value) for value in high - low)  # x, y, z in mm
    return PlateModel(f"{task.maps.long_side_mm:g} mm", size, tuple(parts))
