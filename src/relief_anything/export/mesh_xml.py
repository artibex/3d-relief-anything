"""Streamed XML of 3MF meshes with little memory.

Usage: ``mesh_xml([(vertices, faces), ...])`` yields the ``<mesh>``
element of one object in chunks; several meshes are concatenated, their
face indices shifted. Coordinates keep six decimals (1 nm), so distinct
vertices stay distinct and closed meshes stay closed.
"""

from __future__ import annotations

from collections.abc import Iterator  # chunked output

import numpy as np  # mesh arrays

CHUNK_ROWS = 20_000  # about 1.5 MB of text per chunk
VERTEX_ROW = '<vertex x="%.6f" y="%.6f" z="%.6f"/>\n'
TRIANGLE_ROW = '<triangle v1="%d" v2="%d" v3="%d"/>\n'

Mesh = tuple[np.ndarray, np.ndarray]  # (N, 3) vertices in mm, (M, 3) faces


def row_chunks(row_format: str, values: np.ndarray) -> Iterator[bytes]:
    """Format an (N, 3) array, one text row per array row.

    Args: row_format %-format with three fields; values array.
    Returns: iterator of encoded chunks.
    """
    for start in range(0, len(values), CHUNK_ROWS):
        block = values[start : start + CHUNK_ROWS]
        # One big %-operation is far faster than formatting row by row.
        text = (row_format * len(block)) % tuple(block.ravel().tolist())
        yield text.encode("ascii")


def mesh_xml(meshes: list[Mesh]) -> Iterator[bytes]:
    """The <mesh> element holding one or more meshes.

    Args: meshes list of (vertices, faces).
    Returns: iterator of encoded chunks.
    """
    yield b"<mesh>\n<vertices>\n"
    # All vertices come before the first triangle.
    for vertices, _ in meshes:
        yield from row_chunks(VERTEX_ROW, np.asarray(vertices, dtype=np.float64))
    yield b"</vertices>\n<triangles>\n"
    offset = 0  # vertices of the meshes written before
    for vertices, faces in meshes:
        yield from row_chunks(TRIANGLE_ROW, np.asarray(faces, dtype=np.int64) + offset)
        offset += len(vertices)
    yield b"</triangles>\n</mesh>\n"


def object_xml(object_id: int, meshes: list[Mesh], attributes: str) -> Iterator[bytes]:
    """One mesh object element.

    Args: object_id resource id; meshes (vertices, faces) list;
    attributes further attributes, already escaped.
    Returns: iterator of encoded chunks.
    """
    yield f'<object id="{object_id}" type="model"{attributes}>\n'.encode()
    yield from mesh_xml(meshes)
    yield b"</object>\n"
