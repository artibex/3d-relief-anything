"""Safe rasterising of uploaded SVG files.

Usage: ``rasterise_svg(data) -> (PNG bytes, effects removed)``. References to files
or URLs are removed before rendering, so an upload can never read the
server's disk or the network.
"""
import gzip  # .svgz uploads
import io  # bounded decompression
import math  # refuse sizes that are not finite
import re  # references in CSS
import xml.etree.ElementTree as ElementTree  # sanitising pass
from types import SimpleNamespace  # parser target without a comment method

import resvg_py  # renderer

from relief_anything.contracts import ReliefError  # expected failures
from relief_anything.engine import render, settings  # time limits and sizes
from relief_anything.engine.render import render_limited  # for drawings with filters
from relief_anything.engine.svg_filters import (  # filter costs
    LENGTH,
    UNIT_PX,
    cheapen_filters,
    remove_filters,
)
from relief_anything.svg_scan import (  # bounds before the tree
    RASTER_DATA_URL,
    SvgRefusedError,
    scan_svg,
)

SVG_NAMESPACE = "http://www.w3.org/2000/svg"  # default namespace
XLINK_NAMESPACE = "http://www.w3.org/1999/xlink"  # old href attribute
# Start of a CSS reference; searching needs no lower case copy of the value.
CSS_URL_CALL = re.compile(r"url\(", re.I)
# CSS may only point at elements of the same document; "*+" and "?+" never backtrack,
# so neither a blank nor a quote can hide the "#" of a local reference.
FOREIGN_CSS_URL = re.compile(r"url\(\s*+(?:['\"]\s*+)?+(?!#)[^)]*\)", re.I)
# Reasons of the scanner that mean "too large"; all others are unreadable files.
SIZE_REFUSALS = ("too_many_elements", "too_many_pixels", "too_complex")


def is_svg(data: bytes) -> bool:
    """Tell vector uploads from raster uploads by their content.

    Args:
        data: File content.

    Returns:
        True for SVG or gzip compressed SVG.
    """
    if data[:2] == b"\x1f\x8b":  # gzip: only .svgz makes sense here
        return True
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")  # BOM and blanks
    return head.startswith(b"<") and b"<svg" in data[:65536]


def _unpack(data: bytes) -> bytes:
    """Decompress .svgz data with the size limit applied.

    Args:
        data: File content, maybe gzip compressed.

    Returns:
        Plain SVG bytes.
    """
    if data[:2] != b"\x1f\x8b":  # already plain
        return data
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as packed:  # streamed
        plain = packed.read(settings.MAX_SVG_BYTES + 1)  # never more
    return plain  # the caller checks the length


def _refuse_hostile(data: bytes) -> None:
    """Reject DTD subsets, endless trees and huge embedded pictures.

    Args:
        data: Plain SVG bytes.

    Returns:
        None; raises ReliefError.
    """
    try:  # one streaming pass without building a tree
        scan_svg(data, settings.MAX_INPUT_PIXELS)
    except SvgRefusedError as refusal:
        too_large = refusal.reason in SIZE_REFUSALS
        code = "image_too_large" if too_large else "image_unreadable"
        raise ReliefError(code, f"SVG refused: {refusal.reason}") from None


def _drop_foreign_urls(css: str) -> str:
    """Replace every ``url()`` that leaves the document.

    Args:
        css: Attribute value or style sheet.

    Returns:
        The text with "none" in their place.
    """
    # Only text up to the last ")" can match; an open rest would be rescanned.
    end = css.rfind(")") + 1
    return FOREIGN_CSS_URL.sub("none", css[:end]) + css[end:]


