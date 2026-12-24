"""Sizes read from picture headers: the same as Pillow's, without Pillow's cost."""
from __future__ import annotations

import io  # pictures in memory
import struct  # segment and chunk lengths
import zlib  # PNG checksums

import pytest  # parameters
from PIL import Image  # reference reader

# The check under test, its refusal and the reader of the worker.
from relief_anything.contracts import ReliefError
from relief_anything.engine.loading import read_image
from relief_anything.web.errors import ApiError
from relief_anything.web.uploads import check_raster

PIXELS = 40_000_000  # the default pixel limit
SIZE = (61, 47)  # odd and unequal, so that swapped values show


def encoded(picture_format: str, mode: str = "RGB", size=SIZE, **options) -> bytes:
    """A picture written by Pillow. Args: format, mode, size, options. Returns: file."""
    buffer = io.BytesIO()
    Image.new(mode, size, "white").save(buffer, picture_format, **options)
    return buffer.getvalue()


def segment(marker: int, data: bytes) -> bytes:
    """One JPEG segment. Args: marker byte, data. Returns: bytes."""
    return bytes([0xFF, marker]) + struct.pack(">H", len(data) + 2) + data


def behind_start(picture: bytes, extra: bytes) -> bytes:
    """Put bytes right after the start marker of a JPEG. Returns: the new file."""
    return picture[:2] + extra + picture[2:]


def chunk(name: bytes, data: bytes) -> bytes:
    """One PNG chunk with its checksum. Args: name, data. Returns: bytes."""
    # The checksum covers the name and the data, not the length.
    checksum = struct.pack(">I", zlib.crc32(name + data))
    return struct.pack(">I", len(data)) + name + data + checksum


def with_chunks(picture: bytes, extra: bytes) -> bytes:
    """Put chunks behind the IHDR of a PNG. Returns: the new file."""
    # Signature and IHDR take the first 33 bytes.
    return picture[:33] + extra + picture[33:]


# A second picture of another size, as cameras store it inside their EXIF data.
THUMBNAIL = encoded("JPEG", size=(16, 12))
PLAIN_JPEG = encoded("JPEG")
FRAMES = {"save_all": True, "append_images": [Image.new("RGB", SIZE, "red")]}
# One case per way a file can spell its size.
PICTURES = {
    "jpeg": PLAIN_JPEG,
    "progressive": encoded("JPEG", progressive=True),
    "grey": encoded("JPEG", "L"),
    "cmyk": encoded("JPEG", "CMYK"),
    "thumbnail": behind_start(PLAIN_JPEG, segment(0xE1, b"Exif\0\0" + THUMBNAIL)),
    "fill_bytes": behind_start(PLAIN_JPEG, b"\xff" * 40),
    "junk_between": behind_start(PLAIN_JPEG, segment(0xFE, b"a") + b"junk\xff\0"),
    "multi_picture": encoded("MPO", **FRAMES),
    "png": encoded("PNG", "RGBA"),
    "png_palette": encoded("PNG", "P"),
    "png_text": with_chunks(encoded("PNG"), chunk(b"tEXt", b"k\0v") * 50),
    "webp": encoded("WEBP"),
    "webp_lossless": encoded("WEBP", lossless=True),
    "webp_extended": encoded("WEBP", "RGBA", exif=b"Exif\0\0" + bytes(64)),
    "webp_animated": encoded("WEBP", **FRAMES),
}
KINDS = {b"\x89P": "png", b"\xff\xd8": "jpeg", b"RI": "webp"}


def kind_of(content: bytes) -> str:
    """Type as the sniffer names it. Args: file. Returns: kind."""
    return KINDS[content[:2]]


def outcome(content: bytes, max_pixels: int = PIXELS) -> str:
    """What the header check says. Args: file, limit. Returns: "ok" or a code."""
    # A refusal is an exception; its code is what the client would read.
    try:
        check_raster(content, kind_of(content), max_pixels)
    except ApiError as error:
        return error.code
    return "ok"


@pytest.mark.parametrize("content", PICTURES.values(), ids=PICTURES.keys())
def test_the_size_is_the_one_pillow_reads(content):
    """The pixel limit sits exactly at width times height of the reference."""
    # Pillow is the reference here, not part of the check under test.
    with Image.open(io.BytesIO(content)) as picture:
        width, height = picture.size
    assert outcome(content, width * height) == "ok"
    assert outcome(content, width * height - 1) == "too_many_pixels"


def test_the_web_process_never_opens_a_picture_with_pillow(monkeypatch):
    """N1: Pillow joins and unpacks metadata at open, which can take minutes."""
    # Stands in for Pillow's only way into a file.
    def never(*_arguments, **_options):
        """Fail when Pillow is asked. Returns: nothing."""
        raise AssertionError("Pillow opened an upload in the web process")

    monkeypatch.setattr(Image, "open", never)
    # Every accepted kind still passes the check.
    assert {outcome(content) for content in PICTURES.values()} == {"ok"}


CROWDED = {
    "exif_segments": behind_start(PLAIN_JPEG, segment(0xE1, b"Exif\0\0") * 1_001),
    "restart_markers": behind_start(PLAIN_JPEG, b"\xff\xd0" * 1_001),
    "png_chunks": with_chunks(PICTURES["png"], chunk(b"prVt", b"") * 1_001),
}


@pytest.mark.parametrize("content", CROWDED.values(), ids=CROWDED.keys())
def test_endless_metadata_is_refused(content):
    """N1: the walk is bounded, and so is what the worker's decoder has to join."""
    assert outcome(content) == "invalid_image"


BROKEN = {
    "jpeg_without_frame": b"\xff\xd8\xff\xd9",
    "jpeg_cut_in_a_segment": PLAIN_JPEG[:30],
    "jpeg_unknown_marker": behind_start(PLAIN_JPEG, b"\xff\x02"),
    "jpeg_twelve_bit": PLAIN_JPEG.replace(b"\xff\xc0\0\x11\x08", b"\xff\xc0\0\x11\x0c"),
    "png_without_header": b"\x89PNG\r\n\x1a\n broken",
    "png_bad_checksum": with_chunks(PICTURES["png"], b"\0\0\0\0tEXt\0\0\0\0"),
    "png_cut_in_a_chunk": PICTURES["png"][:30],
    "webp_cut": PICTURES["webp"][:-4],
    "webp_unknown_chunk": b"RIFF\x16\0\0\0WEBPabcd" + bytes(14),
}


@pytest.mark.parametrize("content", BROKEN.values(), ids=BROKEN.keys())
def test_damaged_headers_keep_their_code(content):
    """What Pillow could not open is still an invalid image."""
    assert outcome(content) == "invalid_image"


@pytest.mark.parametrize("name", ["jpeg", "png", "webp"])
def test_damage_behind_the_header_ends_in_a_code_of_the_worker(name, tmp_path):
    """The header check passes a cut picture; the decoder names it cleanly."""
    buffer = io.BytesIO()
    # Noise cannot be compressed, so the cut hits pixel data.
    Image.effect_noise((64, 64), 60).save(buffer, {"jpeg": "JPEG"}.get(name, name))
    content = buffer.getvalue()
    damaged = content[: len(content) * 2 // 3]
    if name == "webp":
        # The container must state its new length, or the header shows the cut.
        damaged = damaged[:4] + struct.pack("<I", len(damaged) - 8) + damaged[8:]
    assert outcome(damaged) == "ok"
    path = tmp_path / f"cut.{name}"
    path.write_bytes(damaged)
    # The same function the worker reads uploads with.
    with pytest.raises(ReliefError, match="image_unreadable"):
        read_image(path)
