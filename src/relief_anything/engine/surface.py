"""Height picture of one plate for the live 3D view, without meshes.

Usage: ``preview_surface(path, request, variant, max_px)``. The 2D stage
and the height plan are those of the build, at a reduced resolution.
"""
import cv2  # nearest neighbour reduction
import numpy as np  # level and shading maps

from relief_anything.contracts import (
    ReliefError,
    ReliefRequest,
    SurfacePreview,
)
from relief_anything.engine import settings  # resolutions
from relief_anything.engine.levels import HeightPlan
from relief_anything.engine.model import level_map, shaded_area

# the same cached 2D stage as the PNG preview
from relief_anything.engine.plate import PlateMaps
from relief_anything.engine.preview import (
    plate_window,
    prepare_job,
    reduced_maps,
)
from relief_anything.engine.texture import texture_heights

# the same plan and notes as the build
from relief_anything.engine.variant import (
    collect_notes,
    colour_dropped,
    shared_plan,
)

OUTSIDE = 255  # level id of pixels beside the plate
MIN_MAX_PX = 16  # smaller pictures show nothing


def shading_picture(maps: PlateMaps, levels: np.ndarray, plan: HeightPlan,
                    texture_mm: float) -> np.ndarray:
    """Texture of the top colour as shares of the wanted height.

    Args:
        maps: Plate maps.
        levels: Level map.
        plan: Height plan.
        texture_mm: Largest extra height, 0 = flat.

    Returns:
        Uint8 array, 255 = ``texture_mm`` above the flat top.
    """
    flat = np.zeros(levels.shape, np.uint8)  # default: no relief
    if texture_mm <= settings.TEXTURE_MIN_MM:  # switched off
        return flat
    height_map, area = shaded_area(maps, levels, plan)  # as in the build
    if height_map is None:  # evenly coloured
        return flat
    extra = texture_heights(height_map, area, maps.px_mm, texture_mm)
    shares = np.rint(extra / texture_mm * 255.0)  # 8 bit steps
    return np.where(area, np.clip(shares, 0, 255), 0).astype(np.uint8)


def reduced(picture: np.ndarray, max_px: int) -> np.ndarray:
    """Shrink a level or shading map without mixing its values.

    Args:
        picture: Uint8 map.
        max_px: Limit of the long side.

    Returns:
        Map of at most that size.
    """
    scale = max_px / max(picture.shape)  # only ever shrink
    if scale >= 1:  # already small enough
        return picture
    size = (max(1, round(picture.shape[1] * scale)),
            max(1, round(picture.shape[0] * scale)))  # width, height
    # level ids must stay ids, so no averaging
    return cv2.resize(picture, size, interpolation=cv2.INTER_NEAREST_EXACT)


def preview_surface(path, request: ReliefRequest, variant: str,
                    max_px: int = 500) -> SurfacePreview:
    """Heights and colours of the first size of one variant.

    Args:
        path: Upload location.
        request: Build request.
        variant: ``two``, ``swap`` or ``parts``.
        max_px: Limit of the picture's long side.

    Returns:
        SurfacePreview cropped to the plate.
    """
    if not MIN_MAX_PX <= max_px <= settings.PREVIEW_MAX_PX:  # web input
        raise ReliefError("invalid_request", "max_px out of range")
    job = prepare_job(path, request, variant)  # validates the request
    detail = max(max_px, settings.SURFACE_CLASSIFY_PX)  # keeps fine strokes
    # all sizes, because the build's plan covers the colours of all of them
    plates = [reduced_maps(job, request, size, detail)
              for size in request.long_sides_mm]
    used, plan = shared_plan(job.scheme, plates, request, variant)
    maps = plates[0]  # the picture shows the first size
    levels = level_map(maps, plan)  # heights of the build
    shading = shading_picture(maps, levels, plan, request.texture_mm)
    window = plate_window(maps.outline)  # crop to the plate
    levels = np.where(maps.outline, levels, OUTSIDE).astype(np.uint8)[window]
    rows, cols = levels.shape  # plate extent in working pixels
    dropped = colour_dropped(job.scheme, used, request.palette)
    return SurfacePreview(
        reduced(levels, max_px), reduced(shading[window], max_px), plan.tops,
        plan.filament_of_level,
        tuple(filament.hex for filament in plan.filaments),
        (cols * maps.px_mm, rows * maps.px_mm),
        collect_notes(job.scheme.notes, plates, dropped))
