"""Width and height from the header of a picture, without decoding anything.

Usage: ``width, height = picture_size(content)``. The web process reads sizes
itself: Pillow joins and unpacks metadata at open, which takes minutes for some files.
"""
from __future__ import annotations

import re  # next JPEG marker, searched in C
import struct  # fixed size fields
import zlib  # PNG checksums

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"  # first bytes of every PNG
PNG_HEADER = b"\x00\x00\x00\x0dIHDR"  # length and name of the chunk that follows
JPEG_START = b"\xff\xd8\xff"  # start of image and the first marker
GIF_SIGNATURES = (b"GIF87a", b"GIF89a")  # both versions
# Segments or chunks before the pixels; photos have a few dozen, hostile files
# millions, which also the decoder of the worker would join piece by piece.
MAX_PARTS = 1_000
MAX_GIF_BLOCKS = 100_000  # sub-blocks of at most 255 bytes before the first frame
# The code of the next marker: fill bytes, junk and escaped 0xFF are passed over.
# A look-behind keeps the search linear, however long a run of 0xFF is.
JPEG_CODE = re.compile(rb"(?<=\xff)[^\x00\xff]")
FIRST_MARKER = 0xC0  # smaller codes do not occur between segments
FRAME_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC} | {0xDE}
# Markers without a length field: JPG, restart, start, end and extensions.
BARE_MARKERS = frozenset((0xC8, *range(0xD0, 0xDA), *range(0xF0, 0xFE)))
SCAN_MARKER = 0xDA  # the pixels start here
COLOUR_LAYERS = (1, 3, 4)  # grey, colour, print colours


def _checked(width: int, height: int) -> tuple[int, int]:
    """Refuse a picture without area. Args: size. Returns: the same size."""
    # The renderer draws nothing of an empty picture.
    if not width or not height:
        raise ValueError("empty picture")
    return width, height


def png_size(content: bytes | bytearray) -> tuple[int, int]:
    """Read the size of a PNG from its first chunk only.

    Args:
        content: Picture file.

    Returns:
        (width, height).

    Raises:
        ValueError: No header.
    """
    if content[8:16] != PNG_HEADER or len(content) < 24:
        raise ValueError("PNG without header")
    return _checked(*struct.unpack(">II", content[16:24]))


def check_png_chunks(content: bytes) -> None:
    """Refuse a PNG that is damaged or crowded before its pixels.

    Args:
        content: File that starts with the PNG signature.

    Returns:
        Nothing.

    Raises:
        ValueError: Cut off, wrong checksum or too many chunks.
    """
    position = len(PNG_SIGNATURE)
    # A bounded walk: the file decides how long this takes otherwise.
    for _chunk in range(MAX_PARTS):
        name = content[position + 4 : position + 8]
        if len(name) < 4:
            raise ValueError("PNG cut off")
        # The pixels may be damaged; the decoder of the worker reports that.
        if name == b"IDAT":
            return
        # Length, name and checksum take twelve bytes around the data.
        end = position + 12 + int.from_bytes(content[position : position + 4])
        checked, stored = content[position + 4 : end - 4], content[end - 4 : end]
        # A damaged chunk would only surface much later.
        if end > len(content) or zlib.crc32(checked) != int.from_bytes(stored):
            raise ValueError("broken PNG chunk")
        # A file without pixels is left to the decoder.
        if name == b"IEND":
            return
        position = end
    raise ValueError("too many PNG chunks")


def _frame_size(frame: bytes | bytearray) -> tuple[int, int]:
    """Read a start-of-frame segment. Args: its data. Returns: (width, height)."""
    # Precision, height, width and the number of colour layers.
    if len(frame) < 6 or frame[0] != 8 or frame[5] not in COLOUR_LAYERS:
        raise ValueError("unsupported JPEG frame")
    height, width = struct.unpack(">HH", frame[1:5])
    return width, height


