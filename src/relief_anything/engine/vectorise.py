"""Vector geometry: smooth contours, nested level masks, simplification.

Usage: ``level_masks(levels, outline, px_mm, count)`` returns shapely
geometries M0..Mn (pixels with level >= k) that are nested and share
their edges exactly. Coordinates are millimetres, +y is the image top.
"""
import cv2  # blur before marching squares
import numpy as np  # ring maths
import shapely  # vector geometry
from shapely.geometry import Polygon
from skimage import measure  # marching squares

from relief_anything.engine import settings  # tolerances
from relief_anything.engine.parallel import thread_map

CONTOUR_LEVEL = 0.5  # iso level of the blurred 0/1 mask
SNAP_GRID_MM = 5e-4  # polygon vertices snap to half a micrometre
NOISE_AREA_MM2 = 1e-5  # smaller difference remnants are float noise


def smooth_field(mask: np.ndarray) -> np.ndarray:
    """Blur a mask and add an empty frame so all contours close.

    Args:
        mask: Bool mask.

    Returns:
        Float32 field, one pixel larger on every side.
    """
    field = cv2.GaussianBlur(mask.astype(np.float32), (0, 0),
                             settings.SMOOTH_SIGMA_PX)
    return np.pad(field, 1, mode="constant", constant_values=0.0)


def find_rings(mask: np.ndarray, px_mm: float) -> list:
    """Closed contour rings of a mask in millimetres.

    Args:
        mask: Bool mask.
        px_mm: Pixel pitch.

    Returns:
        List of (N, 2) arrays.
    """
    rows = mask.shape[0]  # for the y flip
    rings = []  # result
    for contour in measure.find_contours(smooth_field(mask), CONTOUR_LEVEL):
        if len(contour) < 4:  # too short for a polygon
            continue
        x_mm = (contour[:, 1] - 1 + 0.5) * px_mm  # column -> x
        y_mm = (rows - (contour[:, 0] - 1 + 0.5)) * px_mm  # row -> y
        ring = np.column_stack([x_mm, y_mm])  # coordinates
        if not np.allclose(ring[0], ring[-1]):  # force it closed
            ring = np.vstack([ring, ring[:1]])
        rings.append(ring)
    return rings


def rings_to_polygons(rings: list) -> list:
    """Combine rings into polygons with holes (even-odd nesting).

    Args:
        rings: Closed (N, 2) arrays.

    Returns:
        Shapely polygons.
    """
    shells, holes = [], []  # split by orientation
    for ring in rings:
        x, y = ring[:, 0], ring[:, 1]  # for the signed area
        area = 0.5 * np.sum(x[:-1] * y[1:] - x[1:] * y[:-1])
        (shells if area < 0 else holes).append(ring)  # clockwise = shell
    shell_polys = [Polygon(ring) for ring in shells]  # without holes yet
    areas = np.array([polygon.area for polygon in shell_polys])
    tree = shapely.STRtree(shell_polys)  # to find the parents
    hole_lists = [[] for _ in shells]  # holes per shell
    for ring in holes:
        point = shapely.points(ring[0])  # one vertex decides
        near = tree.query(point, predicate="within")  # enclosing shells
        if len(near):  # the smallest one owns the hole
            hole_lists[near[np.argmin(areas[near])]].append(ring)
    return [Polygon(shell, inner)
            for shell, inner in zip(shells, hole_lists, strict=True)]


def mask_to_geometry(mask: np.ndarray, px_mm: float):
    """Vectorise one mask.

    Args:
        mask: Bool mask.
        px_mm: Pixel pitch.

    Returns:
        (Multi)Polygon in millimetres.
    """
    polygons = rings_to_polygons(find_rings(mask, px_mm))  # nested
    valid = [p if p.is_valid else p.buffer(0) for p in polygons]
    return shapely.union_all(valid) if valid else Polygon()


def polygons_of(geometry) -> list:
    """Area parts of any geometry (lines and points are dropped).

    Args:
        geometry: Shapely geometry.

    Returns:
        List of polygons.
    """
    return [part for part in shapely.get_parts(shapely.get_parts(geometry))
            if part.geom_type == "Polygon" and not part.is_empty]


def open_region(region, min_area_mm2: float):
    """Keep only parts that are neither slivers nor specks.

    Args:
        region: Geometry.
        min_area_mm2: Smallest area.

    Returns:
        Union of the kept parts with unchanged vertices, so borders
        shared with other masks stay identical.
    """
    kept = [part for part in polygons_of(region)
            if part.area >= min_area_mm2
            and not part.buffer(-settings.SLIVER_RADIUS_MM).is_empty]
    return shapely.union_all(kept) if kept else Polygon()


def clean_nested_masks(masks: list) -> list:
    """Make nested masks sliver free, from the top band down.

    Args:
        masks: Raw masks M0..Mn.

    Returns:
        Cleaned nested masks; a removed sliver falls to the band below.
    """
    cleaned = list(masks)  # M0 stays as it is
    upper = Polygon()  # nothing above the top
    for level in range(len(masks) - 1, 0, -1):  # Mn ... M1
        clipped = masks[level].intersection(masks[0])  # inside the plate
        region = clipped.difference(upper)  # this band only
        region = open_region(region, settings.MIN_REGION_AREA_MM2)
        upper = shapely.union_all([upper, region])  # nest again
        cleaned[level] = upper
    return cleaned


def simplify_nested(masks: list) -> list:
    """Simplify all borders without breaking shared edges.

    Args:
        masks: Nested masks M0..Mn.

    Returns:
        Simplified nested masks.
    """
    regions = [masks[k] if k == len(masks) - 1
               else masks[k].difference(masks[k + 1])
               for k in range(len(masks))]  # disjoint bands
    present = [index for index, r in enumerate(regions) if not r.is_empty]
    simple = shapely.coverage_simplify(
        [regions[index] for index in present], settings.SIMPLIFY_MM)
    for index, region in zip(present, simple, strict=True):
        regions[index] = region  # same order as before
    nested = list(regions)  # union from the top downwards
    for level in range(len(masks) - 2, -1, -1):
        nested[level] = shapely.union_all([nested[level + 1], regions[level]])
    return nested


def level_masks(levels: np.ndarray, outline: np.ndarray, px_mm: float,
                count: int, workers: int = 1) -> list:
    """Complete vector pipeline from the level map to nested masks.

    Args:
        levels: Level per pixel.
        outline: Material of the plate.
        px_mm: Pixel pitch.
        count: Number of levels.
        workers: Cores that may be used.

    Returns:
        (geometries M0..M(count-1) shifted so that M0 starts at (0, 0),
        that origin in image millimetres).
    """
    bools = [outline] + [(levels >= level) & outline
                         for level in range(1, count)]  # nested pixels
    raw = thread_map(lambda mask: mask_to_geometry(mask, px_mm), bools,
                     workers)  # contours per level
    masks = simplify_nested(clean_nested_masks(raw))  # printable borders
    origin = np.array(masks[0].bounds[:2])  # lower left corner
    shifted = [shapely.transform(mask, lambda xy: xy - origin)
               for mask in masks]  # model starts at zero
    snapped = [shapely.set_precision(mask, SNAP_GRID_MM) for mask in shifted]
    return snapped, origin


def drop_noise(region):
    """Remove float noise remnants of a boolean difference.

    Args:
        region: Geometry.

    Returns:
        Geometry without microscopic parts.
    """
    parts = [part for part in polygons_of(region)
             if part.area >= NOISE_AREA_MM2]  # real parts only
    return shapely.union_all(parts) if parts else Polygon()
