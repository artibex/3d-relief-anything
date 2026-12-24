"""References of uploaded SVG files: local ones survive, all others are cut."""
from __future__ import annotations

import pytest  # parameters
import resvg_py  # reference rendering

from relief_anything.engine.svg import sanitise_svg  # under test

ROOT = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
GRADIENT = (
    '<linearGradient id="g"><stop stop-color="#102080"/>'
    '<stop offset="1" stop-color="#ffcc00"/></linearGradient>'
)


def drawing(style: str) -> bytes:
    """A square with a style. Args: CSS declarations. Returns: SVG bytes."""
    sheet = f"<style>.c{{{style}}}</style>"
    square = '<rect class="c" width="99" height="99"/>'
    return f"{ROOT}{GRADIENT}{sheet}{square}</svg>".encode()


def rendered(document: bytes) -> bytes:
    """Pixels of a sanitised drawing. Args: SVG bytes. Returns: PNG bytes."""
    return bytes(resvg_py.svg_to_bytes(svg_string=sanitise_svg(document)))


@pytest.mark.parametrize(
    "reference", ["url('#g')", 'url("#g")', "url( '#g' )", "URL('#g')"]
)
def test_quoted_local_references_are_kept(reference):
    """Editors write quotes; without the gradient the drawing lost its colours."""
    text = sanitise_svg(drawing(f"fill:{reference}"))
    assert reference in text.replace("&quot;", '"')


@pytest.mark.parametrize("quote", ["'", '"'])
def test_a_quoted_gradient_looks_like_an_unquoted_one(quote):
    """The renderer understands both ways of writing."""
    expected = rendered(drawing("fill:url(#g)"))
    # A lost gradient would leave the square empty.
    assert expected != rendered(drawing("fill:none"))
    assert rendered(drawing(f"fill:url({quote}#g{quote})")) == expected


@pytest.mark.parametrize(
    "reference",
    [
        "url(a.svg#g)",
        "url('a.svg#g')",
        "url( ' /etc/passwd')",
        "url('' #g)",
        'url("http://example.org/#g")',
        "url(\n'file:///a#g')",
    ],
)
def test_references_to_the_outside_are_cut(reference):
    """Quotes and blanks do not hide a foreign address."""
    text = sanitise_svg(drawing(f"fill:{reference}"))
    assert "url" not in text
    assert "fill:none" in text
