"""Turn a boolean result into a clean, STL safe triangle mesh.

Usage: ``finished_mesh(vertices, faces) -> (vertices, faces)``. Ported
from the reference generator: simplify, weld, remove collinear slivers,
collapse tiny edges, pull touching columns apart and snap to float32,
so the mesh stays watertight for readers that merge by position.
"""
import numpy as np  # array maths
from manifold3d import Manifold, Mesh64  # simplify and re-validation
from scipy.sparse import coo_matrix  # vertex clusters
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree  # neighbour search

SIMPLIFY_MM = 0.005  # manifold edge collapse tolerance (5 um)
WELD_STEPS_MM = (1e-4, 5e-5, 2e-5, 1e-5)  # tried in this order
HEIGHT_TOLERANCE_MM = 2e-5  # flatter triangles are slivers
MAX_PASSES = 30  # sliver cleanup rounds
FLOAT32_ROUNDS = 4  # snap and cleanup rounds for the STL mesh
TOUCH_GAP_MM = 2e-3  # touching columns are pulled apart by 2 um
SHORT_EDGE_MM = 1e-4  # shorter edges are collapsed
COLLAPSE_PASSES = 10  # rounds of independent edge collapses


def directed_keys(faces: np.ndarray, count: int) -> np.ndarray:
    """One integer per directed edge (all first edges first).

    Args:
        faces: (M, 3) vertex ids.
        count: Vertex count.

    Returns:
        (3M,) int64 keys.
    """
    return np.concatenate([
        faces[:, i].astype(np.int64) * count + faces[:, (i + 1) % 3]
        for i in range(3)])


def sliver_info(vertices: np.ndarray, faces: np.ndarray) -> tuple:
    """Find slivers and their longest edge.

    Args:
        vertices: (N, 3).
        faces: (M, 3).

    Returns:
        (sliver face ids, longest edge slot 0..2 of each).
    """
    tri = vertices[faces]  # (M, 3, 3)
    edges = np.stack([tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 1],
                      tri[:, 0] - tri[:, 2]], axis=1)  # v_i -> v_i+1
    lengths = np.linalg.norm(edges, axis=2)  # (M, 3)
    slot = lengths.argmax(axis=1)  # longest edge per face
    longest = lengths.max(axis=1)  # and its length
    area2 = np.linalg.norm(np.cross(edges[:, 0], -edges[:, 2]), axis=1)
    height = area2 / np.maximum(longest, 1e-30)  # height over that edge
    bad = np.flatnonzero(height < HEIGHT_TOLERANCE_MM)  # slivers
    return bad, slot[bad]


def pick_operations(faces: np.ndarray, bad: np.ndarray, slot: np.ndarray,
                    count: int) -> list:
    """Choose sliver and neighbour pairs that do not touch each other.

    Args:
        faces: (M, 3).
        bad: Sliver ids.
        slot: Longest edge slots.
        count: Vertex count.

    Returns:
        List of (sliver, neighbour, a, c, b, d).
    """
    involved = np.zeros(count, bool)  # corners of any sliver
    involved[faces[bad].ravel()] = True
    corner = involved[faces]  # OR of columns beats any(axis=1)
    local = np.flatnonzero(corner[:, 0] | corner[:, 1] | corner[:, 2])
    keys = directed_keys(faces[local], count)  # edge -> face lookup
    owners = np.tile(local, 3)  # face of each edge
    order = np.argsort(keys)  # sort once, search many times
    keys, owners = keys[order], owners[order]
    first = faces[bad, slot]  # a
    second = faces[bad, (slot + 1) % 3]  # c
    apex = faces[bad, (slot + 2) % 3]  # b on the long edge
    wanted = second.astype(np.int64) * count + first  # c -> a
    position = np.minimum(np.searchsorted(keys, wanted), len(keys) - 1)
    found = keys[position] == wanted  # neighbour across the long edge
    neighbour = owners[position]
    is_sliver = np.zeros(len(faces), bool)
    is_sliver[bad] = True  # slivers are never split themselves
    busy = np.zeros(count, bool)  # vertices used in this round
    chosen = []  # accepted operations
    for i in np.flatnonzero(found & ~is_sliver[neighbour]):
        corners = faces[neighbour[i]]  # neighbour (c, a, d)
        third = corners[(corners != first[i]) & (corners != second[i])][0]
        used = [first[i], second[i], apex[i], third]
        if busy[used].any() or has_edge(keys, apex[i], third, count):
            continue  # overlaps another one or would duplicate an edge
        busy[used] = True  # reserve the patch
        chosen.append((bad[i], neighbour[i], first[i], second[i],
                       apex[i], third))
    return chosen


