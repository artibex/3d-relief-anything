"""Bounded streaming parse of untrusted SVG, shared by upload check and engine.

Usage: ``scan_svg(document, max_pixels)``. No tree is built, no name is expanded, a
DTD subset is refused and nothing is loaded. This module needs no numeric library.
"""
from __future__ import annotations

import base64  # embedded pictures
import binascii  # broken base64
import io  # picture headers from memory
import re  # which data URLs are pictures
import struct  # size fields of a PNG
from collections.abc import Callable  # visitor callbacks
from urllib.parse import unquote_to_bytes  # percent encoding of data URLs
from xml.parsers import expat  # streaming XML parser

from PIL import Image  # picture headers

from relief_anything.svg_names import (  # namespaces without expansion
    ExpandedNamesError,
    NamespaceScope,
    declared_prefix,
)
from relief_anything.units import MEGABYTE  # bytes per megabyte

MAX_SVG_BYTES = 5 * MEGABYTE  # for the upload check and, through it, the engine
MAX_ELEMENTS = 200_000  # far above real drawings, small enough for a tree
MAX_DEPTH = 256  # deeper trees overflow recursive serialisers
MAX_ATTRIBUTES = 500_000  # of all elements; each one costs memory in the tree
# Real files have a few dozen; the renderer compares each with all before it.
MAX_ELEMENT_ATTRIBUTES = 1_000
# ">" and '"' grow when written; with 4 bytes per character that fills memory.
MAX_WIDE_GROWING = 500_000
SVG_ROOTS = ("svg", "svg:svg")  # accepted names of the root element
PILLOW_FORMATS = ("JPEG", "WEBP", "GIF")  # PNG sizes are read directly
PERCENT_BLOCK = 64 * 1024  # bytes of a data URL that are decoded at once
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"  # first bytes of every PNG
PNG_HEADER = b"\x00\x00\x00\x0dIHDR"  # length and name of the chunk that follows
LINK_ATTRIBUTES = ("href", "src")  # attributes that can carry a data URL
# The one list of picture types that may be embedded; nested SVG could link out.
PICTURE_TYPES = r"data:image/(?:png|jpe?g|gif|webp)"
EMBEDDED_PICTURE = re.compile(PICTURE_TYPES, re.I | re.A)  # allowed link target
# What is measured here and handed to the renderer by the engine.
RASTER_DATA_URL = re.compile(PICTURE_TYPES + r"[;,]", re.I | re.A)
# A start tag with too many attributes, found before expat builds them all: that
# one step holds the interpreter lock for so long that no request gets through.
CROWDED_TAG = re.compile(
    r"<[^\s/<>!?]++"
    r"""(?>\s++[^\s=/<>"']++\s*+=\s*+(?>"[^<"]*+"|'[^<']*+'))"""
    f"{{{MAX_ELEMENT_ATTRIBUTES + 1}}}"
)


class SvgRefusedError(Exception):
    """A document outside the bounds, with a reason the caller turns into a code."""

    def __init__(self, reason: str) -> None:
        """Remember why.

        Args:
            reason: "broken", "dtd", "too_deep", "too_many_elements",
                "too_many_pixels" or "too_complex".

        Returns:
            Nothing.
        """
        super().__init__(reason)
        self.reason = reason


class _RootFoundError(Exception):
    """Stops the parser at the first element."""


def root_name(head: str, complete: bool) -> str | None:
    """Name the root element without parsing the rest.

    Args:
        head: Start of the document without XML declaration.
        complete: True when head is the whole document.

    Returns:
        The name as written, or the doctype name before a DTD subset; None when
        the text is no XML up to there.
    """
    found: list[str] = []

    def stop_at(name: str) -> None:
        """Keep the name and leave. Args: name. Returns: never."""
        found.append(name)
        raise _RootFoundError

    def on_doctype(name, _system_id, _public_id, has_subset) -> None:
        """Decide before a DTD subset is read. Args: doctype. Returns: nothing."""
        if has_subset:
            stop_at(name)

    parser = expat.ParserCreate()  # without namespaces: names stay as written
    parser.StartDoctypeDeclHandler = on_doctype
    parser.StartElementHandler = lambda name, _attributes: stop_at(name)
    # The caller then judges by the text; the scan refuses the document anyway.
    if CROWDED_TAG.search(head):
        return None
    # Either handler ends the run long before a large document has been read.
    try:
        parser.Parse(head, complete)
    except _RootFoundError:
        return found[0]
    except (expat.ExpatError, ValueError, LookupError):
        # Also for an encoding expat does not know.
        return None
    return None


