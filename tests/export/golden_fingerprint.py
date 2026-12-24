"""Fingerprint of written print files that survives the rounding of another CPU.

Usage: ``records = file_records(path)`` describes every entry of a 3MF or STL
archive; ``differences(expected, actual)`` compares two such descriptions.
Meshes are described by counts, volume, area, bounds and centre of mass, the
remaining text by a hash; numbers that follow from the geometry are compared
with a tolerance.
"""

from __future__ import annotations

import hashlib  # short text digests
import re  # streamed XML rows are regular
import zipfile  # 3MF and STL packages
from pathlib import Path  # written files

import numpy as np  # mesh sums

# One triangle of a binary STL file, after the 84 byte header.
STL_RECORD = np.dtype([("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("a", "<u2")])
STL_HEADER_BYTES = 84
# Rows exactly as export/mesh_xml.py writes them.
VERTEX = re.compile(r'<vertex x="([^"]+)" y="([^"]+)" z="([^"]+)"/>\n?')
TRIANGLE = re.compile(r'<triangle v1="(\d+)" v2="(\d+)" v3="(\d+)"/>\n?')
MESH = re.compile(r"<mesh>.*?</mesh>", re.S)
# Attribute values computed from the geometry: placements and triangle ranges.
DERIVED = re.compile(r'\b(transform|firstid|lastid)="([^"]*)"')
TEXT_DIGEST_LENGTH = 16  # enough to tell two texts apart

# Allowed deviation per kind of number. Across the CPU paths that were tried the
# records are identical; this margin is for CPUs that were not (arm64).
COUNT_TOLERANCE = 0.001  # share of triangles, vertices and triangle ids
COUNT_SLACK = 2  # small meshes may differ by this many
SIZE_TOLERANCE = 0.0002  # share of volume and area
LENGTH_TOLERANCE_MM = 0.01  # bounds, centre of mass and placements
SHARE_TOLERANCE = 0.002  # area share of a palette colour


def mesh_stats(vertices: np.ndarray, faces: np.ndarray) -> dict:
    """Describe one closed mesh by quantities that rounding barely moves.

    Args: vertices (N, 3) mm; faces (M, 3). Returns: dict of numbers.
    """
    corners = vertices[faces]  # (M, 3, 3)
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    # Signed tetrahedra against the origin add up to the enclosed volume.
    tetrahedra = np.einsum(
        "ij,ij->i", corners[:, 0], np.cross(corners[:, 1], corners[:, 2])
    ) / 6.0
    volume = float(tetrahedra.sum())
    weighted = (corners.sum(axis=1) / 4.0 * tetrahedra[:, None]).sum(axis=0)
    bounds = [*vertices.min(axis=0), *vertices.max(axis=0)]
    return {
        "triangles": len(faces),
        "vertices": len(vertices),
        "volume": round(volume, 2),
        "area": round(float(np.linalg.norm(normals, axis=1).sum()) / 2.0, 2),
        "bounds": [round(float(value), 3) for value in bounds],
        # A moved or mirrored detail shifts the centre even at equal volume.
        "centroid": [round(float(value / volume), 3) for value in weighted],
    }


def stl_stats(content: bytes) -> dict:
    """Describe a binary STL, corners merged by position like a slicer does.

    Args: content of the file. Returns: mesh stats.
    """
    records = np.frombuffer(content, dtype=STL_RECORD, offset=STL_HEADER_BYTES)
    corners = records["corners"].reshape(-1, 3).astype(np.float64)
    # STL repeats shared corners in every triangle.
    vertices, ids = np.unique(corners, axis=0, return_inverse=True)
    return mesh_stats(vertices, ids.reshape(-1, 3))


def xml_mesh_stats(block: str) -> dict:
    """Describe one <mesh> element of a 3MF model file.

    Args: block XML text of the element. Returns: mesh stats.
    """
    vertices = np.array(VERTEX.findall(block), dtype=np.float64)
    faces = np.array(TRIANGLE.findall(block), dtype=np.int64)
    return mesh_stats(vertices, faces)


def digest(text: str) -> str:
    """Short digest of a text. Args: text. Returns: hex string."""
    return hashlib.sha256(text.encode()).hexdigest()[:TEXT_DIGEST_LENGTH]


def text_record(text: str) -> dict:
    """Describe a text entry: meshes and derived numbers apart from the rest.

    Args: text of the entry. Returns: record.
    """
    meshes = [xml_mesh_stats(block) for block in MESH.findall(text)]
    skeleton = MESH.sub("<mesh/>", text)
    # Attribute name -> all numbers it holds, in file order.
    derived: dict[str, list[float]] = {}
    # Placements and triangle ranges are compared as numbers, not as text.
    for name, value in DERIVED.findall(skeleton):
        derived.setdefault(name, []).extend(float(part) for part in value.split())
    record = {"text": digest(DERIVED.sub(r'\1="#"', skeleton)), **derived}
    return {**record, "meshes": meshes} if meshes else record


def file_records(path: Path) -> dict[str, dict]:
    """Describe every entry of one written archive.

    Args: path 3MF or ZIP. Returns: entry name -> record, in archive order.
    """
    records = {}
    with zipfile.ZipFile(path) as archive:
        # The order of the entries is part of the file.
        for position, name in enumerate(archive.namelist()):
            content = archive.read(name)
            # Meshes are binary in STL and text in 3MF.
            if name.endswith(".stl"):
                record = {"mesh": stl_stats(content)}
            else:
                record = text_record(content.decode("utf-8"))
            # A moved entry changes the archive too.
            records[name] = {"position": position, **record}
    return records


def allowed_deviation(name: str, expected: float) -> float:
    """Tolerance of one number, chosen by the name of its field.

    Args: name of the field; expected value. Returns: absolute tolerance.
    """
    if name in ("triangles", "vertices", "firstid", "lastid"):
        return max(COUNT_SLACK, COUNT_TOLERANCE * abs(expected))
    # Volume and area grow with the plate, so their margin does too.
    if name in ("volume", "area"):
        return SIZE_TOLERANCE * abs(expected)
    # Everything measured in millimetres.
    if name in ("bounds", "centroid", "transform"):
        return LENGTH_TOLERANCE_MM
    # Palette shares; every other number has to match exactly.
    return SHARE_TOLERANCE if name == "share" else 0.0


def differences(expected, actual, where: str = "", field: str = "") -> list[str]:
    """All places where two descriptions disagree beyond the tolerance.

    Args: expected golden value; actual value; where path for messages;
    field name that chooses the tolerance. Returns: readable lines.
    """
    if isinstance(expected, dict) and isinstance(actual, dict):
        lost = [f"{where}/{key}: missing" for key in expected.keys() - actual.keys()]
        new = [f"{where}/{key}: unexpected" for key in actual.keys() - expected.keys()]
        # Recurse into what both sides have.
        shared = [
            line
            for key in expected.keys() & actual.keys()
            for line in differences(expected[key], actual[key], f"{where}/{key}", key)
        ]
        return sorted(lost + new) + sorted(shared)
    # Lists have to agree in length and item by item.
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            return [f"{where}: {len(actual)} items instead of {len(expected)}"]
        # Items keep the field name of their list.
        return [
            line
            for index, (old, new) in enumerate(zip(expected, actual, strict=True))
            for line in differences(old, new, f"{where}[{index}]", field)
        ]
    # Numbers may differ within the tolerance, everything else not at all.
    if isinstance(expected, int | float) and isinstance(actual, int | float):
        if abs(expected - actual) <= allowed_deviation(field, expected):
            return []
    # Texts, flags and missing values have to match exactly.
    elif expected == actual:
        return []
    # What is left is a real difference.
    return [f"{where}: {actual!r} instead of {expected!r}"]