def has_edge(keys: np.ndarray, start: int, end: int, count: int) -> bool:
    """True if an edge between two vertices exists in either direction.

    Args:
        keys: Sorted directed edge keys.
        start: Vertex id.
        end: Vertex id.
        count: Vertex count.

    Returns:
        bool.
    """
    for key in (int(start) * count + int(end), int(end) * count + int(start)):
        position = min(np.searchsorted(keys, key), len(keys) - 1)
        if keys[position] == key:  # found in this direction
            return True
    return False


def clean_slivers(vertices: np.ndarray, faces: np.ndarray) -> tuple:
    """Split triangles across collinear slivers until none is left.

    Args:
        vertices: (N, 3).
        faces: (M, 3).

    Returns:
        (faces, number of remaining slivers).
    """
    bad, slot = sliver_info(vertices, faces)  # one full scan
    for _ in range(MAX_PASSES):
        if not len(bad):  # done
            return faces, 0
        chosen = pick_operations(faces, bad, slot, len(vertices))
        if not chosen:  # no safe operation left
            break
        ops = np.array(chosen, dtype=np.int64)  # s, n, a, c, b, d
        keep = np.ones(len(faces), bool)  # old faces to remove
        keep[ops[:, 0]] = False
        keep[ops[:, 1]] = False
        added = np.concatenate([ops[:, [3, 4, 5]],
                                ops[:, [4, 2, 5]]])  # (c,b,d), (b,a,d)
        open_mask = keep[bad]  # slivers not handled in this round
        survivors = (np.cumsum(keep) - 1)[bad[open_mask]]  # new ids
        kept = int(keep.sum())  # new faces are appended after these
        faces = np.concatenate([faces[keep], added])
        fresh, fresh_slot = sliver_info(vertices, added)  # only new ones
        bad = np.concatenate([survivors, fresh + kept])
        slot = np.concatenate([slot[open_mask], fresh_slot])
    return faces, len(bad)


def is_closed(faces: np.ndarray, count: int) -> bool:
    """True if every directed edge has exactly one opposite partner.

    Args:
        faces: (M, 3).
        count: Vertex count.

    Returns:
        bool.
    """
    forward = np.sort(directed_keys(faces, count))  # as they are
    if (forward[1:] == forward[:-1]).any():  # edge used twice
        return False
    backward = np.sort(directed_keys(faces[:, ::-1], count))  # reversed
    return bool(np.array_equal(forward, backward))


def compact(vertices: np.ndarray, faces: np.ndarray) -> tuple:
    """Drop unused vertices and renumber the faces.

    Args:
        vertices: (N, 3).
        faces: (M, 3).

    Returns:
        (vertices, faces).
    """
    used = np.zeros(len(vertices), bool)  # which ids survive
    used[faces.ravel()] = True
    renumber = np.cumsum(used) - 1  # old id -> new id
    return vertices[used], renumber[faces]


def drop_collapsed(faces: np.ndarray) -> np.ndarray:
    """Remove faces that use a vertex twice.

    Args:
        faces: (M, 3).

    Returns:
        Remaining faces.
    """
    keep = ((faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2])
            & (faces[:, 2] != faces[:, 0]))  # three different corners
    return faces[keep]


