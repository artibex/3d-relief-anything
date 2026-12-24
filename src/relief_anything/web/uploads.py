"""Checks and storage of an uploaded image.

Usage: ``image_path = store_upload(stream, folder, settings)``. The type is
taken from the content, never from the file name, and SVG files that reach
outside themselves are refused.
"""
from __future__ import annotations

import codecs  # decode only a bounded head
import re  # SVG text checks and download names
from pathlib import Path  # target folder
from typing import BinaryIO  # uploaded stream

from PIL import Image  # raster header

from relief_anything.runtime.settings import Settings  # size limits
from relief_anything.svg_scan import (
    MAX_SVG_BYTES,
    SVG_ROOTS,
    SvgRefused,
    root_name,
    scan_svg,
)
from relief_anything.web.errors import ApiError  # refusals

MEGABYTE = 1024 * 1024  # bytes per megabyte
# File suffix of every accepted kind; the engine reads by this suffix.
SUFFIXES = {"png": ".png", "jpeg": ".jpg", "webp": ".webp", "svg": ".svg"}
# Every pattern here must stay linear: it sees upload content in the web process.
XML_DECLARATION = re.compile(r"\A\s*<\?xml\s[^>]*?\?>")
ENCODING = re.compile(r"encoding\s*=\s*[\"']([^\"']*)")
# CSS may only point at elements of the same file; "++" and "?+" never backtrack.
FOREIGN_CSS = re.compile(r"@import|url\(\s*+(?:['\"]\s*+)?+(?![#'\"\s])", re.I)
EMBEDDED_RASTER = ("data:image/png", "data:image/jpeg", "data:image/webp")
# API code of every reason the scanner can name.
CODE_BY_REFUSAL = {
    "broken": "invalid_image",
    "dtd": "invalid_image",
    "too_deep": "invalid_image",
    "too_many_elements": "file_too_large",
    "too_many_pixels": "too_many_pixels",
}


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
    # The first bytes are a signature of each raster format.
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    # WebP is a RIFF container with its own tag.
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    # Everything else must be an SVG document.
    if _is_svg_document(content):
        return "svg"
    raise ApiError("unsupported_type")


def _is_svg_document(content: bytes) -> bool:
    """Tell whether a file that is no raster image is an SVG.

    Args:
        content: Whole file.

    Returns:
        True when it is text whose root element is svg.
    """
    # A larger file cannot pass anyway, so its rest is not even decoded.
    complete = len(content) <= MAX_SVG_BYTES
    decoder = codecs.getincrementaldecoder("utf-8-sig")()
    # The decoder keeps a character that the cut may have split.
    try:
        head = decoder.decode(content[:MAX_SVG_BYTES], final=complete)
    except UnicodeDecodeError:
        return False
    # Like check_svg, so that blank lines before the declaration do no harm.
    declaration = XML_DECLARATION.match(head)
    if declaration:
        head = head[declaration.end() :]
    # None means the parser found no root element.
    name = root_name(head, complete)
    if name is not None:
        return name in SVG_ROOTS
    # Broken XML that looks like SVG is reported as a damaged image, not as a type.
    return head.lstrip().startswith("<") and ("<svg" in head or "<svg:svg" in head)


def _is_local_reference(value: str) -> bool:
    """Tell whether a link stays inside the SVG file.

    Args:
        value: Content of an href or src attribute.

    Returns:
        True for fragments and embedded raster images.
    """
    value = value.strip().lower()
    return value.startswith("#") or value.startswith(EMBEDDED_RASTER)


def _check_attribute(local_name: str, value: str) -> None:
    """Refuse an attribute that leaves the document.

    Args:
        local_name: Attribute name without namespace.
        value: Attribute value.

    Returns:
        Nothing.

    Raises:
        ApiError: svg_external_reference.
    """
    if local_name in ("href", "src") and not _is_local_reference(value):
        raise ApiError("svg_external_reference")
    # xml:base would turn local references into foreign ones.
    if local_name == "base":
        raise ApiError("svg_external_reference")
    _check_style(value)


def _check_style(css: str) -> None:
    """Refuse CSS that loads something from outside.

    Args:
        css: Style sheet or attribute value.

    Returns:
        Nothing.

    Raises:
        ApiError: svg_external_reference.
    """
    if FOREIGN_CSS.search(css):
        # Hyperlinks and images must not leave the file.
        raise ApiError("svg_external_reference")


def check_svg(content: bytes, max_pixels: int = Settings.max_pixels) -> None:
    """Refuse SVG files that could read files or expand without bound.

    Args:
        content: Whole file.
        max_pixels: Largest sum of all embedded pictures.

    Returns:
        Nothing.

    Raises:
        ApiError: Too large, broken XML, a DTD subset, entities or references to
            the outside.
    """
    if len(content) > MAX_SVG_BYTES:
        raise ApiError("file_too_large")
    # Everything below reads at most the SVG limit.
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ApiError("invalid_image") from None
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
        scan_svg(text, max_pixels, _check_attribute, _check_style)
    except SvgRefused as refusal:
        raise ApiError(CODE_BY_REFUSAL[refusal.reason]) from None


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
        check_svg(content, settings.max_pixels)
    # A fixed name with the sniffed suffix.
    path = folder / f"image{SUFFIXES[kind]}"
    path.write_bytes(content)
    # The raster check needs a file, so it follows the write.
    if kind != "svg":
        check_raster(path, kind, settings.max_pixels)
    return path
