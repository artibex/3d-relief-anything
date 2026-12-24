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
    parts = polygons_of(shapely.geometrycollections(valid))  # disjoint
    return shapely.multipolygons(parts) if parts else Polygon()


def polygons_of(geometry) -> list:
    """Area parts of any geometry (lines and points are dropped).

    Args:
        geometry: Shapely geometry.

    Returns:
        List of polygons.
    """
    return [part for part in shapely.get_parts(shapely.get_parts(geometry))
            if part.geom_type == "Polygon" and not part.is_empty]


def noded_faces(masks: list) -> tuple:
    """Cut the plate along all mask borders at once.

    Args:
        masks: Raw masks M0..Mn; M0 is the plate.

    Returns:
        (faces, level per face, one point inside every face). The level
        is the highest mask that contains the face, -1 outside the plate.
    """
    borders = [mask.boundary for mask in masks if not mask.is_empty]
    faces = shapely.get_parts(shapely.polygonize(
        [shapely.union_all(borders)]))  # union nodes all crossings
    probes = shapely.point_on_surface(faces)  # one per face
    xy = shapely.get_coordinates(probes)  # for the containment test
    level = np.full(len(faces), -1)  # outside until proven inside
    inside = []  # containment per mask
    for mask in masks:  # many probes per mask: prepare it
        shapely.prepare(mask)
        inside.append(shapely.contains_xy(mask, xy[:, 0], xy[:, 1]))
    for number, hits in enumerate(inside):  # highest mask wins
        level[hits] = number
    level[~inside[0]] = -1  # nothing outside the plate
    return faces, level, probes


def is_sliver(part) -> bool:
    """True if a region part is too small or too thin to print.

    Args:
        part: Polygon.

    Returns:
        bool.
    """
    if part.area < settings.MIN_REGION_AREA_MM2:  # a speck
        return True
    radius = settings.SLIVER_RADIUS_MM  # half of the thinnest width
    if part.area > radius * part.length:  # surely holds such a disc
        return False
    return part.buffer(-radius).is_empty


def dissolve(pieces) -> object:
    """Union of polygons that share exactly noded borders.

    Args:
        pieces: Polygons of a valid coverage.

    Returns:
        Geometry, empty when there is no piece.
    """
    return shapely.coverage_union_all(pieces) if len(pieces) else Polygon()


def clean_regions(masks: list) -> list:
    """Disjoint, sliver free level regions of the raw nested masks.

    Args:
        masks: Raw masks M0..Mn.

    Returns:
        Regions R0..Rn of one valid coverage (shared borders have the
        same vertices on both sides). A removed sliver falls to the
        band below.
    """
    faces, level, probes = noded_faces(masks)  # one noding for all
    regions = [Polygon()] * len(masks)  # filled from the top down
    for number in range(len(masks) - 1, 0, -1):  # Mn ... M1
        chosen = np.flatnonzero(level == number)  # faces of this band
        parts = polygons_of(dissolve(faces[chosen]))  # connected areas
        bad = [part for part in parts if is_sliver(part)]
        if bad:  # their faces drop one level
            tree = shapely.STRtree(probes[chosen])  # which faces?
            found = tree.query(np.array(bad), predicate="contains")[1]
            level[chosen[found]] = number - 1
        kept = [part for part in parts if not is_sliver(part)]
        regions[number] = (shapely.multipolygons(kept) if kept
                           else Polygon())  # parts stay disjoint
    regions[0] = dissolve(faces[level == 0])  # the base keeps the rest
    return regions


def simplify_bands(regions: list) -> list:
    """Simplify all borders without breaking shared edges.

    Args:
        regions: Regions R0..Rn of a valid coverage.

    Returns:
        Simplified regions that still share their borders exactly.
    """
    regions = list(regions)  # keep the caller's list
    present = [index for index, r in enumerate(regions) if not r.is_empty]
    simple = shapely.coverage_simplify(
        [regions[index] for index in present], settings.SIMPLIFY_MM)
    for index, region in zip(present, simple, strict=True):
        regions[index] = region  # same order as before
    return regions


def nest_regions(regions: list) -> list:
    """Rebuild the nested masks from the disjoint regions.

    Args:
        regions: R0..Rn of a valid coverage.

    Returns:
        Masks M_k = union of R_j for j >= k.
    """
    nested = list(regions)  # union from the top downwards
    for level in range(len(regions) - 2, -1, -1):
        nested[level] = dissolve(  # shared borders disappear
            polygons_of(nested[level + 1]) + polygons_of(regions[level]))
    return nested


def level_masks(levels: np.ndarray, outline: np.ndarray, px_mm: float,
                count: int, workers: int = 1) -> tuple:
    """Complete vector pipeline from the level map to nested masks.

    Args:
        levels: Level per pixel.
        outline: Material of the plate.
        px_mm: Pixel pitch.
        count: Number of levels.
        workers: Cores that may be used.

    Returns:
        (nested masks M0..M(count-1), disjoint regions R0..R(count-1),
        origin in image millimetres). Both start at (0, 0).
    """
    bools = [outline] + [(levels >= level) & outline
                         for level in range(1, count)]  # nested pixels
    raw = thread_map(lambda mask: mask_to_geometry(mask, px_mm), bools,
                     workers)  # contours per level
    regions = simplify_bands(clean_regions(raw))  # printable
    origin = np.array(shapely.total_bounds(regions)[:2])  # lower left
    regions = [shapely.transform(region, lambda xy: xy - origin)
               for region in regions]  # model starts at zero
    nested = nest_regions(regions)  # before snapping: still noded
    snapped = [[shapely.set_precision(item, SNAP_GRID_MM) for item in group]
               for group in (nested, regions)]  # no tiny edges
    return snapped[0], snapped[1], origin
