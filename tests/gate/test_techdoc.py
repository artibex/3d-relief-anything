"""The generated documentation is complete, readable and without dead ends."""

from __future__ import annotations

import re  # links and anchors of the pages
import sys  # import the generator
from dataclasses import fields  # the real settings
from pathlib import Path  # repository and output

import pytest

from relief_anything.runtime.settings import Settings

# The application, to compare the pages with what it really offers.
from relief_anything.web.app import create_app

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "techdoc"))
import techdoc  # noqa: E402 - developer tool, not part of the package
from techdoc_html import COLOUR_PAIRS, COLOURS  # noqa: E402
from techdoc_repo import REPOSITORY_URL  # noqa: E402

# Links and anchors as the generator writes them.
HREF = re.compile(r'href="([^"]+)"')
ANCHOR = re.compile(r' id="([^"]+)"')
MINIMUM_CONTRAST = 7.0  # enhanced level of the accessibility guidelines
# Home folders must not appear; /opt and /tmp are paths inside the container.
PRIVATE_PATH = re.compile(r"/home/(?!\w*\b(?:user|runner)\b)\w+|/Users/\w+")


@pytest.fixture(scope="module")
def site(tmp_path_factory) -> dict[str, str]:
    """The built site. Args: factory. Returns: file name -> HTML."""
    out = tmp_path_factory.mktemp("site")
    techdoc.write_site(techdoc.build_model(ROOT), out)
    # Keys are paths relative to the site, as links use them.
    return {
        str(path.relative_to(out)): path.read_text() for path in out.rglob("*.html")
    }


def linked_page(name: str, target: str) -> str:
    """The page a relative link leads to.

    Args: name of the linking page; target of the link. Returns: page name.
    """
    resolved = Path(name).parent / target if target else Path(name)
    parts = []
    # "python/../api.html" has to become "api.html".
    for part in resolved.parts:
        parts = parts[:-1] if part == ".." else [*parts, part]
    return "/".join(parts)


def check_link(site: dict, name: str, href: str) -> None:
    """One link leads to an existing page, anchor or file.

    Args: site; name of the linking page; href. Returns: nothing.
    """
    # Links to GitHub name a file that has to exist in this checkout.
    if href.startswith(REPOSITORY_URL):
        source = href.split("/blob/", 1)[1].split("/", 1)[1]
        assert (ROOT / source).is_file(), f"{name}: {href}"
        return
    # Everything else stays inside the site.
    target, _, anchor = href.partition("#")
    page_name = linked_page(name, target)
    assert page_name in site, f"{name}: {href}"
    # An anchor has to be an id of the target page.
    if anchor:
        assert anchor in ANCHOR.findall(site[page_name]), f"{name}: {href}"


def test_every_link_leads_somewhere(site):
    """Internal pages and anchors exist; files on GitHub exist in the checkout."""
    checked = 0
    for name, page in site.items():
        for href in HREF.findall(page):
            check_link(site, name, href)
            # Counted to prove that links were found at all.
            checked += 1
    # A site without links would pass as well.
    assert checked > 200


def test_no_private_paths(site):
    """Nothing about the machine that built the pages."""
    for name, page in site.items():
        assert not PRIVATE_PATH.search(page), name
        assert str(ROOT) not in page, name


def test_pages_list_all_routes_and_settings(site):
    """What the service offers is what the pages show."""
    app = create_app(Settings(data_dir=Path("unused")))
    # The routes the running application really has.
    routes = {
        f"{method.upper()} {path}"
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }
    assert routes, "the application reports no routes"
    shown = set(re.findall(r"<code>((?:GET|POST|DELETE|PUT|PATCH) [^<]+)</code>",
                           site["api.html"]))  # fmt: skip
    # Both directions: nothing missing, nothing invented.
    assert shown == routes
    for item in fields(Settings):
        assert f"RELIEF_{item.name.upper()}" in site["settings.html"]


def luminance(colour: str) -> float:
    """Relative luminance of "#rrggbb". Args: colour. Returns: 0 to 1."""
    channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


@pytest.mark.parametrize(("text", "background"), COLOUR_PAIRS)
def test_colours_have_enough_contrast(text, background):
    """Every text colour on every background it is used on."""
    light = sorted([luminance(COLOURS[text]), luminance(COLOURS[background])])
    assert (light[1] + 0.05) / (light[0] + 0.05) >= MINIMUM_CONTRAST