def _strip_attributes(element: ElementTree.Element) -> None:
    """Remove the references of one element that leave the document.

    Args:
        element: Any element of the tree, changed in place.

    Returns:
        None.
    """
    for name in list(element.attrib):  # copy: entries are deleted
        value = element.attrib[name]  # attribute content
        local = name.rsplit("}", 1)[-1].lower()  # without namespace
        if local == "href":  # image, use, feImage ...
            target = value.strip()  # leading blanks are legal
            if not (target.startswith("#") or RASTER_DATA_URL.match(target)):
                del element.attrib[name]  # file path or URL
        elif local == "base":  # xml:base would rebase references
            del element.attrib[name]
        elif CSS_URL_CALL.search(value):  # paint, filter, style
            element.attrib[name] = _drop_foreign_urls(value)


def _strip_external(root: ElementTree.Element) -> None:
    """Remove every reference that leaves the document.

    Args:
        root: Parsed SVG root, changed in place.

    Returns:
        None.
    """
    for element in root.iter():  # the whole tree
        _strip_attributes(element)
        if element.tag.endswith("style") and element.text:  # CSS block
            sheet = re.sub(r"@import[^;]*;?", "", element.text)  # no imports
            element.text = _drop_foreign_urls(sheet)


def _length_px(text: str | None) -> float | None:
    """Convert an SVG length to pixels.

    Args:
        text: Attribute value such as ``120mm``.

    Returns:
        Pixels, or None for missing or relative lengths.
    """
    match = LENGTH.match(text or "")  # percent and em do not match
    if not match:  # caller falls back to the viewBox
        return None
    try:  # "1e+" passes the pattern but is no number
        value = float(match.group(1)) * UNIT_PX[match.group(2)]
    except ValueError:  # treat as missing
        return None
    return value if 0 < value < 1e7 else None


def _numbers_among(texts: list[str]) -> list[float]:
    """The texts that are numbers. Args: texts. Returns: their values."""
    numbers = []
    for text in texts:  # other words are the renderer's business
        try:  # "nan" and "inf" count as numbers here
            numbers.append(float(text))
        except ValueError:  # not a number at all
            continue
    return numbers


def _require_finite(*sizes: float) -> None:
    """Refuse numbers no drawing has. Args: sizes. Returns: None, or raises."""
    if not all(math.isfinite(size) for size in sizes):
        raise ReliefError("image_unreadable", "SVG size is not finite")


def _size_to_raster(root: ElementTree.Element) -> tuple[int, int]:
    """Set the root size so the long side has the raster resolution.

    Args:
        root: SVG root; width, height and viewBox are written.

    Returns:
        (width, height) in pixels.
    """
    width = _length_px(root.get("width"))  # intrinsic size, if any
    height = _length_px(root.get("height"))
    # Five parts show that there are too many; a million would fill memory.
    box = (root.get("viewBox") or "").replace(",", " ").split(maxsplit=4)
    if len(box) == 4:  # the viewBox supplies missing sizes
        try:  # hostile values end as unreadable
            box_width, box_height = float(box[2]), float(box[3])
        except ValueError as error:
            raise ReliefError("image_unreadable", "bad viewBox") from error
        _require_finite(box_width, box_height, *_numbers_among(box[:2]))
        if box_width <= 0 or box_height <= 0:  # nothing to show
            raise ReliefError("image_unreadable", "empty viewBox")
        width = width or (height * box_width / box_height if height else None)
        height = height or (width * box_height / box_width if width else None)
        width, height = width or box_width, height or box_height
    if not width or not height:  # no way to know the drawing area
        raise ReliefError("image_unreadable", "SVG without size")
    if len(box) != 4:  # keep the drawing when the size is changed
        root.set("viewBox", f"0 0 {width} {height}")
    scale = settings.SVG_RASTER_PX / max(width, height)  # long side fits
    # Extreme ratios overflow here, although every written number was finite.
    _require_finite(width, height, scale)
    pixels = (round(width * scale), round(height * scale))
    if min(pixels) < settings.MIN_INPUT_PX:  # extreme strip
        raise ReliefError("image_too_small", "SVG is too narrow")
    root.set("width", str(pixels[0]))  # render 1:1 at this size
    root.set("height", str(pixels[1]))
    return pixels


