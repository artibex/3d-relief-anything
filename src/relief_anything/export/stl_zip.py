"""ZIP with one binary STL per filament and plate, plus the print notes.

Usage: ``write_stl_zip(path, model, folders, bodies_per_plate)``.
"""

from __future__ import annotations

from collections.abc import Iterator  # chunked STL files
from pathlib import Path  # target file

import numpy as np  # binary records

# Data types and the shared archive writer.
from relief_anything.contracts import VariantModel
from relief_anything.export.archive import add_entry, create_archive
from relief_anything.export.bodies import Body

# Safe entry names and the print notes.
from relief_anything.export.naming import safe_name
from relief_anything.export.print_notes import print_notes

NOTES_NAME = "README.txt"  # bilingual notes at the top of the archive
CHUNK_FACES = 50_000  # triangles converted at once
# Record of one triangle in a binary STL file.
STL_RECORD = np.dtype(
    [("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("attribute", "<u2")]
)
HEADER_BYTES = 80  # fixed size of the STL header


def stl_chunks(vertices: np.ndarray, faces: np.ndarray) -> Iterator[bytes]:
    """Binary STL of a mesh.

    Args: vertices (N, 3) mm; faces (M, 3). Returns: iterator of chunks.
    """
    yield b"relief".ljust(HEADER_BYTES, b" ")
    yield np.uint32(len(faces)).astype("<u4").tobytes()
    points = np.asarray(vertices, dtype=np.float32)  # the precision of STL
    for start in range(0, len(faces), CHUNK_FACES):
        corners = points[np.asarray(faces[start : start + CHUNK_FACES], np.int64)]
        normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        # STL wants unit normals.
        lengths = np.linalg.norm(normals, axis=1, keepdims=True)
        records = np.zeros(len(corners), dtype=STL_RECORD)
        # Degenerate triangles keep a zero normal instead of dividing by zero.
        records["normal"] = np.divide(
            normals, lengths, out=np.zeros_like(normals), where=lengths > 0
        )
        records["corners"] = corners
        yield records.tobytes()


def stl_name(model: VariantModel, index: int) -> str:
    """File name of a filament's STL.

    Args: model; index filament from 0. Returns: ASCII name.
    """
    filament = model.filaments[index]
    label = safe_name(f"{filament.name}_{filament.hex.lstrip('#')}", "colour")
    return f"{index + 1:02d}_{label}.stl"


def write_stl_zip(
    path: Path,
    model: VariantModel,
    folders: list[str],
    bodies_per_plate: list[list[Body]],
) -> None:
    """Write the STL archive of one variant.

    Args: path target; model; folders one folder name per plate;
    bodies_per_plate colour bodies per plate. Returns: nothing.
    """
    listing = {
        folder: [stl_name(model, body.filament_index) for body in bodies]
        for folder, bodies in zip(folders, bodies_per_plate, strict=True)
    }
    with create_archive(path) as archive:
        # Notes first, so they are seen when unpacking.
        add_entry(archive, NOTES_NAME, print_notes(model, listing))
        for folder, bodies in zip(folders, bodies_per_plate, strict=True):
            for body in bodies:
                # The entry name is made of safe names only.
                entry = f"{folder}/{stl_name(model, body.filament_index)}"
                add_entry(archive, entry, stl_chunks(body.vertices, body.faces))