def weld(vertices: np.ndarray, faces: np.ndarray) -> tuple:
    """Merge near vertices with the largest tolerance that stays clean.

    Args:
        vertices: (N, 3).
        faces: (M, 3).

    Returns:
        (vertices, faces); unchanged if every tolerance would break.
    """
    count = len(vertices)  # vertex count
    tree = cKDTree(vertices)  # reused for every tolerance
    for tolerance in WELD_STEPS_MM:  # biggest first
        pairs = tree.query_pairs(tolerance, output_type="ndarray")
        if not len(pairs):  # nothing to merge
            return vertices, faces
        graph = coo_matrix(
            (np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])),
            shape=(count, count))  # close vertex graph
        clusters, label = connected_components(graph, directed=False)
        first = np.full(clusters, count, np.int64)  # representative
        np.minimum.at(first, label, np.arange(count))
        welded = drop_collapsed(first[label][faces])
        if is_closed(welded, count):  # no new defect
            return compact(vertices, welded)
    return vertices, faces


def incident_faces(faces: np.ndarray, wanted: np.ndarray) -> dict:
    """Faces around each of the wanted vertices.

    Args:
        faces: (M, 3).
        wanted: Vertex ids.

    Returns:
        Dict vertex id -> list of face ids.
    """
    table = {int(vertex): [] for vertex in wanted}  # to be filled
    member = np.isin(faces, wanted)  # which corners are wanted
    for face, corner in zip(*np.nonzero(member), strict=True):
        table[int(faces[face, corner])].append(int(face))
    return table


def collapsible_edges(vertices: np.ndarray, faces: np.ndarray) -> list:
    """Short edges that can be collapsed without breaking the mesh.

    Args:
        vertices: (N, 3).
        faces: (M, 3).

    Returns:
        List of (keep, drop) ids that satisfy the link condition and do
        not touch each other.
    """
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]],
                            faces[:, [2, 0]]])  # all directed edges
    edges = edges[edges[:, 0] < edges[:, 1]]  # each once
    length = np.linalg.norm(
        vertices[edges[:, 0]] - vertices[edges[:, 1]], axis=1)
    short = edges[length < SHORT_EDGE_MM]  # candidates
    if not len(short):  # common case
        return []
    table = incident_faces(faces, np.unique(short))  # fans
    busy, chosen = set(), []  # reserved vertices
    for keep, drop in short.tolist():
        fan_keep = set(faces[table[keep]].ravel().tolist())  # neighbours
        fan_drop = set(faces[table[drop]].ravel().tolist())
        shared = set(table[keep]) & set(table[drop])  # faces on the edge
        common = (fan_keep & fan_drop) - {keep, drop}
        around = fan_keep | fan_drop  # the local patch
        if len(shared) == 2 and len(common) == 2 and not busy & around:
            busy |= around  # one collapse per patch and round
            chosen.append((keep, drop))
    return chosen


def collapse_short_edges(vertices: np.ndarray, faces: np.ndarray) -> tuple:
    """Collapse edges below the limit, one safe edge at a time.

    Args:
        vertices: (N, 3).
        faces: (M, 3).

    Returns:
        (vertices, faces).
    """
    for _ in range(COLLAPSE_PASSES):
        chosen = collapsible_edges(vertices, faces)
        if not chosen:  # nothing safe left
            break
        remap = np.arange(len(vertices))  # drop -> keep
        for keep, drop in chosen:
            remap[drop] = keep
        faces = drop_collapsed(remap[faces])  # two faces disappear
    return compact(vertices, faces)


