"""A small test photo drawn by code: a tall vase on a noisy, two-tone background.

Usage: ``png = vase_photo()``. Standard library only, and the same bytes on every
run. The vase is much taller than wide and the picture much wider than tall, so
the shape of the plate shows whether the subject was cut out.
"""
from __future__ import annotations

import math  # shading of the round body
import random  # grain of a camera picture, seeded
import struct  # PNG chunk fields
import zlib  # PNG compression and checksums

WIDTH, HEIGHT = 640, 480  # landscape picture
CENTRE_X = 320  # the vase stands in the middle
BODY_Y, BODY_HALF_WIDTH, BODY_HALF_HEIGHT = 300, 90, 130  # round lower part
NECK_TOP, NECK_HALF_WIDTH = 60, 30  # slim upper part
TABLE_Y = 390  # where the wall ends and the table begins
GRAIN = 10  # strength of the noise


def _half_width(row: int) -> float:
    """Give the outline of the vase in one picture row.

    Args:
        row: Pixel row from the top.

    Returns:
        Half the width of the vase in pixels, 0 outside of it.
    """
    offset = (row - BODY_Y) / BODY_HALF_HEIGHT
    body = BODY_HALF_WIDTH * math.sqrt(1 - offset * offset) if abs(offset) < 1 else 0
    neck = NECK_HALF_WIDTH if NECK_TOP <= row <= BODY_Y else 0
    # A wider lip closes the neck at the top.
    lip = NECK_HALF_WIDTH + 14 if NECK_TOP <= row < NECK_TOP + 16 else 0
    return max(body, neck, lip)


def _colour(column: int, row: int) -> tuple[float, float, float]:
    """Give the colour of one pixel before the noise.

    Args:
        column: Pixel column from the left.
        row: Pixel row from the top.

    Returns:
        (red, green, blue), 0 to 255.
    """
    half_width = _half_width(row)
    across = (column - CENTRE_X) / half_width if half_width else 2.0
    if abs(across) < 1:
        # Light from the left front, with one highlight as on glazed pottery.
        light = 0.35 + 0.65 * math.sqrt(1 - across * across) - 0.15 * across
        shine = 90 * math.exp(-((across + 0.4) ** 2) * 40)
        return 190 * light + shine, 45 * light + shine, 35 * light + shine
    if row < TABLE_Y:
        # A dull wall that gets darker to the right.
        return 170 - column / 12, 178 - column / 14, 172 - column / 16
    # The table, with the soft shadow of the vase.
    shadow = 0.6 if ((column - 350) / 130) ** 2 + ((row - 432) / 18) ** 2 < 1 else 1
    return 128 * shadow, 96 * shadow, 66 * shadow


def _chunk(kind: bytes, data: bytes) -> bytes:
    """Frame one PNG chunk.

    Args:
        kind: Four letter chunk type.
        data: Chunk content.

    Returns:
        Length, type, content and checksum.
    """
    checksum = zlib.crc32(kind + data)
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)


def vase_photo() -> bytes:
    """Draw the test photo.

    Returns:
        PNG file content, 8 bit RGB without transparency.
    """
    grain = random.Random(1)  # noqa: S311 - a fixed picture, not a secret
    pixels = bytearray()
    for row in range(HEIGHT):
        pixels.append(0)  # PNG filter "none" starts every row
        for column in range(WIDTH):
            noise = grain.uniform(-GRAIN, GRAIN)
            channels = _colour(column, row)
            pixels.extend(min(255, max(0, round(value + noise))) for value in channels)
    # 8 bit, colour type 2 (RGB), no interlacing.
    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0)
    # Signature, size, picture and end marker.
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(bytes(pixels), 6))
        + _chunk(b"IEND", b"")
    )
