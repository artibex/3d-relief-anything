"""Bounded streaming parse of untrusted SVG, shared by upload check and engine.

Usage: ``scan_svg(document, max_pixels)``. No tree is built, a DTD subset is refused
and nothing outside the document is loaded. This module needs no numeric library.
"""
from __future__ import annotations

import base64  # embedded pictures
import binascii  # broken base64
import io  # picture headers from memory
import re  # which data URLs are pictures
from collections.abc import Callable  # visitor callbacks
from urllib.parse import unquote_to_bytes  # percent encoding of data URLs
from xml.parsers import expat  # streaming XML parser

from PIL import Image  # picture headers

from relief_anything.units import MEGABYTE  # bytes per megabyte

MAX_SVG_BYTES = 5 * MEGABYTE  # for the upload check and, through it, the engine
MAX_ELEMENTS = 200_000  # far above real drawings, small enough for a tree
MAX_DEPTH = 256  # deeper trees overflow recursive serialisers
SVG_ROOTS = ("svg", "svg:svg")  # accepted names of the root element
EMBEDDED_FORMATS = ("PNG", "JPEG", "WEBP", "GIF")  # what the renderer decodes
LINK_ATTRIBUTES = ("href", "src")  # attributes that can carry a data URL
# Data URLs the engine hands to the renderer (its SAFE_DATA_URI).
RASTER_DATA_URL = re.compile(r"data:image/(png|jpe?g|gif|webp)[;,]", re.I)


class SvgRefusedError(Exception):
    """A document outside the bounds, with a reason the caller turns into a code."""

    def __init__(self, reason: str) -> None:
        """Remember why.

        Args:
            reason: "broken", "dtd", "too_deep", "too_many_elements" or
                "too_many_pixels".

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
    # Either handler ends the run long before a large document has been read.
    try:
        parser.Parse(head, complete)
    except _RootFoundError:
        return found[0]
    except (expat.ExpatError, ValueError, LookupError):
        # Also for an encoding expat does not know.
        return None
    return None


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
    # The renderer ignores a fragment and decodes percent signs first.
    content = unquote_to_bytes(payload.split("#", 1)[0])
    try:
        if media_type.rstrip().lower().endswith("base64"):
            # Editors wrap the text and may leave out the padding.
            packed = b"".join(content.split())
            content = base64.b64decode(packed + b"=" * (-len(packed) % 4))
        if not content:
            return 0
        # Opening reads the header only, never the pixels.
        with Image.open(io.BytesIO(content), formats=EMBEDDED_FORMATS) as picture:
            width, height = picture.size
    except Image.DecompressionBombError:
        # Pillow refuses extreme headers before the sizes are compared.
        raise SvgRefusedError("too_many_pixels") from None
    except (binascii.Error, OSError, ValueError, SyntaxError):
        raise SvgRefusedError("broken") from None
    return width * height


def _local_name(name: str) -> str:
    """Drop the namespace of an expat name. Args: name. Returns: local part."""
    return name.rsplit("}", 1)[-1]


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
        self.depth = 0
        self.pixels = 0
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

    def on_start(self, name: str, attributes: dict[str, str]) -> None:
        """Count one element and look at its attributes.

        Args:
            name: Namespace and local name.
            attributes: Attribute values.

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
        # Children of a style element belong to its style sheet.
        if self.style_depth or _local_name(name).endswith("style"):
            self.style_depth += 1
        for attribute, value in attributes.items():
            local_name = _local_name(attribute)
            # The caller's rules come first, so it names a refused link itself.
            if self.visit_attribute:
                self.visit_attribute(local_name, value)
            if local_name in LINK_ATTRIBUTES:
                self._count_picture(value.strip())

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
        """Collect the text of style elements. Args: text. Returns: nothing."""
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
    scan = _Scan(max_pixels, visit_attribute, visit_style)
    # Namespaces are resolved as ElementTree does it in the engine.
    parser = expat.ParserCreate(namespace_separator="}")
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
    except (expat.ExpatError, ValueError, LookupError):
        raise SvgRefusedError("broken") from None
