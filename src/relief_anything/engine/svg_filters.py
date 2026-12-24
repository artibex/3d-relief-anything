"""Bounds on SVG filters, whose cost the file size does not show.

Usage: ``cheapen_filters(root)`` before rendering; ``remove_filters(root)`` for a
drawing whose filters exceed the render limits all the same.
"""
import re  # lengths with units and CSS declarations
import xml.etree.ElementTree as ElementTree  # the sanitised tree

XLINK_HREF = "{http://www.w3.org/1999/xlink}href"  # old link attribute
# The unit keeps its own blanks, so a long blank run cannot backtrack.
LENGTH = re.compile(r"^\s*([0-9.eE+-]+)\s*+(?:(px|pt|pc|mm|cm|in)\s*+)?$")
UNIT_PX = {None: 1.0, "px": 1.0, "pt": 4 / 3, "pc": 16.0, "mm": 96 / 25.4,
           "cm": 96 / 2.54, "in": 96.0}  # CSS pixels per unit
# Filter values beyond these cost much time and change nothing one can see.
MAX_OCTAVES = 8  # the eighth octave is already below one colour step
MAX_KERNEL_CELLS = 81  # 9 x 9; sharpen and emboss use 3 x 3
MAX_RADIUS_SHARE = 0.1  # of the drawing's long side; outlines use a fraction of it
# Bounds of a filter region relative to the object, far beyond any wide glow.
REGION_BOUNDS = {"x": (-5.0, 5.0), "y": (-5.0, 5.0),
                 "width": (0.0, 11.0), "height": (0.0, 11.0)}
# What a filter takes over from the one its href names.
INHERITED = ("filterUnits", "primitiveUnits", "x", "y", "width", "height")
MAX_HREF_STEPS = 8  # longer chains do not occur and would cost quadratic time
# What a pass-through primitive keeps of the one it replaces.
KEPT_ON_PASS_THROUGH = ("in", "result", "x", "y", "width", "height")
# The property name before its colon, also with a comment between the two.
CSS_FILTER = re.compile(r"(?<![\w-])filter(?=(?:\s|/\*[^*]*+\*/)*+:)", re.I)
NO_PROPERTY = "x-removed"  # a name CSS does not know, so it is ignored


def _local(element: ElementTree.Element) -> str:
    """Tag without namespace. Args: element. Returns: local name."""
    return element.tag.rsplit("}", 1)[-1]


def _number(text: str) -> float | None:
    """Read a number, percentage or length.

    Args:
        text: Attribute value.

    Returns:
        Fraction of a percentage, pixels of a length, or None.
    """
    share = text.strip()
    # float() refuses what only looks like a number, such as "1e+".
    try:
        if share.endswith("%"):
            return float(share[:-1]) * 0.01
        # A number with an optional absolute unit.
        match = LENGTH.match(share)
        return float(match.group(1)) * UNIT_PX[match.group(2)] if match else None
    except ValueError:  # the renderer ignores it, too
        return None


def _numbers(text: str) -> list[float]:
    """Up to two numbers of a list attribute. Args: text. Returns: values or []."""
    parts = text.replace(",", " ").split(maxsplit=2)
    values = [value for part in parts if (value := _number(part)) is not None]
    # One unreadable part spoils the list, as it does for the renderer.
    return values if len(values) == len(parts) else []


def _view_box(root: ElementTree.Element) -> tuple[float, float, float, float]:
    """The drawing area. Args: root with a viewBox. Returns: (x, y, width, height)."""
    parts = root.get("viewBox", "").replace(",", " ").split(maxsplit=4)
    left, top, width, height = (_number(part) for part in parts)
    # Only the sizes have been checked before; a broken origin counts as 0.
    return left or 0.0, top or 0.0, width or 1.0, height or 1.0


def _inherit(element: ElementTree.Element, filters: dict) -> None:
    """Write the values a filter takes over by href onto the filter itself.

    Args:
        element: Filter element, changed in place.
        filters: id -> filter element.

    Returns:
        None.
    """
    source = element
    for _step in range(MAX_HREF_STEPS):
        link = source.get("href") or source.get(XLINK_HREF) or ""
        source = filters.get(link.strip().removeprefix("#"))
        if source is None:  # no target, so nothing is taken over
            return
        # The nearest value in the chain wins over farther ones.
        for name in INHERITED:
            value = source.get(name)
            if element.get(name) is None and value is not None:
                element.set(name, value)


