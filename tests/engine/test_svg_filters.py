"""Filters of uploaded SVG files: hostile values are bounded, normal ones untouched."""
from __future__ import annotations

import xml.etree.ElementTree as ElementTree  # read the sanitised text

import pytest  # parameters
import resvg_py  # reference rendering

from relief_anything.engine import render, settings  # limits under test
from relief_anything.engine.render import render_limited  # the real second attempt
from relief_anything.engine.svg import rasterise_svg, sanitise_svg  # under test

NS = 'xmlns="http://www.w3.org/2000/svg"'  # default namespace
XLINK = 'xmlns:xlink="http://www.w3.org/1999/xlink"'  # old link attribute
ROOT = f'<svg {NS} {XLINK} viewBox="0 0 100 100" width="100" height="100">'
SHAPE = '<rect x="20" y="20" width="60" height="60" fill="#c02020" filter="url(#f)"/>'
GLOW = (
    '<filter id="f" x="-50%" y="-50%" width="200%" height="200%">'
    '<feGaussianBlur in="SourceAlpha" stdDeviation="3" result="soft"/>'
    '<feMerge><feMergeNode in="soft"/><feMergeNode in="SourceGraphic"/></feMerge>'
    "</filter>"
)
SHADOW = (
    '<filter id="f" filterUnits="userSpaceOnUse" x="0" y="0" width="100" height="100">'
    '<feMorphology operator="dilate" radius="0.2" result="wide"/>'
    '<feOffset in="wide" dx="4" dy="4"/></filter>'
)


def document(filters: str, shape: str = SHAPE) -> bytes:
    """A drawing with filters. Args: filter elements, shapes. Returns: bytes."""
    return f"{ROOT}{filters}{shape}</svg>".encode()


def cleaned(filters: str) -> dict[str, list[ElementTree.Element]]:
    """Sanitised elements. Args: filter elements. Returns: local name -> list."""
    found: dict[str, list[ElementTree.Element]] = {}
    text = sanitise_svg(document(filters))
    for element in ElementTree.fromstring(text).iter():  # noqa: S314 - own text
        found.setdefault(element.tag.rsplit("}", 1)[-1], []).append(element)
    return found


@pytest.mark.parametrize("filters", [GLOW, SHADOW], ids=["glow", "shadow"])
def test_normal_glows_and_shadows_look_the_same(filters, monkeypatch):
    """The limited interpreter renders the pixels the renderer always made."""
    # A small raster keeps the test quick on a slow runner.
    monkeypatch.setattr(settings, "SVG_RASTER_PX", 600)
    text = sanitise_svg(document(filters))
    # What was written stays as written.
    for written in ('stdDeviation="3"', 'width="200%"', 'radius="0.2"'):
        assert (written in filters) == (written in text)
    expected = bytes(resvg_py.svg_to_bytes(svg_string=text))
    # Same pixels as the renderer in this process.
    assert rasterise_svg(document(filters)) == (expected, False)


@pytest.mark.parametrize(
    ("written", "bounded"),
    [("1000", "10.0"), ("3 2000", "3.0 10.0"), ("1e9px", "10.0"), ("10", "10")],
)
def test_the_morphology_radius_is_bounded(written, bounded):
    """A tenth of the drawing is wider than any outline."""
    found = cleaned(f'<filter id="f"><feMorphology radius="{written}"/></filter>')
    assert found["feMorphology"][0].get("radius") == bounded


def test_the_radius_of_object_box_units_is_a_share_of_the_object():
    """primitiveUnits decide what a number means."""
    found = cleaned('<filter id="f" primitiveUnits="objectBoundingBox">'
                    '<feMorphology radius="5"/></filter>')
    assert found["feMorphology"][0].get("radius") == "0.1"


@pytest.mark.parametrize("order", ["700", "10", "100 2"])
def test_a_huge_convolution_kernel_becomes_a_pass_through(order):
    """Its cost grows with the square of the order."""
    found = cleaned(f'<filter id="f"><feConvolveMatrix in="SourceGraphic" result="r" '
                    f'order="{order}" kernelMatrix="1 1"/></filter>')
    assert "feConvolveMatrix" not in found
    assert found["feOffset"][0].attrib == {"in": "SourceGraphic", "result": "r"}


@pytest.mark.parametrize("order", ["3", "9", "5 5"])
def test_usual_convolution_kernels_stay(order):
    """Sharpen and emboss keep their matrix."""
    found = cleaned(f'<filter id="f"><feConvolveMatrix order="{order}" '
                    'kernelMatrix="1 1"/></filter>')
    assert found["feConvolveMatrix"][0].get("order") == order


REGION = 'x="-500" y="-500" width="1000" height="100000px"'


@pytest.mark.parametrize(
    "attributes",
    [REGION, f'href="#none" {REGION}', f'xlink:href="#missing" {REGION}'],
    ids=["plain", "href_without_target", "xlink"],
)
def test_the_region_is_bounded_also_with_href(attributes):
    """R8: any href used to switch the bound off."""
    element = cleaned(f'<filter id="f" {attributes}/>')["filter"][0]
    assert [element.get(name) for name in ("x", "y", "width", "height")] == [
        "-5.0", "-5.0", "11.0", "11.0"]