def jpeg_size(content: bytes | bytearray) -> tuple[int, int]:
    """Walk the segments of a JPEG up to its pixels.

    Args:
        content: Picture file.

    Returns:
        (width, height) of the last frame header; thumbnails inside other
        segments are passed over with those segments.

    Raises:
        ValueError: Damaged, without frame header or with too many segments.
    """
    size = (0, 0)
    position = 2  # behind the start marker
    for _segment in range(MAX_PARTS):
        found = JPEG_CODE.search(content, position + 1)
        # A file that ends without pixels keeps the size it has named.
        if found is None:
            return _checked(*size)
        marker = content[found.start()]
        position = found.end()
        # Such codes mean that the file is not built of segments.
        if marker < FIRST_MARKER:
            raise ValueError("no JPEG marker")
        if marker in BARE_MARKERS:
            continue
        # The length counts itself and the data, not the marker.
        length = content[position : position + 2]
        end = position + max(int.from_bytes(length), 2)
        if len(length) < 2 or end > len(content):
            raise ValueError("JPEG cut off")
        # Only a segment of its own counts; thumbnails sit inside others.
        if marker in FRAME_MARKERS:
            size = _frame_size(content[position + 2 : end])
        # Behind this marker come the pixels, which nobody reads here.
        if marker == SCAN_MARKER:
            return _checked(*size)
        position = end
    raise ValueError("too many JPEG segments")


def webp_size(content: bytes | bytearray) -> tuple[int, int]:
    """Read the size of a WebP from its first chunk.

    Args:
        content: Picture file.

    Returns:
        (width, height), the canvas of an extended file.

    Raises:
        ValueError: Damaged or cut off.
    """
    # The container states its own length, which shows a cut file.
    complete = len(content) >= 8 + int.from_bytes(content[4:8], "little")
    if content[8:12] != b"WEBP" or not complete or len(content) < 25:
        raise ValueError("damaged WebP")
    name = content[12:16]
    if name == b"VP8X" and len(content) >= 30:  # sizes minus one, three bytes each
        width = int.from_bytes(content[24:27], "little") + 1
        return width, int.from_bytes(content[27:30], "little") + 1
    if name == b"VP8L" and content[20] == 0x2F:  # two fields of 14 bits
        bits = int.from_bytes(content[21:25], "little")
        return (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1
    # A lossy picture shows its start code before the two sizes.
    if name == b"VP8 " and content[23:26] == b"\x9d\x01\x2a" and len(content) >= 30:
        width, height = struct.unpack("<HH", content[26:30])
        return _checked(width & 0x3FFF, height & 0x3FFF)
    raise ValueError("unknown WebP")


def gif_size(content: bytes | bytearray) -> tuple[int, int]:
    """Read the screen size of a GIF, grown by its first frame.

    Args:
        content: Picture file.

    Returns:
        (width, height).

    Raises:
        ValueError: Damaged, without frame or with too many blocks before it.
    """
    # The screen description takes the first thirteen bytes.
    if content[:6] not in GIF_SIGNATURES or len(content) < 13:
        raise ValueError("GIF without header")
    width, height = struct.unpack("<HH", content[6:10])
    flags = content[10]
    # A global colour table may follow the screen description.
    position = 13 + (3 << ((flags & 7) + 1) if flags & 0x80 else 0)
    in_extension = False
    for _block in range(MAX_GIF_BLOCKS):
        if position >= len(content):
            break
        byte = content[position]
        if in_extension:  # the length of a sub-block; 0 ends the extension
            position += 1 + byte
            in_extension = byte != 0
        elif byte == ord("!"):  # extension: introducer and label
            position += 2
            in_extension = True
        elif byte == ord(",") and len(content) >= position + 9:  # the first frame
            left, top, wide, high = struct.unpack_from("<HHHH", content, position + 1)
            return _checked(max(width, left + wide), max(height, top + high))
        elif byte == ord(";"):
            break
        else:  # junk that decoders skip as well
            position += 1
    raise ValueError("GIF without frame")


# The reader of each signature.
READERS = (
    (PNG_SIGNATURE, png_size),
    (JPEG_START, jpeg_size),
    (b"RIFF", webp_size),
    (b"GIF8", gif_size),
)


def picture_size(content: bytes | bytearray) -> tuple[int, int]:
    """Read width and height of a PNG, JPEG, WebP or GIF, told by its content.

    Args:
        content: Picture file.

    Returns:
        (width, height).

    Raises:
        ValueError: No header a renderer could use.
    """
    # The content decides, never a file name or a declared type.
    for signature, read_size in READERS:
        if content.startswith(signature):
            return read_size(content)
    raise ValueError("no picture")