def _percent_decoded(encoded: bytes) -> bytes | bytearray:
    """Resolve percent escapes block by block.

    Args:
        encoded: Payload of a data URL.

    Returns:
        The bytes it stands for; one single call would make an object per escape.
    """
    # Without an escape there is nothing to do and nothing to copy.
    if b"%" not in encoded:
        return encoded
    decoded = bytearray()
    start = 0
    # Blocks keep the number of temporary objects small.
    while start < len(encoded):
        end = start + PERCENT_BLOCK
        # An escape that crosses the border belongs to the next block.
        escape = encoded.rfind(b"%", end - 2, end)
        if escape >= 0:
            end = escape
        decoded += unquote_to_bytes(encoded[start:end])
        # The next block starts where this one was cut.
        start = end
    return decoded


def _picture_size(content: bytes | bytearray) -> tuple[int, int]:
    """Read width and height from the header of a picture.

    Args:
        content: Picture file.

    Returns:
        (width, height).

    Raises:
        ValueError, OSError, SyntaxError: No header the renderer could use.
    """
    if not content.startswith(PNG_SIGNATURE):
        # Opening reads the header only, never the pixels.
        with Image.open(io.BytesIO(content), formats=PILLOW_FORMATS) as picture:
            return picture.size
    # Pillow would also unpack every text chunk: megabytes from a few bytes.
    if content[8:16] != PNG_HEADER or len(content) < 24:
        raise ValueError("PNG without header")
    width, height = struct.unpack(">II", content[16:24])
    # The renderer draws nothing of an empty picture.
    if not width or not height:
        raise ValueError("empty PNG")
    return width, height


def _embedded_pixels(reference: str) -> int:
    """Measure the picture inside a data URL from its header.

    Args:
        reference: Attribute value that starts with "data:".

    Returns:
        Width times height, 0 for an empty URL.

    Raises:
        SvgRefusedError: The content cannot be measured or is a decompression bomb.
    """
    media_type, _, payload = reference.partition(",")
    try:
        # The renderer ignores a fragment and decodes percent signs first.
        content = _percent_decoded(payload.split("#", 1)[0].encode("utf-8"))
        if media_type.rstrip().lower().endswith("base64"):
            # Editors wrap the text and may leave out the padding.
            packed = content.translate(None, b" \t\r\n\x0b\x0c")
            content = base64.b64decode(packed + b"=" * (-len(packed) % 4))
        # An empty URL holds no pixels.
        if not content:
            return 0
        width, height = _picture_size(content)
    except Image.DecompressionBombError:
        # Pillow refuses extreme headers before the sizes are compared.
        raise SvgRefusedError("too_many_pixels") from None
    except (binascii.Error, OSError, ValueError, SyntaxError):
        raise SvgRefusedError("broken") from None
    return width * height


def _local_name(name: str) -> str:
    """Drop the prefix of a name. Args: name. Returns: local part."""
    return name.rpartition(":")[2]


