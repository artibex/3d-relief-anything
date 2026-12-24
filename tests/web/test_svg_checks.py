"""SVG uploads: real-world headers stay accepted, hostile documents are refused."""
from __future__ import annotations

import base64  # embedded pictures
import io  # pictures in memory
import subprocess  # a hang must not take pytest down
import sys  # own interpreter for the hang probes
import threading  # parallel uploads
import time  # keep one scan running
import xml.etree.ElementTree as ElementTree  # read what the engine kept
import zlib  # hand-made PNG without the pixel memory
from collections import Counter  # elements of a drawing

import pytest  # parameters
from PIL import Image  # one picture of every accepted type

# What is under test: both readers of an uploaded SVG.
from relief_anything.contracts import ReliefError
from relief_anything.engine import settings as engine_settings
from relief_anything.engine.svg import sanitise_svg

# The web side of the same check.
from relief_anything.web.errors import ApiError
from relief_anything.web.uploads import check_svg, sniff_kind

HANG_SECONDS = 20  # the checks need milliseconds; only a hang reaches this
NS = 'xmlns="http://www.w3.org/2000/svg"'  # default namespace
XLINK = 'xmlns:xlink="http://www.w3.org/1999/xlink"'  # old link attribute
BOX = 'viewBox="0 0 100 100"'  # drawing area of the small samples
RECT = '<rect width="60" height="60" fill="#102080"/>'  # something to see
PLAIN = f"<svg {NS} {BOX}>{RECT}</svg>"  # smallest useful document
SVG11 = (
    '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
    '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">'
)


def png_bytes(width: int, height: int) -> bytes:
    """Make a PNG whose header claims a size, without holding the pixels.

    Args:
        width: Claimed width.
        height: Claimed height.

    Returns:
        PNG content with a valid header.
    """

    def chunk(kind: bytes, body: bytes) -> bytes:
        """Frame one PNG chunk. Args: kind, body. Returns: bytes."""
        check = zlib.crc32(kind + body).to_bytes(4, "big")
        return len(body).to_bytes(4, "big") + kind + body + check

    header = width.to_bytes(4, "big") + height.to_bytes(4, "big")
    # 8 bit greyscale; one short data chunk ends the header for readers.
    header += bytes((8, 0, 0, 0, 0))
    data = chunk(b"IDAT", zlib.compress(b"\0\0"))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + data + chunk(b"IEND", b"")


def image_tag(content: bytes, meta: str = "image/png;base64") -> str:
    """Embed a picture as a data URL.

    Args:
        content: Picture file.
        meta: Media type and encoding of the URL.

    Returns:
        An image element.
    """
    text = base64.b64encode(content).decode()
    # Editors break long base64 text into lines.
    lines = "\n".join(text[at : at + 76] for at in range(0, len(text), 76))
    return f'<image width="9" height="9" href="data:{meta},{lines}"/>'


ACCEPTED = {
    "inkscape": (
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
        "<!-- Created with Inkscape (http://www.inkscape.org/) -->\n\n"
        f'<svg {NS} {XLINK} xmlns:svg="http://www.w3.org/2000/svg" '
        'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
        'xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd" '
        'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
        f'width="210mm" height="297mm" {BOX} sodipodi:docname="arms.svg">'
        '<sodipodi:namedview inkscape:zoom="1.2"/><metadata><rdf:RDF>'
        '<rdf:Description rdf:about=""/></rdf:RDF></metadata>'
        f'<g inkscape:label="Layer 1">{RECT}</g></svg>'
    ),
    "illustrator_doctype": (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!-- Generator: Adobe Illustrator 27.0, SVG Export Plug-In  -->\n"
        f"{SVG11}\n"
        f'<svg version="1.1" id="Layer_1" {NS} {XLINK} x="0px" y="0px" {BOX} '
        f'style="enable-background:new 0 0 100 100;" xml:space="preserve">{RECT}</svg>'
    ),
    "wikimedia_svg10": (
        '<?xml version="1.0"?>\n<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.0//EN" '
        f'"http://www.w3.org/TR/SVG10/DTD/svg10.dtd">\n{PLAIN}'
    ),
    "bare_doctype": f"<!DOCTYPE svg>\n{PLAIN}",
    "system_doctype": f'<!DOCTYPE svg SYSTEM "file:///no/such.dtd">\n{PLAIN}',
    "odd_dashes": (
        "<!--- heading -->\n<!-- a - b - c -->\n<!-- - -->\n<!---->\n"
        f"<!-- > <!DOCTYPE fake [ <!ATTLIST -->\n{PLAIN}"
    ),
    "byte_order_mark": f'\ufeff<?xml version="1.0" encoding="UTF-8"?>\n{PLAIN}',
    "prefixed_root": (
        '<svg:svg xmlns:svg="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<svg:rect width="60" height="60"/></svg:svg>'
    ),
    "single_quotes": (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'>"
        "<rect width='60' height='60'/></svg>"
    ),
    "processing_instructions": (
        '<?xml version="1.0"?>\n<?xml-stylesheet type="text/css" href="#s"?>\n'
        f"<?sodipodi version=1 ?>\n{PLAIN}"
    ),
    "css_in_cdata": (
        f"<svg {NS} {BOX}><defs><linearGradient id='g'/></defs><style><![CDATA["
        ".a{fill:url(#g)} .b{fill:url( '#g' )} .c{fill:url(\"#g\")}"
        ']]></style><rect class="a" width="60" height="60" filter="url(#g)"/></svg>'
    ),
    "embedded_picture": f"<svg {NS} {BOX}>{image_tag(png_bytes(16, 16))}</svg>",
    "many_elements": f"<svg {NS} {BOX}>{RECT * 20_000}</svg>",
    "nested_groups": f"<svg {NS} {BOX}>{'<g>' * 60}{RECT}{'</g>' * 60}</svg>",
}


