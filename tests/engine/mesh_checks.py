"""Acceptance checks of exported meshes, shared by the engine tests."""
import numpy as np
import trimesh
from manifold3d import Manifold, Mesh64


def exported_mesh(part) -> trimesh.Trimesh:
    """Load a part the way an STL reader sees it.

    Args:
        part: MeshPart.

    Returns:
        Mesh rounded to float32 with vertices merged by position.
    """
    triangles = part.vertices[part.faces].astype(np.float32)  # STL precision
    soup = trimesh.Trimesh(
        vertices=triangles.reshape(-1, 3).astype(np.float64),
        faces=np.arange(len(triangles) * 3).reshape(-1, 3), process=False)
    soup.merge_vertices()  # by position, like a slicer
    return soup


def mesh_problems(part) -> list:
    """All acceptance defects of one part.

    Args:
        part: MeshPart.

    Returns:
        List of texts; empty for a printable mesh.
    """
    mesh = exported_mesh(part)  # what the printer software gets
    problems = []  # collected defects
    if not mesh.is_watertight:  # open or non-manifold edges
        problems.append("not watertight")
    if not mesh.is_winding_consistent:  # flipped triangles
        problems.append("winding")
    corner = mesh.triangles  # (M, 3, 3)
    cross = np.cross(corner[:, 1] - corner[:, 0], corner[:, 2] - corner[:, 0])
    zero = int((np.linalg.norm(cross, axis=1) == 0).sum())  # slivers
    if zero:
        problems.append(f"{zero} zero-area faces")
    if not mesh.volume > 0:  # inside out or empty
        problems.append("volume")
    return problems


def body_count(part) -> int:
    """Number of separate shells of a part.

    Args:
        part: MeshPart.

    Returns:
        Count.
    """
    return exported_mesh(part).body_count


def as_manifold(part) -> Manifold:
    """Exact solid of a part for boolean checks.

    Args:
        part: MeshPart.

    Returns:
        Manifold.
    """
    return Manifold(Mesh64(np.array(part.vertices, np.float64),
                           np.array(part.faces, np.uint64)))


def largest_overlap(parts) -> float:
    """Largest common volume of any two parts.

    Args:
        parts: MeshPart sequence.

    Returns:
        Volume in mm^3.
    """
    solids = [as_manifold(part) for part in parts]  # once each
    worst = 0.0  # largest intersection
    for first in range(len(solids)):
        for second in range(first + 1, len(solids)):
            common = (solids[first] ^ solids[second]).volume()
            worst = max(worst, abs(common))
    # 0 means the bodies only touch
    return worst


def total_volume(parts) -> float:
    """Sum of the part volumes.

    Args:
        parts: MeshPart sequence.

    Returns:
        Volume in mm^3.
    """
    return sum(as_manifold(part).volume() for part in parts)
