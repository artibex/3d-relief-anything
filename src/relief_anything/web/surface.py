"""Compact binary form of a SurfacePreview for the 3D view in the browser.

Usage: ``body = encode_surface(preview)``. Layout, little-endian:
``b"RLS1", uint32 header length, JSON header padded to 4 bytes,
uint8 levels[height * width], uint8 texture[height * width]``; see docs/api.md.
"""
from __future__ import annotations

import json  # header
import struct  # header length

import numpy as np  # pixel arrays

from relief_anything.contracts import SurfacePreview

MAGIC = b"RLS1"  # format name and version
ALIGNMENT = 4  # the arrays start on a multiple of this


def encode_surface(preview: SurfacePreview) -> bytes:
    """Pack header and pixel arrays.

    Args:
        preview: Height picture of the engine.

    Returns:
        The binary body.
    """
    height, width = preview.levels.shape
    header = json.dumps(
        {
            "width": width,
            "height": height,
            "size_mm": list(preview.size_mm),
            "tops_mm": list(preview.tops_mm),
            "level_filaments": list(preview.level_filaments),
            "filament_hexes": list(preview.filament_hexes),
            "notes": list(preview.notes),
        }
    ).encode()
    # Blanks are valid JSON and align what follows.
    header += b" " * (-len(header) % ALIGNMENT)
    arrays = (preview.levels, preview.texture)
    pixels = b"".join(np.ascontiguousarray(a, np.uint8).tobytes() for a in arrays)
    return MAGIC + struct.pack("<I", len(header)) + header + pixels