def element_names(content: bytes | str) -> Counter:
    """Count the elements of a document. Args: content. Returns: name -> number."""
    root = ElementTree.fromstring(content)  # noqa: S314 - own samples
    return Counter(element.tag for element in root.iter())


@pytest.mark.parametrize("name", ACCEPTED)
def test_real_world_documents_stay_accepted(name):
    """Upload check and engine both take what real editors write."""
    content = ACCEPTED[name].encode("utf-8")
    assert sniff_kind(content) == "svg"
    check_svg(content)
    # The engine keeps the root and every element of the drawing.
    cleaned = sanitise_svg(content)
    root = ElementTree.fromstring(cleaned)  # noqa: S314 - from the sanitiser
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    assert element_names(cleaned) == element_names(content)


def refusal_of(content: bytes) -> str:
    """Name the code of a refused document. Args: content. Returns: code."""
    with pytest.raises(ApiError) as refused:
        check_svg(content)
    return refused.value.code


@pytest.mark.parametrize(
    "code_text",
    [
        "from relief_anything.web.uploads import sniff_kind as check\n"
        "payload = b'<!DOCTYPE' + b' ' * 400_000",
        "from relief_anything.web.uploads import check_svg as check\n"
        "payload = b'<svg fill=\"url(' + b' ' * 400_000 + b'#a)\"/>'",
        # Blanks between a number and a missing unit.
        "from relief_anything.engine.svg import sanitise_svg as check\n"
        "payload = b'<svg width=\"1' + b' ' * 400_000 + b'x\" viewBox=\"0 0 9 9\"/>'",
        # Many opening url() calls that are never closed.
        "from relief_anything.engine.svg import sanitise_svg as check\n"
        "payload = b'<svg viewBox=\"0 0 9 9\" fill=\\'' + b'url(\"#' * 200_000\n"
        "payload += b\"'/>\"",
    ],
)
def test_no_input_backtracks_without_end(code_text):
    """Patterns stay linear: a quadratic one would run for many minutes."""
    program = f"{code_text}\ntry:\n    check(payload)\nexcept Exception:\n    pass\n"
    subprocess.run([sys.executable, "-c", program], check=True, timeout=HANG_SECONDS)


@pytest.mark.parametrize(
    "subset",
    [
        '<!ATTLIST g a CDATA "AAAA">',
        "<!ELEMENT svg ANY>",
        "",
    ],
)
def test_internal_dtd_subsets_are_refused(subset):
    """A DTD can multiply one value onto every element."""
    content = f"<!DOCTYPE svg [{subset}]><svg {NS}><g/></svg>".encode()
    # Sniffed as SVG, so the user learns that the file is at fault.
    assert sniff_kind(content) == "svg"
    assert refusal_of(content) == "invalid_image"
    with pytest.raises(ReliefError):
        sanitise_svg(content)


def test_undeclared_entities_are_broken_files():
    """With an external DTD the parser would silently skip them."""
    content = f"{SVG11}<svg {NS} {BOX}><text>&nbsp;</text></svg>".encode()
    assert refusal_of(content) == "invalid_image"


def test_oversize_documents_are_refused_before_parsing(monkeypatch):
    """Five megabytes are the limit of engine and upload check alike."""
    import relief_anything.web.uploads as uploads

    def never(*_args, **_options):
        """Fail when a parser is started. Returns: nothing."""
        raise AssertionError("parsed an oversize document")

    # Any parse attempt fails the test.
    monkeypatch.setattr(uploads, "scan_svg", never)
    limit = engine_settings.MAX_SVG_BYTES
    assert limit == 5 * 1024 * 1024
    # One document just past the common limit.
    content = f"<svg {NS}>".encode() + b" " * limit + b"</svg>"
    assert refusal_of(content) == "file_too_large"


