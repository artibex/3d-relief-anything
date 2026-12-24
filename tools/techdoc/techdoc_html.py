"""HTML building blocks of the techdoc site: escaping, tables, links, page frame.

Pure functions that return strings; no CDN, no JavaScript, one inline
stylesheet. Type is large and every text colour has a contrast of 7:1 or more.
"""

from __future__ import annotations

import html  # escaping

SITE_TITLE = "3D Relief Anything – technical documentation"
# Navigation of every page: (file name, label).
NAVIGATION = (
    ("index.html", "Overview"),
    ("python.html", "Python"),
    ("javascript.html", "JavaScript"),
    ("api.html", "HTTP API"),
    ("settings.html", "Settings"),
    ("compose.html", "Compose"),
    ("ci.html", "CI"),
)
# The only colours of the site; tests compute the contrast of each pair.
COLOURS = {
    "text": "#10131a",
    "page": "#ffffff",
    "panel": "#eef0f4",
    "link": "#0a3580",
    "soft": "#363c47",
    "bar": "#10131a",
    "bar_text": "#ffffff",
    "bar_active": "#ffd866",
}
# (foreground, background) as used by the stylesheet.
COLOUR_PAIRS = (
    ("text", "page"), ("text", "panel"), ("link", "page"), ("link", "panel"),
    ("soft", "page"), ("soft", "panel"), ("bar_text", "bar"), ("bar_active", "bar"),
)  # fmt: skip

STYLESHEET = """
body{{font:20px/1.6 system-ui,sans-serif;margin:0;color:{text};background:{page}}}
header{{background:{bar};color:{bar_text};padding:14px 24px}}
header a{{color:{bar_text};margin-right:24px;display:inline-block}}
header a.active{{color:{bar_active};font-weight:700}}
main{{padding:8px 24px 48px;max-width:70rem}}
a{{color:{link};text-underline-offset:3px}}
h1{{font-size:2rem}}h2{{font-size:1.5rem;margin-top:2em}}h3{{font-size:1.2rem}}
h1,h2,h3,p,li{{overflow-wrap:anywhere}}
table{{border-collapse:collapse;display:block;overflow-x:auto;margin:12px 0}}
th,td{{border:1px solid {soft};padding:8px 12px;text-align:left;vertical-align:top}}
th{{background:{panel}}}
code,pre{{font-family:ui-monospace,monospace;font-size:0.95em;background:{panel}}}
code{{padding:1px 4px;overflow-wrap:anywhere}}
td code{{overflow-wrap:normal}}
pre{{padding:12px 16px;white-space:pre-wrap;overflow-wrap:anywhere}}
.soft{{color:{soft}}}
""".format(**COLOURS)


class Raw(str):
    """Marks a string that already is HTML and must not be escaped again."""


def esc(value: object) -> str:
    """Escape a value unless it is HTML. Args: value. Returns: safe text."""
    if isinstance(value, Raw):
        return str(value)
    return "" if value is None else html.escape(str(value), quote=True)


def tag(name: str, *content: object, **attributes: str | None) -> Raw:
    """One element. Args: name; content parts; attributes. Returns: HTML."""
    rendered = "".join(
        f' {"class" if key == "css" else key}="{esc(value)}"'
        for key, value in attributes.items()
        if value is not None
    )
    inner = "".join(esc(part) for part in content)
    return Raw(f"<{name}{rendered}>{inner}</{name}>")


def join(parts: object) -> Raw:
    """Concatenate parts. Args: iterable of values. Returns: HTML."""
    return Raw("".join(esc(part) for part in parts))


def link(href: str, *content: object) -> Raw:
    """An anchor. Args: target; label parts. Returns: HTML."""
    return tag("a", *content, href=href)


def code(text: object) -> Raw:
    """Inline code. Args: text. Returns: HTML."""
    return tag("code", text)


def table(headers: list[str], rows: list[list]) -> Raw:
    """A table. Args: column titles; rows of cells. Returns: HTML."""
    head = tag("tr", *(tag("th", title) for title in headers))
    body = (tag("tr", *(tag("td", cell) for cell in row)) for row in rows)
    return tag("table", head, *body)


def render_page(title: str, body: Raw, active: str, commit: str, depth: int) -> str:
    """The complete document around a body.

    Args: title; body; active navigation file; commit shown at the end;
    depth folders below the site root. Returns: HTML text.
    """
    prefix = "../" * depth
    navigation = join(
        link_entry(prefix, name, label, name == active) for name, label in NAVIGATION
    )
    stamp = tag("p", "Generated from commit ", code(commit[:12]), css="soft")
    # One inline stylesheet, so a page works also from a file.
    head = (
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{esc(title)} – {esc(SITE_TITLE)}</title>"
        f"<style>{STYLESHEET}</style>"
    )
    # Navigation on top, the title and body below.
    frame = join([
        tag("header", navigation),
        tag("main", tag("h1", title), body, stamp),
    ])  # fmt: skip
    document = f'<!DOCTYPE html>\n<html lang="en"><head>{head}</head>\n'
    return f"{document}<body>{frame}</body>\n</html>\n"


def link_entry(prefix: str, name: str, label: str, is_active: bool) -> Raw:
    """A navigation link. Args: prefix; file; label; active flag. Returns: HTML."""
    return tag("a", label, href=prefix + name, css="active" if is_active else None)