class _Scan:
    """Counters and handlers of one document."""

    def __init__(
        self,
        max_pixels: int,
        visit_attribute: Callable[[str, str], None] | None,
        visit_style: Callable[[str], None] | None,
    ) -> None:
        """Start with empty counters.

        Args:
            max_pixels: Largest sum of all embedded pictures.
            visit_attribute: Called as (local name, value), or None.
            visit_style: Called with the text of each style element, or None.

        Returns:
            Nothing.
        """
        self.max_pixels = max_pixels
        self.visit_attribute = visit_attribute
        self.visit_style = visit_style
        # Totals that the bounds apply to.
        self.elements = 0
        self.attributes = 0
        self.depth = 0
        self.pixels = 0
        self.growing = 0  # characters that get longer when written
        self.wide = False  # some text takes more than one byte per Latin letter
        self.names = NamespaceScope()  # prefixes in force
        self.style_depth = 0  # above 0 inside a style element
        self.style = io.StringIO()  # its text so far

    def on_doctype(self, _name, _system_id, _public_id, has_subset) -> None:
        """Refuse a DTD subset before its first declaration is read.

        Args:
            has_subset: True for "[...]" inside the DOCTYPE.

        Returns:
            Nothing.
        """
        # A plain external DOCTYPE is harmless, because it is never loaded.
        if has_subset:
            raise SvgRefusedError("dtd")

    def on_skipped_entity(self, _name, _is_parameter) -> None:
        """Refuse entities only an unread DTD could define. Returns: never."""
        raise SvgRefusedError("broken")

    def on_start(self, name: str, attributes: list[str]) -> None:
        """Count one element and look at its attributes.

        Args:
            name: Name as written.
            attributes: Names and values in turn.

        Returns:
            Nothing.
        """
        self.elements += 1
        self.depth += 1
        # Checked here, so the parse stops at the first element too many.
        if self.elements > MAX_ELEMENTS:
            raise SvgRefusedError("too_many_elements")
        if self.depth > MAX_DEPTH:
            raise SvgRefusedError("too_deep")
        # Expat hands names and values over in turn.
        names, values = attributes[0::2], attributes[1::2]
        self.attributes += len(names)
        # Checked before any attribute is looked at.
        crowded = len(names) > MAX_ELEMENT_ATTRIBUTES
        if crowded or self.attributes > MAX_ATTRIBUTES:
            raise SvgRefusedError("too_complex")
        self.names.enter(name, names, values)
        # Children of a style element belong to its style sheet.
        if self.style_depth or _local_name(name).endswith("style"):
            self.style_depth += 1
        # Every value is weighed; only real attributes are visited.
        for attribute, value in zip(names, values, strict=True):
            self._weigh(value, value.count(">") + value.count('"'))
            # A declaration such as xmlns:href is no link.
            if declared_prefix(attribute) is not None:
                continue
            local_name = _local_name(attribute)
            # The caller's rules come first, so it names a refused link itself.
            if self.visit_attribute:
                self.visit_attribute(local_name, value)
            if local_name in LINK_ATTRIBUTES:
                self._count_picture(value.strip())

    def _weigh(self, text: str, growing: int) -> None:
        """Bound what writing the document again would take.

        Args:
            text: Attribute value or character data.
            growing: Characters of it that are written as entities.

        Returns:
            Nothing.
        """
        self.growing += growing
        # One character beyond Latin-1 widens the whole string.
        if not self.wide and not text.isascii():
            self.wide = max(text) > "\xff"
        if self.wide and self.growing > MAX_WIDE_GROWING:
            raise SvgRefusedError("too_complex")

    def _count_picture(self, reference: str) -> None:
        """Add an embedded picture to the pixel total.

        Args:
            reference: Value of a link attribute.

        Returns:
            Nothing.
        """
        # Other links never reach the renderer: check and engine remove them.
        if not RASTER_DATA_URL.match(reference):
            return
        # The sum counts, so many small pictures cannot add up unnoticed.
        self.pixels += _embedded_pixels(reference)
        if self.pixels > self.max_pixels:
            raise SvgRefusedError("too_many_pixels")

    def on_end(self, _name: str) -> None:
        """Leave an element and hand over a finished style sheet.

        Returns:
            Nothing.
        """
        self.depth -= 1
        self.names.leave()
        # Nothing to do outside a style sheet.
        if not self.style_depth:
            return
        # Still inside the style sheet until the counter is back at 0.
        self.style_depth -= 1
        # The outermost style element has ended.
        if not self.style_depth:
            if self.visit_style:
                self.visit_style(self.style.getvalue())
            # Ready for the next style sheet.
            self.style = io.StringIO()

    def on_text(self, text: str) -> None:
        """Weigh text and collect style sheets. Args: text. Returns: nothing."""
        self._weigh(text, text.count(">"))
        if self.style_depth:
            self.style.write(text)


def scan_svg(
    document: bytes | str,
    max_pixels: int,
    visit_attribute: Callable[[str, str], None] | None = None,
    visit_style: Callable[[str], None] | None = None,
) -> None:
    """Walk a document once within all bounds.

    Args:
        document: Whole SVG.
        max_pixels: Largest sum of all embedded pictures.
        visit_attribute: Called as (local name, value), or None.
        visit_style: Called with the text of each style element, or None.

    Returns:
        Nothing; exceptions of the visitors pass through.

    Raises:
        SvgRefusedError: Broken XML or a bound is exceeded.
    """
    # The upload check passes text; the handler below also catches other encodings.
    if isinstance(document, str) and CROWDED_TAG.search(document):
        raise SvgRefusedError("too_complex")
    scan = _Scan(max_pixels, visit_attribute, visit_style)
    # No namespace processing: expat would copy the URI in front of every name.
    parser = expat.ParserCreate()
    parser.ordered_attributes = True  # a list takes less memory than a dict
    parser.buffer_text = True  # fewer, larger text pieces
    parser.StartDoctypeDeclHandler = scan.on_doctype
    parser.SkippedEntityHandler = scan.on_skipped_entity
    # No handler loads external entities, so nothing is ever fetched.
    parser.StartElementHandler = scan.on_start
    parser.EndElementHandler = scan.on_end
    parser.CharacterDataHandler = scan.on_text
    # The whole document at once: expat then stays linear for huge tokens.
    try:
        parser.Parse(document, True)
    except ExpandedNamesError:
        raise SvgRefusedError("too_complex") from None
    except (expat.ExpatError, ValueError, LookupError):
        raise SvgRefusedError("broken") from None