def test_parallel_uploads_are_scanned_one_after_another(monkeypatch):
    """Eight scans at once would need eight times the memory of one."""
    import relief_anything.web.uploads as uploads

    # Who is inside now, and how many were seen at each entry.
    running, most = [], []

    def slow(*_arguments):
        """Count who is inside at the same time. Returns: nothing."""
        running.append(1)
        most.append(len(running))
        # Long enough for the other threads to arrive.
        time.sleep(0.05)
        running.pop()

    monkeypatch.setattr(uploads, "scan_svg", slow)
    threads = [threading.Thread(target=check_svg, args=(PLAIN.encode(),))
               for _ in range(4)]
    # All four start before the first one is done.
    for thread in threads:
        thread.start()
    # Wait for the last one.
    for thread in threads:
        thread.join()
    assert most == [1, 1, 1, 1]


@pytest.mark.parametrize(
    ("body", "code", "engine_code"),
    [
        ("<a/>" * 200_001, "file_too_large", "image_too_large"),
        ("<g>" * 300 + "</g>" * 300, "invalid_image", "image_unreadable"),
        ("<g>" * 5_000 + "</g>" * 5_000, "invalid_image", "image_unreadable"),
    ],
)
def test_element_number_and_depth_are_bounded(body, code, engine_code):
    """Neither the check nor the engine builds an endless tree."""
    content = f"<svg {NS} {BOX}>{body}</svg>".encode()
    assert refusal_of(content) == code
    # The engine names the same document with its own codes.
    with pytest.raises(ReliefError) as refused:
        sanitise_svg(content)
    assert refused.value.code == engine_code


@pytest.mark.parametrize(
    "tags",
    [
        image_tag(png_bytes(30_000, 30_000)),
        image_tag(png_bytes(5_000, 5_000)) * 2,
        image_tag(png_bytes(30_000, 30_000), "image/png; BASE64"),
    ],
)
def test_embedded_pictures_count_against_the_pixel_limit(tags):
    """A data URL must not slip a huge raster past the limit."""
    content = f"<svg {NS} {BOX}>{tags}</svg>".encode()
    assert refusal_of(content) == "too_many_pixels"
    # The command line has no upload check, so the engine counts too.
    with pytest.raises(ReliefError) as refused:
        sanitise_svg(content)
    assert refused.value.code == "image_too_large"


def test_the_pixel_limit_of_the_server_applies_to_embedded_pictures():
    """RELIEF_MAX_PIXELS bounds them like an uploaded raster file."""
    content = f"<svg {NS} {BOX}>{image_tag(png_bytes(20, 20))}</svg>".encode()
    # Exactly at the limit still passes.
    check_svg(content, max_pixels=400)
    with pytest.raises(ApiError):
        check_svg(content, max_pixels=399)


def test_unreadable_embedded_pictures_are_refused():
    """What cannot be measured is not handed to the renderer."""
    tag = image_tag(b"not a picture at all")
    content = f"<svg {NS} {BOX}>{tag}</svg>".encode()
    assert refusal_of(content) == "invalid_image"


def picture_of(kind: str) -> bytes:
    """A small picture file. Args: media subtype. Returns: its bytes."""
    file = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 30, 40)).save(file, kind.replace("jpg", "jpeg"))
    return file.getvalue()


@pytest.mark.parametrize("kind", ["png", "jpeg", "jpg", "gif", "webp"])
def test_one_list_of_picture_types_serves_check_and_engine(kind):
    """R12, R13: what the engine renders, the upload check accepts."""
    tag = image_tag(picture_of(kind), f"image/{kind};base64")
    content = f"<svg {NS} {BOX}>{tag}</svg>".encode()
    check_svg(content)
    # The engine keeps the link for the renderer.
    assert f"data:image/{kind};base64," in sanitise_svg(content)


@pytest.mark.parametrize(
    "content",
    [
        f'<?xml version="1.0" encoding="ASCII"?><svg {NS} {BOX}>{RECT}</svg>',
        f'<svg {NS} {BOX} xml:base="">{RECT}</svg>',
    ],
    ids=["ascii_declaration", "empty_xml_base"],
)
def test_harmless_headers_of_real_files_are_accepted(content):
    """R13: both were refused although they change nothing."""
    check_svg(content.encode())
    assert "base=" not in sanitise_svg(content.encode())


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (f'<?xml version="1.0" encoding="UTF-7"?><svg {NS}/>', "invalid_image"),
        (f'<svg {NS} xml:base="file:///"/>', "svg_external_reference"),
        (f'<svg {NS}><image href="data:image/svg+xml,x"/></svg>',
         "svg_external_reference"),
    ],
    ids=["other_encoding", "xml_base", "nested_svg"],
)
def test_what_can_hide_or_reach_outside_stays_refused(content, code):
    """The wider lists of R13 open nothing else."""
    assert refusal_of(content.encode()) == code
