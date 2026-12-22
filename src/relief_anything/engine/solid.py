"""Solid modelling with manifold3d: level slabs and the textured skin.

Usage: ``band_stack(masks, tops)`` for the layer variants and
``textured_skin(...)`` for the shading relief. Every operation is a
boolean union or intersection of closed solids.
"""
import numpy as np  # mesh arrays
import shapely  # polygon access
from manifold3d import CrossSection, Manifold, Mesh64, OpType

from relief_anything.engine import settings  # overlap
from relief_anything.engine.texture import TextureGrid
from relief_anything.engine.vectorise import polygons_of

CLIP_MARGIN_MM = 1.0  # the clip prism overshoots the texture
PINCH_ROUNDS = 8  # filling converges quickly


def cross_section(geometry) -> CrossSection:
    """Convert a shapely geometry into a manifold cross section.

    Args:
        geometry: (Multi)Polygon.

    Returns:
        CrossSection; shells run counter clockwise and holes clockwise.
    """
    contours = []  # exterior and interior rings
    for polygon in polygons_of(geometry):
        oriented = shapely.geometry.polygon.orient(polygon)  # CCW shells
        contours.append(np.asarray(oriented.exterior.coords)[:-1])
        for hole in oriented.interiors:  # holes follow their shell
            contours.append(np.asarray(hole.coords)[:-1])
    return CrossSection(contours)  # positive fill rule


def slab(geometry, z_bottom: float, z_top: float) -> Manifold:
    """Extrude a geometry between two heights.

    Args:
        geometry: (Multi)Polygon.
        z_bottom: Lower face.
        z_top: Upper face.

    Returns:
        Manifold.
    """
    section = cross_section(geometry)  # 2D outline
    solid = Manifold.extrude(section, z_top - z_bottom)  # 0..height
    return solid.translate((0.0, 0.0, z_bottom))  # lift into place


def union(solids: list) -> Manifold:
    """Boolean union of several solids.

    Args:
        solids: Manifolds.

    Returns:
        Manifold.
    """
    return Manifold.batch_boolean(solids, OpType.Add)


def band_stack(masks: list, tops: tuple) -> Manifold:
    """Stack slabs: slab k has outline M_k between top(k-1) and top(k).

    Args:
        masks: Nested masks M0..Mn.
        tops: Flat top heights.

    Returns:
        Manifold.
    """
    solids = []  # one slab per band
    bottom = 0.0  # the first slab starts on the bed
    for mask, top in zip(masks, tops, strict=True):
        if not mask.is_empty:  # a level may be absent on this plate
            solids.append(slab(mask, bottom, top))
        bottom = top  # next band starts here
    return union(solids)


def wall_triangles(cells: np.ndarray, ids: np.ndarray, count: int) -> list:
    """Vertical triangles on the border of the selected cells.

    Args:
        cells: (ny, nx) bool.
        ids: (ny+1, nx+1) vertex ids.
        count: Offset of the bottom vertex copies.

    Returns:
        List of (N, 3) arrays.
    """
    padded = np.pad(cells, 1, constant_values=False)  # outside is empty
    corner = {"a": ids[:-1, :-1], "b": ids[:-1, 1:],
              "c": ids[1:, 1:], "d": ids[1:, :-1]}  # per cell
    neighbours = {("a", "b"): padded[:-2, 1:-1],  # -y neighbour
                  ("b", "c"): padded[1:-1, 2:],  # +x neighbour
                  ("c", "d"): padded[2:, 1:-1],  # +y neighbour
                  ("d", "a"): padded[1:-1, :-2]}  # -x neighbour
    walls = []  # triangle blocks
    for (first, second), neighbour in neighbours.items():
        edge = cells & ~neighbour  # border edge of a selected cell
        start, end = corner[first][edge], corner[second][edge]
        walls.append(np.stack([start, start + count, end + count], 1))
        walls.append(np.stack([start, end + count, end], 1))
    return walls


def fill_pinch_points(cells: np.ndarray) -> np.ndarray:
    """Add cells so no two selected cells touch only at a corner.

    Args:
        cells: (ny, nx) bool.

    Returns:
        Bool array without diagonal contacts.
    """
    cells = cells.copy()  # keep the caller's array
    for _ in range(PINCH_ROUNDS):
        low_left, up_right = cells[:-1, :-1], cells[1:, 1:]  # diagonal
        up_left, low_right = cells[1:, :-1], cells[:-1, 1:]  # other one
        diagonal = low_left & up_right & ~up_left & ~low_right
        anti = up_left & low_right & ~low_left & ~up_right
        if not (diagonal.any() or anti.any()):  # no pinch left
            break
        cells[1:, :-1] |= diagonal  # fill the empty corners
        cells[:-1, 1:] |= diagonal
        cells[:-1, :-1] |= anti  # for both directions
        cells[1:, 1:] |= anti
    return cells


def heightfield_mesh(grid: TextureGrid, top_z: np.ndarray,
                     cells: np.ndarray, z_bottom: float) -> Mesh64:
    """Closed solid under a height grid, limited to the given cells.

    Args:
        grid: Texture grid (pitch and offset).
        top_z: (ny+1, nx+1) absolute heights.
        cells: (ny, nx) bool.
        z_bottom: Flat bottom.

    Returns:
        Mesh64.
    """
    rows_cells, cols_cells = cells.shape  # cell counts
    ids = np.arange((rows_cells + 1) * (cols_cells + 1)).reshape(
        rows_cells + 1, cols_cells + 1)  # vertex numbering
    count = ids.size  # the bottom copy of a vertex is id + count
    a, b = ids[:-1, :-1][cells], ids[:-1, 1:][cells]  # corners
    c, d = ids[1:, 1:][cells], ids[1:, :-1][cells]  # counter clockwise
    triangles = [np.stack([a, b, c], 1), np.stack([a, c, d], 1),  # top
                 np.stack([a + count, c + count, b + count], 1),  # bottom
                 np.stack([a + count, d + count, c + count], 1)]
    triangles += wall_triangles(cells, ids, count)  # jagged border
    faces = np.concatenate(triangles)  # all of them
    used, inverse = np.unique(faces, return_inverse=True)  # compact ids
    faces = inverse.reshape(-1, 3).astype(np.uint64)  # renumbered
    row, col = np.divmod(used % count, cols_cells + 1)  # grid position
    height = np.where(used < count, top_z[row, col], z_bottom)
    vertices = np.column_stack([
        col * grid.pitch_mm + grid.offset[0],
        row * grid.pitch_mm + grid.offset[1], height])  # model space
    return Mesh64(vertices.astype(np.float64), faces)


def textured_skin(top_mask, flat_top: float,
                  grid: TextureGrid) -> Manifold:
    """Texture above the flat top colour, clipped to its outline.

    Args:
        top_mask: Geometry of the top level.
        flat_top: Height of the flat top.
        grid: Texture grid.

    Returns:
        Manifold that dips into the flat slab (no coplanar faces).
    """
    cells = fill_pinch_points(grid.cells)  # manifold safe selection
    bottom = flat_top - settings.TEXTURE_OVERLAP_MM  # inside the slab
    mesh = heightfield_mesh(grid, flat_top + grid.heights, cells, bottom)
    peak = flat_top + float(grid.heights.max()) + CLIP_MARGIN_MM
    clip = slab(top_mask, bottom - CLIP_MARGIN_MM, peak)  # prism
    return Manifold(mesh) ^ clip  # only above the top colour