def _bound_region(element: ElementTree.Element, view_box: tuple) -> None:
    """Keep the region of a filter near the object or the drawing.

    Args:
        element: Filter element, changed in place.
        view_box: Drawing area, which user space units refer to.

    Returns:
        None.
    """
    user_space = element.get("filterUnits") == "userSpaceOnUse"
    left, top, width, height = view_box
    scales = {"x": (left, width), "y": (top, height),
              "width": (0.0, width), "height": (0.0, height)}
    # Each of the four values is bounded on its own.
    for name, (lowest, highest) in REGION_BOUNDS.items():
        text = element.get(name, "").strip()
        value = _number(text)
        # Missing and unreadable values mean the default region.
        if value is None:
            continue
        percent = text.endswith("%")
        # Percentages and object box units are shares already.
        origin, extent = scales[name] if user_space and not percent else (0.0, 1.0)
        share = (value - origin) / extent
        if lowest <= share <= highest:
            continue  # stays as written
        bounded = origin + min(max(share, lowest), highest) * extent
        # A bare number would be user units there.
        written = f"{bounded * 100}%" if user_space and percent else str(bounded)
        element.set(name, written)


def _bound_radius(element: ElementTree.Element, largest: float) -> None:
    """Limit the radius of feMorphology. Args: primitive; largest. Returns: None."""
    radii = _numbers(element.get("radius", ""))
    if any(radius > largest for radius in radii):
        element.set("radius", " ".join(str(min(radius, largest)) for radius in radii))


def _bound_kernel(element: ElementTree.Element) -> None:
    """Replace a feConvolveMatrix with a huge kernel by a pass-through.

    Args:
        element: Primitive, changed in place.

    Returns:
        None.
    """
    order = _numbers(element.get("order", "3"))
    # One number stands for a square kernel.
    if not order or order[0] * order[-1] <= MAX_KERNEL_CELLS:
        return
    kept = {name: value for name, value in element.attrib.items()
            if name in KEPT_ON_PASS_THROUGH}
    # The new tag stays in the namespace of the old one.
    namespace, brace, _local_name = element.tag.rpartition("}")
    element.tag = f"{namespace}{brace}feOffset"  # without offset: unchanged image
    element.attrib.clear()
    element.attrib.update(kept)
    del element[:]


def _bound_filter(element: ElementTree.Element, filters: dict, view_box: tuple) -> None:
    """Bound the region and the radii of one filter.

    Args:
        element: Filter element, changed in place.
        filters: id -> filter element.
        view_box: Drawing area.

    Returns:
        None.
    """
    _inherit(element, filters)
    _bound_region(element, view_box)
    largest = MAX_RADIUS_SHARE
    # User space radii are measured against the drawing, others against the object.
    if element.get("primitiveUnits") != "objectBoundingBox":
        largest *= max(view_box[2], view_box[3])
    # Primitives count as direct children only.
    for primitive in element:
        if _local(primitive) == "feMorphology":
            _bound_radius(primitive, largest)


def cheapen_filters(root: ElementTree.Element) -> None:
    """Cut filter values that would keep the renderer busy for minutes.

    Args:
        root: Sanitised SVG root with a viewBox, changed in place.

    Returns:
        None.
    """
    view_box = _view_box(root)
    # href names another filter by its id.
    filters = {element.get("id"): element for element in root.iter()
               if _local(element) == "filter" and element.get("id")}
    for element in root.iter():  # the whole tree
        local = _local(element)
        # One rule per element kind with an unbounded cost.
        if local == "filter":
            _bound_filter(element, filters, view_box)
        elif local == "feConvolveMatrix":
            _bound_kernel(element)
        elif local == "feTurbulence":
            octaves = _number(element.get("numOctaves", ""))
            # Further octaves are below one colour step.
            if octaves is not None and octaves > MAX_OCTAVES:
                element.set("numOctaves", str(MAX_OCTAVES))


def remove_filters(root: ElementTree.Element) -> None:
    """Take every use of a filter out of the drawing.

    Args:
        root: Sanitised SVG root, changed in place.

    Returns:
        None.
    """
    for element in root.iter():  # the whole tree
        # A reference to a missing filter would hide the element, so drop it.
        element.attrib.pop("filter", None)
        if "style" in element.attrib:
            element.set("style", CSS_FILTER.sub(NO_PROPERTY, element.attrib["style"]))
        if element.tag.endswith("style") and element.text:  # CSS block
            element.text = CSS_FILTER.sub(NO_PROPERTY, element.text)