def _parse_tree(plain: bytes) -> ElementTree.Element:
    """Build the tree of a document that has passed the bounds.

    Args:
        plain: Plain SVG bytes.

    Returns:
        The root element; comments are never seen by the builder.
    """
    builder = ElementTree.TreeBuilder()
    # No comment method: after each comment the text would be joined anew.
    target = SimpleNamespace(
        start=builder.start, end=builder.end, data=builder.data, close=builder.close
    )
    parser = ElementTree.XMLParser(target=target)  # noqa: S314 - bounded before
    try:  # what the scan lets pass and this parser does not
        parser.feed(plain)
        return parser.close()
    except (ElementTree.ParseError, ValueError, LookupError) as error:
        raise ReliefError("image_unreadable", "broken SVG") from error


def _sanitised_tree(data: bytes) -> ElementTree.Element:
    """Parse, clean and resize an uploaded SVG.

    Args:
        data: File content, maybe gzip compressed.

    Returns:
        Root element of a drawing that is safe to render.
    """
    try:  # broken gzip streams raise OSError subclasses
        plain = _unpack(data)
    except (OSError, EOFError) as error:
        raise ReliefError("image_unreadable", "broken svgz") from error
    if len(plain) > settings.MAX_SVG_BYTES:  # also after unpacking
        raise ReliefError("image_too_large", "SVG file too large")
    _refuse_hostile(plain)  # before the tree is built
    root = _parse_tree(plain)
    if root.tag.rsplit("}", 1)[-1] != "svg":  # some other XML
        raise ReliefError("image_unreadable", "no SVG root element")
    _strip_external(root)  # cut every outside link
    _size_to_raster(root)  # fixed raster resolution
    cheapen_filters(root)  # needs the viewBox that now exists
    return root


def _written(root: ElementTree.Element) -> str:
    """Serialise a sanitised tree. Args: root. Returns: SVG text."""
    ElementTree.register_namespace("", SVG_NAMESPACE)  # keep it readable
    ElementTree.register_namespace("xlink", XLINK_NAMESPACE)
    return ElementTree.tostring(root, encoding="unicode")


def sanitise_svg(data: bytes) -> str:
    """Turn an upload into the text that the renderer gets.

    Args:
        data: File content, maybe gzip compressed.

    Returns:
        SVG text that is safe to render.
    """
    return _written(_sanitised_tree(data))


def _render_here(text: str) -> bytes:
    """Render a drawing without filters. Args: SVG text. Returns: PNG bytes."""
    try:  # the Rust renderer may also panic
        png = resvg_py.svg_to_bytes(svg_string=text)
    except (KeyboardInterrupt, SystemExit):  # never swallow a shutdown
        raise
    except BaseException as error:  # PanicException is no Exception
        raise ReliefError("image_unreadable", "SVG render failed") from error
    return bytes(png)


def rasterise_svg(data: bytes) -> tuple[bytes, bool]:
    """Render an uploaded SVG to PNG.

    Args:
        data: File content.

    Returns:
        (PNG bytes with the long side at the raster resolution, True when the
        effects of the drawing had to be left out).
    """
    root = _sanitised_tree(data)  # safe and correctly sized
    text = _written(root)
    # CSS filter functions work without a filter element, so the word decides.
    if "filter" not in text:
        return _render_here(text), False
    png = render_limited(text, render.RENDER_CPU_SECONDS)
    # The usual case: the drawing is rendered as it was written.
    if png is not None:
        return png, False
    # Too expensive: the same drawing without its effects.
    remove_filters(root)
    plain_text = _written(root)
    png = render_limited(plain_text, render.PLAIN_CPU_SECONDS)
    # Then it is the drawing itself that cannot be rendered.
    if png is None:
        raise ReliefError("image_unreadable", "SVG render failed")
    # The word may only have been a name; then nothing was taken away.
    return png, plain_text != text
