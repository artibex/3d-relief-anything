"""The example drawings are accepted by the upload checks and render."""
from __future__ import annotations

import re  # example buttons of the page
from pathlib import Path  # example folder

import pytest  # one case per file
import resvg_py  # rasteriser of the engine

from relief_anything.web.app import STATIC_DIR
from relief_anything.web.uploads import check_svg, sniff_kind

EXAMPLES = sorted((Path(__file__).parents[2] / "examples").glob("*.svg"))


def test_there_are_example_drawings():
    """Four to five drawings ship with the project."""
    assert 4 <= len(EXAMPLES) <= 5


def test_the_page_ships_the_same_drawings():
    """examples/ is the source; the copies in the package must not drift."""
    shipped = {p.name: p.read_bytes() for p in (STATIC_DIR / "examples").iterdir()}
    assert shipped == {path.name: path.read_bytes() for path in EXAMPLES}
    page = (STATIC_DIR / "index.html").read_text()
    # Every drawing has its button, and no button points to a missing one.
    offered = sorted(re.findall(r'data-example="([^"]+)"', page))
    assert offered == [path.stem for path in EXAMPLES]


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.stem)
def test_example_passes_the_checks_and_renders(path):
    """Each file is a self-contained SVG that draws something."""
    content = path.read_bytes()
    assert sniff_kind(content) == "svg"
    check_svg(content)
    # Render like the engine would.
    png = bytes(resvg_py.svg_to_bytes(svg_string=content.decode(), width=200))
    assert png.startswith(b"\x89PNG") and len(png) > 1000