def test_an_inherited_region_is_written_out_and_bounded():
    """The values count with the units of the filter that inherits them."""
    filters = ('<filter id="base" filterUnits="userSpaceOnUse" x="-10" '
               'width="1000000" y="0" height="100"/>'
               '<filter id="middle" href="#base"/><filter id="f" href="#middle"/>')
    element = cleaned(filters)["filter"][2]
    assert element.get("filterUnits") == "userSpaceOnUse"
    # 1000000 units are cut to eleven drawing widths.
    assert (element.get("x"), element.get("width")) == ("-10", "1100.0")


def test_filters_that_name_each_other_end():
    """A loop of references is followed a few steps only."""
    cleaned('<filter id="a" href="#f"/><filter id="f" href="#a" width="9"/>')


@pytest.mark.parametrize(
    ("written", "bounded"),
    [('x="-1e6" width="2e6"', ("-500.0", "1100.0")),
     ('x="-900%" width="5000%"', ("-500.0%", "1100.0%")),
     ('x="-20" width="140"', ("-20", "140"))],
)
def test_user_space_regions_are_bounded_against_the_drawing(written, bounded):
    """R8: userSpaceOnUse used to switch the bound off."""
    element = cleaned(f'<filter id="f" filterUnits="userSpaceOnUse" {written}/>')
    found = element["filter"][0]
    # The drawing is 100 units wide.
    assert (found.get("x"), found.get("width")) == bounded


EXPENSIVE = [
    f'<rect width="10" height="10" fill="#2040a0" {how}/>'
    for how in ('filter="url(#f)"', 'style="filter:url(#f)"', 'class="c"')
]


@pytest.mark.parametrize("shape", EXPENSIVE, ids=["attribute", "style", "sheet"])
def test_a_filter_over_the_time_limit_is_left_out(shape, monkeypatch):
    """The guarantee for whatever the bounds on values cannot see."""
    monkeypatch.setattr(render, "RENDER_CPU_SECONDS", 1)
    # A radius within the bound, but ten times as large on screen: minutes of work.
    filters = ('<style>.c{filter:url(#f)}</style><filter id="f">'
               '<feMorphology operator="dilate" radius="9"/></filter>')
    scaled = f'<g transform="scale(10)">{shape}</g>'
    without = scaled.replace(shape, '<rect width="10" height="10" fill="#2040a0"/>')
    # The reference is the same drawing that never had a filter.
    plain = sanitise_svg(document("", without))
    expected = bytes(resvg_py.svg_to_bytes(svg_string=plain))
    assert rasterise_svg(document(filters, scaled)) == (expected, True)


def test_css_filter_functions_are_limited_too(monkeypatch):
    """They need no filter element at all."""
    monkeypatch.setattr(render, "RENDER_CPU_SECONDS", 1)
    shape = f'<rect width="100" height="100" filter="{"blur(30px) " * 300}"/>'
    plain = sanitise_svg(document("", '<rect width="100" height="100"/>'))
    # Three hundred blurs take far longer than the limit.
    expected = bytes(resvg_py.svg_to_bytes(svg_string=plain))
    assert rasterise_svg(document("", shape)) == (expected, True)


def test_drawings_without_filters_are_rendered_here(monkeypatch):
    """No second interpreter is started for them."""
    def never(_text):
        """Fail when the limited render is used. Returns: nothing."""
        raise AssertionError("started the limited renderer")

    monkeypatch.setattr("relief_anything.engine.svg.render_limited", never)
    assert rasterise_svg(document("", '<rect width="9" height="9"/>'))


def test_a_comment_cannot_hide_a_filter_from_the_removal(monkeypatch):
    """The second attempt really is without the filter."""
    real_render = render_limited
    attempts: list[str] = []

    def first_over_the_limit(text: str, cpu_seconds: int) -> bytes | None:
        """Fail the attempt with the filter without waiting. Returns: PNG or None."""
        attempts.append(text)
        return real_render(text, cpu_seconds) if len(attempts) > 1 else None

    monkeypatch.setattr("relief_anything.engine.svg.render_limited",
                        first_over_the_limit)
    # A cheap effect: what counts is that it shows in the pixels if it stays.
    filters = ('<style>.c{filter /* kept */ : url(#f)}</style><filter id="f">'
               '<feOffset dx="9"/></filter>')
    shape = '<rect width="40" height="40" class="c"/>'
    # The same drawing with the effect left in, and one that never had it.
    with_it = sanitise_svg(document(filters, shape))
    without = sanitise_svg(document("", '<rect width="40" height="40"/>'))
    expected = bytes(resvg_py.svg_to_bytes(svg_string=without))
    # The comparison only means something when the effect changes pixels.
    assert bytes(resvg_py.svg_to_bytes(svg_string=with_it)) != expected
    assert rasterise_svg(document(filters, shape)) == (expected, True)
