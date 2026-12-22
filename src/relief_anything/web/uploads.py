"""Checks and storage of an uploaded image.

Usage: ``image_path = store_upload(stream, folder, settings)``. The type is
taken from the content, never from the file name, and SVG files that reach
outside themselves are refused.
"""
from __future__ import annotations

import re  # SVG text checks and download names
from pathlib import Path  # target folder
from typing import BinaryIO  # uploaded stream
from xml.etree import ElementTree  # SVG structure

from PIL import Image  # raster header

from relief_anything.web.errors import ApiError  # refusals
from relief_anything.web.settings import Settings  # size limits

MEGABYTE = 1024 * 1024  # bytes per megabyte
# File suffix of every accepted kind; the engine reads by this suffix.
SUFFIXES = {"png": ".png", "jpeg": ".jpg", "webp": ".webp", "svg": ".svg"}
# Declaration, comments and a DOCTYPE (with or without subset) may precede <svg>.
SVG_PROLOG = re.compile(
    r"\A(\s|<\?.*?\?>|<!--.*?-->|<!DOCTYPE[^\[>]*(\[.*?\])?\s*>)*", re.S
)
XML_DECLARATION = re.compile(r"\A\s*<\?xml\s[^>]*?\?>")
ENCODING = re.compile(r"encoding\s*=\s*[\"']([^\"']*)")
# CSS may only point at elements of the same file.
FOREIGN_CSS = re.compile(r"@import|url\(\s*['\"]?\s*(?!#|['\"\s])", re.I)
EMBEDDED_RASTER = ("data:image/png", "data:image/jpeg", "data:image/webp")


def slug_of(filename: str | None) -> str:
    """Reduce a user file name to a harmless download prefix.

    Args:
        filename: Name sent by the browser.

    Returns:
        ASCII letters, digits, "-" and "_" (at most 40), or "relief".
    """
    # Only the part after the last separator, without its suffix.
    base = re.split(r"[\\/]", filename or "")[-1].rsplit(".", 1)[0]
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", base).strip("_-")
    return cleaned[:40] or "relief"


def sniff_kind(content: bytes) -> str:
    """Determine the image type from the first bytes.

    Args:
        content: Whole file.

    Returns:
        "png", "jpeg", "webp" or "svg".

    Raises:
        ApiError: The content is none of these.
    """
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content.startswith(b"\xff\xd8\xff"):
        # WebP is a RIFF container with its own tag.
        return "jpeg"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    try:
        # Anything else must at least be text to be an SVG.
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ApiError("unsupported_type") from None
    # After declaration and comments an SVG starts with its root element.
    start = SVG_PROLOG.match(text).end()
    if re.match(r"<(svg:)?svg[\s/>]", text[start:]):
        return "svg"
    raise ApiError("unsupported_type")


def _is_local_reference(value: str) -> bool:
    """Tell whether a link stays inside the SVG file.

    Args:
        value: Content of an href or src attribute.

    Returns:
        True for fragments and embedded raster images.
    """
    value = value.strip().lower()
    return value.startswith("#") or value.startswith(EMBEDDED_RASTER)


def check_svg(content: bytes) -> None:
    """Refuse SVG files that could read files or expand without bound.

    Args:
        content: Whole file.

    Returns:
        Nothing.

    Raises:
        ApiError: Broken XML, entities or references to the outside.
    """
    text = content.decode("utf-8-sig")
    declaration = XML_DECLARATION.match(text)
    if declaration:
        encoding = ENCODING.search(declaration.group())
        # Another encoding could hide text from the checks below.
        if encoding and encoding.group(1).lower() not in ("utf-8", "us-ascii"):
            raise ApiError("invalid_image")
        text = text[declaration.end() :]
    if "<!ENTITY" in text:
        # Entities could expand without bound or pull in files.
        raise ApiError("svg_external_reference")
    try:
        root = ElementTree.fromstring(text)  # noqa: S314 - no entities, see above
    except (ElementTree.ParseError, ValueError):
        raise ApiError("invalid_image") from None
    for element in root.iter():
        styles = [element.text or ""] if str(element.tag).endswith("style") else []
        for name, value in element.attrib.items():
            local_name = name.rsplit("}", 1)[-1]
            if local_name in ("href", "src") and not _is_local_reference(value):
                raise ApiError("svg_external_reference")
            # xml:base would turn local references into foreign ones.
            if local_name == "base":
                raise ApiError("svg_external_reference")
            styles.append(value)
        if any(FOREIGN_CSS.search(style) for style in styles):
            # Hyperlinks and images must not leave the file.
            raise ApiError("svg_external_reference")


def check_raster(path: Path, kind: str, max_pixels: int) -> None:
    """Read the header of a raster image and limit its pixel count.

    Args:
        path: Stored file.
        kind: Sniffed type.
        max_pixels: Largest accepted width times height.

    Returns:
        Nothing.

    Raises:
        ApiError: Unreadable or too large.
    """
    try:
        with Image.open(path, formats=[kind.upper()]) as image:
            width, height = image.size
    except Image.DecompressionBombError:
        # PIL refuses extreme headers on its own.
        raise ApiError("too_many_pixels") from None
    except (OSError, ValueError, SyntaxError):
        raise ApiError("invalid_image") from None
    if width * height > max_pixels:
        raise ApiError("too_many_pixels")


def store_upload(stream: BinaryIO, folder: Path, settings: Settings) -> Path:
    """Validate an upload and write it under a fixed name.

    Args:
        stream: Uploaded file.
        folder: Empty folder of this upload.
        settings: Byte and pixel limits.

    Returns:
        Path of the stored image.

    Raises:
        ApiError: Too large, wrong type or broken content.
    """
    limit = settings.max_upload_mb * MEGABYTE
    content = stream.read(limit + 1)
    if len(content) > limit:
        # Reading one byte more than allowed reveals oversize.
        raise ApiError("file_too_large")
    kind = sniff_kind(content)
    if kind == "svg":
        check_svg(content)
    # A fixed name with the sniffed suffix.
    path = folder / f"image{SUFFIXES[kind]}"
    path.write_bytes(content)
    # The raster check needs a file, so it follows the write.
    if kind != "svg":
        check_raster(path, kind, settings.max_pixels)
    return path
