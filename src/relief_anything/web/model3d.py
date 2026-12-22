"""Simplified copy of a relief for the 3D view in the browser.

Usage: ``write_viewer_file(job_dir, model, out_dir)`` after each variant. The
file holds a JSON header and raw arrays:
``b"RLF1", uint32 header length, header, per part float32 xyz + uint32 ids``.
"""
from __future__ import annotations

import json  # header
import struct  # header length
from pathlib import Path  # job folder

import numpy as np  # mesh arrays

from relief_anything.contracts import MeshPart, VariantModel

MAGIC = b"RLF1"  # format name and version
MAX_TRIANGLES = 150_000  # smooth on a phone, about 3 MB
CELL_XY_MM = 0.4  # first merge distance in the plane
CELL_Z_MM = 0.04  # keeps the colour bands apart
GROWTH = 1.6  # factor for the next coarser try
ATTEMPTS = 10  # coarsening steps before the result is accepted


def cluster_mesh(
    vertices: np.ndarray, faces: np.ndarray, cell_xy: float, cell_z: float
) -> tuple[np.ndarray, np.ndarray]:
    """Merge all vertices of a grid cell and drop collapsed triangles.

    Args:
        vertices: (N, 3) coordinates in mm.
        faces: (M, 3) vertex ids.
        cell_xy: Cell size in x and y.
        cell_z: Cell size in z.

    Returns:
        (vertices, faces) of the smaller mesh.
    """
    cells = np.round(vertices / (cell_xy, cell_xy, cell_z)).astype(np.int64)
    # One original vertex per cell keeps flat tops at their exact height.
    _, first, inverse = np.unique(cells, axis=0, return_index=True, return_inverse=True)
    merged = inverse.reshape(-1)[faces]
    distinct = (
        (merged[:, 0] != merged[:, 1])
        & (merged[:, 1] != merged[:, 2])
        & (merged[:, 2] != merged[:, 0])
    )
    kept = merged[distinct]
    # Renumber so that unused vertices are not stored.
    used, renumbered = np.unique(kept, return_inverse=True)
    return vertices[first][used], renumbered.reshape(kept.shape)


def simplify_parts(
    parts: tuple[MeshPart, ...], max_triangles: int = MAX_TRIANGLES
) -> list[tuple[int, np.ndarray, np.ndarray]]:
    """Coarsen all parts until they stay below the triangle limit.

    Args:
        parts: Meshes of one plate.
        max_triangles: Limit over all parts.

    Returns:
        (filament index, vertices, faces) per part.
    """
    simplified = [(p.filament_index, p.vertices, p.faces) for p in parts]
    cell_xy, cell_z = CELL_XY_MM, CELL_Z_MM
    for _ in range(ATTEMPTS):
        if sum(len(faces) for _, _, faces in simplified) <= max_triangles:
            break
        # Always start from the original so errors do not add up.
        simplified = [
            (p.filament_index, *cluster_mesh(p.vertices, p.faces, cell_xy, cell_z))
            for p in parts
        ]
        cell_xy, cell_z = cell_xy * GROWTH, cell_z * GROWTH
    return simplified


def encode_model(model: VariantModel) -> bytes:
    """Serialise the first plate of a variant.

    Args:
        model: Built variant.

    Returns:
        Content of the viewer file.
    """
    plate = model.plates[0]
    parts = simplify_parts(plate.parts)
    bands = []
    # Layer variants are one body, coloured by height like in the print.
    if model.colour_changes:
        bands = [{"from": 0.0, "colour": 0}]
        bands += [
            {
                "from": change.print_z_mm - model.layer_mm,
                "colour": change.filament_index,
            }
            for change in model.colour_changes
        ]
    header = {
        "size_mm": [float(value) for value in plate.size_mm],
        "colours": [filament.hex for filament in model.filaments],
        "bands": bands,
        "parts": [
            {"colour": colour, "vertices": len(vertices), "triangles": len(faces)}
            for colour, vertices, faces in parts
        ],
    }
    # The browser reads this header first.
    text = json.dumps(header).encode()
    # Blanks align the arrays to 4 bytes for typed arrays in the browser.
    text += b" " * (-len(text) % 4)
    chunks = [MAGIC, struct.pack("<I", len(text)), text]
    for _, vertices, faces in parts:
        chunks.append(np.asarray(vertices, dtype="<f4").tobytes())
        # Little-endian arrays map directly to typed arrays.
        chunks.append(np.asarray(faces, dtype="<u4").tobytes())
    return b"".join(chunks)


def viewer_path(job_dir: Path, variant: str) -> Path:
    """Name the viewer file of a variant.

    Args:
        job_dir: Folder of the job.
        variant: Variant id.

    Returns:
        File path.
    """
    return job_dir / f"model-{variant}.bin"


def write_viewer_file(job_dir: Path, model: VariantModel, _out_dir: Path) -> None:
    """Store the viewer file of a finished variant (after_variant hook).

    Args:
        job_dir: Folder of the job.
        model: Built variant.
        _out_dir: Download folder, unused.

    Returns:
        Nothing.
    """
    viewer_path(job_dir, model.variant).write_bytes(encode_model(model))
