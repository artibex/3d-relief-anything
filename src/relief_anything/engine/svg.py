"""Safe rasterising of uploaded SVG files.

Usage: ``rasterise_svg(data) -> PNG bytes``. References to files or
URLs are removed before rendering, so an upload can never read the
server's disk or the network.
"""
import gzip  # .svgz uploads
import io  # bounded decompression
import re  # lengths with units
import xml.etree.ElementTree as ElementTree  # sanitising pass

import resvg_py  # renderer

from relief_anything.contracts import ReliefError  # expected failures
from relief_anything.engine import settings  # limits
from relief_anything.svg_scan import SvgRefusedError, scan_svg  # bounds before the tree

SVG_NAMESPACE = "http://www.w3.org/2000/svg"  # default namespace
XLINK_NAMESPACE = "http://www.w3.org/1999/xlink"  # old href attribute
# Embedded pictures must be raster data; nested SVG could link outside.
SAFE_DATA_URI = re.compile(r"^data:image/(png|jpe?g|gif|webp)[;,]", re.I)
# CSS may only point at elements of the same document.
FOREIGN_CSS_URL = re.compile(r"url\(\s*['\"]?(?!#)[^)]*\)", re.I)
# The unit keeps its own blanks, so a long blank run cannot backtrack.
LENGTH = re.compile(r"^\s*([0-9.eE+-]+)\s*+(?:(px|pt|pc|mm|cm|in)\s*+)?$")
# Reasons of the scanner that mean "too large"; all others are unreadable files.
SIZE_REFUSALS = ("too_many_elements", "too_many_pixels")
# Filter values beyond these cost much time and change nothing one can see.
MAX_OCTAVES = 8  # the eighth octave is already below one colour step
# Bounds of a filter region relative to the object, far beyond any wide glow.
REGION_BOUNDS = {"x": (-5.0, 5.0), "y": (-5.0, 5.0),
                 "width": (0.0, 11.0), "height": (0.0, 11.0)}
UNIT_PX = {None: 1.0, "px": 1.0, "pt": 4 / 3, "pc": 16.0, "mm": 96 / 25.4,
           "cm": 96 / 2.54, "in": 96.0}  # CSS pixels per unit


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
            if not (target.startswith("#") or SAFE_DATA_URI.match(target)):
                del element.attrib[name]  # file path or URL
        elif local == "base":  # xml:base would rebase references
            del element.attrib[name]
        elif "url(" in value.lower():  # paint, filter, style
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


def _number(text: str) -> float | None:
    """Read a number or percentage. Args: text. Returns: fraction or None."""
    share = text.strip()
    scale = 0.01 if share.endswith("%") else 1.0
    try:
        return float(share.removesuffix("%")) * scale
    except ValueError:  # the renderer ignores it, too
        return None


def _cheapen_filters(root: ElementTree.Element) -> None:
    """Cut filter values that would keep the renderer busy for minutes.

    Args:
        root: Parsed SVG root, changed in place.

    Returns:
        None.
    """
    for element in root.iter():  # the whole tree
        local = element.tag.rsplit("}", 1)[-1]  # without namespace
        if local == "feTurbulence":
            octaves = _number(element.get("numOctaves", ""))
            if octaves is not None and octaves > MAX_OCTAVES:
                element.set("numOctaves", str(MAX_OCTAVES))
        # Other units are coordinates, which the renderer clips to the canvas.
        if local != "filter" or element.get("filterUnits") == "userSpaceOnUse":
            continue
        # A referenced filter may hand down other units, so it is left alone.
        if any(name.rsplit("}", 1)[-1] == "href" for name in element.attrib):
            continue
        # Shares of the object's box; values inside the bounds stay as written.
        for name, (lowest, highest) in REGION_BOUNDS.items():
            value = _number(element.get(name, ""))
            if value is not None and not lowest <= value <= highest:
                element.set(name, str(min(max(value, lowest), highest)))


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


def _size_to_raster(root: ElementTree.Element) -> tuple[int, int]:
    """Set the root size so the long side has the raster resolution.

    Args:
        root: SVG root; width, height and viewBox are written.

    Returns:
        (width, height) in pixels.
    """
    width = _length_px(root.get("width"))  # intrinsic size, if any
    height = _length_px(root.get("height"))
    box = (root.get("viewBox") or "").replace(",", " ").split()
    if len(box) == 4:  # the viewBox supplies missing sizes
        try:  # hostile values end as unreadable
            box_width, box_height = float(box[2]), float(box[3])
        except ValueError as error:
            raise ReliefError("image_unreadable", "bad viewBox") from error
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
    pixels = (round(width * scale), round(height * scale))
    if min(pixels) < settings.MIN_INPUT_PX:  # extreme strip
        raise ReliefError("image_too_small", "SVG is too narrow")
    root.set("width", str(pixels[0]))  # render 1:1 at this size
    root.set("height", str(pixels[1]))
    return pixels


def sanitise_svg(data: bytes) -> str:
    """Parse, clean and resize an uploaded SVG.

    Args:
        data: File content, maybe gzip compressed.

    Returns:
        SVG text that is safe to render.
    """
    try:  # broken gzip streams raise OSError subclasses
        plain = _unpack(data)
    except (OSError, EOFError) as error:
        raise ReliefError("image_unreadable", "broken svgz") from error
    if len(plain) > settings.MAX_SVG_BYTES:  # also after unpacking
        raise ReliefError("image_too_large", "SVG file too large")
    _refuse_hostile(plain)  # before the tree is built
    root = ElementTree.fromstring(plain)  # noqa: S314 - no DTD subset, bounded
    if root.tag.rsplit("}", 1)[-1] != "svg":  # some other XML
        raise ReliefError("image_unreadable", "no SVG root element")
    _strip_external(root)  # cut every outside link
    _cheapen_filters(root)  # no endless renders
    _size_to_raster(root)  # fixed raster resolution
    ElementTree.register_namespace("", SVG_NAMESPACE)  # keep it readable
    ElementTree.register_namespace("xlink", XLINK_NAMESPACE)
    return ElementTree.tostring(root, encoding="unicode")


def rasterise_svg(data: bytes) -> bytes:
    """Render an uploaded SVG to PNG.

    Args:
        data: File content.

    Returns:
        PNG bytes with the long side at the raster resolution.
    """
    text = sanitise_svg(data)  # safe and correctly sized
    try:  # the Rust renderer may also panic
        png = resvg_py.svg_to_bytes(svg_string=text)
    except (KeyboardInterrupt, SystemExit):  # never swallow a shutdown
        raise
    except BaseException as error:  # PanicException is no Exception
        raise ReliefError("image_unreadable", "SVG render failed") from error
    return bytes(png)