def separate_touching_copies(vertices: np.ndarray,
                             faces: np.ndarray) -> np.ndarray:
    """Pull apart columns that touch along an edge or in a point.

    Args:
        vertices: (N, 3).
        faces: (M, 3).

    Returns:
        Vertices without duplicate positions, so readers that merge by
        position still see a closed surface.
    """
    order = np.lexsort(vertices.T)  # equal positions become neighbours
    same = (vertices[order[1:]] == vertices[order[:-1]]).all(axis=1)
    if not same.any():  # nothing touches
        return vertices
    copies = order[1:][same]  # every copy but the first of its position
    table = incident_faces(faces, copies)  # fan of every copy
    moved = vertices.copy()  # keep the caller's array
    for vertex in copies.tolist():
        others = np.unique(faces[table[vertex]])  # fan including itself
        others = others[others != vertex]  # only the neighbours
        direction = vertices[others].mean(axis=0) - vertices[vertex]
        if np.hypot(*direction[:2]):  # sideways: flat tops stay flat
            direction[2] = 0.0
        length = np.linalg.norm(direction)  # into its own column
        if length:  # a degenerate fan stays where it is
            moved[vertex] = vertices[vertex] + (
                direction / length * TOUCH_GAP_MM)
    return moved


def float32_zero_areas(vertices: np.ndarray, faces: np.ndarray) -> int:
    """Triangles without area after rounding to float32.

    Args:
        vertices: (N, 3).
        faces: (M, 3).

    Returns:
        Count.
    """
    corner = vertices[faces].astype(np.float32).astype(np.float64)
    cross = np.cross(corner[:, 1] - corner[:, 0],
                     corner[:, 2] - corner[:, 0])  # twice the area
    return int((np.linalg.norm(cross, axis=1) == 0).sum())


def harden_for_stl(vertices: np.ndarray, faces: np.ndarray) -> tuple:
    """Snap to float32 and remove the slivers that appear.

    Args:
        vertices: (N, 3) float64.
        faces: (M, 3).

    Returns:
        (vertices, faces) with float32 exact coordinates.
    """
    for _ in range(FLOAT32_ROUNDS):
        snapped = vertices.astype(np.float32).astype(np.float64)
        vertices, faces = weld(snapped, faces)  # merge duplicates
        vertices, faces = collapse_short_edges(vertices, faces)
        vertices = separate_touching_copies(vertices, faces)
        vertices = vertices.astype(np.float32).astype(np.float64)
        faces, slivers = clean_slivers(vertices, faces)  # split slivers
        if not slivers and not float32_zero_areas(vertices, faces):
            break  # clean in float32 as well
    return vertices, faces


def snap_to_planes(vertices: np.ndarray, planes: tuple) -> np.ndarray:
    """Put vertices back onto the flat levels they belong to.

    Args:
        vertices: (N, 3), changed in place.
        planes: Heights of the flat surfaces.

    Returns:
        The vertices. Simplifying moves points by a few micrometres,
        which would tilt flat tops and make neighbouring parts overlap.
    """
    z = vertices[:, 2]  # view on the heights
    for plane in planes:  # few levels, many vertices
        z[np.abs(z - plane) <= SIMPLIFY_MM] = plane
    return vertices


def finished_mesh(vertices: np.ndarray, faces: np.ndarray,
                  planes: tuple = (0.0,)) -> tuple:
    """Full cleanup of one boolean result.

    Args:
        vertices: (N, 3) float64.
        faces: (M, 3).
        planes: Heights of the flat surfaces.

    Returns:
        (vertices, faces).
    """
    plain = Manifold(Mesh64(np.array(vertices, np.float64),
                            np.array(faces, np.uint64)))  # no face ids
    mesh = plain.simplify(SIMPLIFY_MM).to_mesh64()  # collapse tiny edges
    xyz = snap_to_planes(np.array(
        np.asarray(mesh.vert_properties)[:, :3], np.float64), planes)
    tris = np.array(mesh.tri_verts, np.int64)
    xyz, tris = weld(xyz, tris)  # near points
    tris, _ = clean_slivers(xyz, tris)  # collinear slivers
    return harden_for_stl(xyz, tris)


def solid_arrays(solid: Manifold) -> tuple:
    """Plain arrays of a manifold (they can cross process borders).

    Args:
        solid: Manifold.

    Returns:
        (vertices float64, faces int64).
    """
    mesh = solid.to_mesh64()  # double precision result
    return (np.array(np.asarray(mesh.vert_properties)[:, :3], np.float64),
            np.array(mesh.tri_verts, np.int64))
