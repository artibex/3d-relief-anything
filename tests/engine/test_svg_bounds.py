"""Resource bounds of both SVG readers: the upload check and the engine's sanitiser.

Hostile documents run in an own interpreter with a memory and CPU time limit, so a
reader that multiplies its input fails the test instead of taking the machine down.
"""
from __future__ import annotations

import base64  # embedded pictures
import subprocess  # limited interpreter
import sys  # its path
import xml.etree.ElementTree as ElementTree  # reference for well-formed namespaces
import zlib  # hand-made PNG

import pytest  # parameters
from PIL import Image  # must stay unused by the check

from relief_anything import svg_names, svg_scan  # bounds under test
from relief_anything.contracts import ReliefError  # refusals of the engine
from relief_anything.engine.svg import sanitise_svg  # engine reader
from relief_anything.web.errors import ApiError  # refusals of the web check
from relief_anything.web.uploads import check_svg  # web reader

MB = 1024 * 1024
NS = 'xmlns="http://www.w3.org/2000/svg"'  # default namespace
BOX = 'viewBox="0 0 9 9"'  # small drawing area
MEMORY_MB = 250  # extra memory a reader may take for one document
CPU_SECONDS = 6  # generous for slow runners; the hostile originals need minutes
WALL_SECONDS = 120  # only a hang reaches this
# Runs one reader on the payload that the case code builds, under both limits.
CHILD = """
import resource, sys
from relief_anything.engine.svg import sanitise_svg
from relief_anything.web.uploads import check_svg
MB = 1024 * 1024
NS = 'xmlns="http://www.w3.org/2000/svg"'
{build}
def used(field):
    for line in open("/proc/self/status"):
        if line.startswith(field):
            return int(line.split()[1]) * 1024
data = used("VmData") + {memory} * MB
resource.setrlimit(resource.RLIMIT_DATA, (data, data))
spent = resource.getrusage(resource.RUSAGE_SELF)
limit = int(spent.ru_utime + spent.ru_stime) + 1 + {seconds}
resource.setrlimit(resource.RLIMIT_CPU, (limit, limit))
try:
    {reader}(payload.encode())
    print("ok")
except BaseException as error:
    print(getattr(error, "code", type(error).__name__))
"""
READERS = ("check_svg", "sanitise_svg")


def outcome_within_limits(reader: str, build: str) -> str:
    """Read a generated document in a limited interpreter.

    Args:
        reader: "check_svg" or "sanitise_svg".
        build: Code that assigns the document to ``payload``.

    Returns:
        "ok", the error code, the exception name, or "killed <status>".
    """
    program = CHILD.format(
        build=build, reader=reader, memory=MEMORY_MB, seconds=CPU_SECONDS
    )
    run = subprocess.run(
        [sys.executable, "-c", program],
        capture_output=True,
        text=True,
        timeout=WALL_SECONDS,
        env={"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
             "PYTHONDONTWRITEBYTECODE": "1"},
    )
    return run.stdout.strip() or f"killed {run.returncode} {run.stderr[-200:]}"


def code_of(content: str) -> str:
    """Code of the web check. Args: document. Returns: code or "ok"."""
    # A refusal is the only way out besides success.
    try:
        check_svg(content.encode())
    except ApiError as refused:
        return refused.code
    return "ok"


def engine_code_of(content: str) -> str:
    """Code of the engine's reader. Args: document. Returns: code or "ok"."""
    # Any other exception fails the test.
    try:
        sanitise_svg(content.encode())
    except ReliefError as refused:
        return refused.code
    return "ok"


def svg(body: str, declarations: str = "") -> str:
    """A small drawing. Args: body, more root attributes. Returns: document."""
    return f"<svg {NS} {BOX} {declarations}>{body}</svg>"


# Code that builds documents whose namespace URI multiplies with the names.
LONG_URI = "head = f'<svg {NS} xmlns:a=\"' + 'u' * (2 * MB) + '\">'\n"
HOSTILE = {
    "uri_times_distinct_names": LONG_URI
    + "payload = head + ''.join(f'<a:x{i}/>' for i in range(3000)) + '</svg>'",
    "uri_times_equal_names": LONG_URI
    + "payload = head + '<a:x/>' * 20_000 + '</svg>'",
    "uri_times_prefixed_attributes": LONG_URI
    + "payload = head + '<g ' + ' '.join(f'a:b{i}=\"\"' for i in range(3000)) "
    "+ '/></svg>'",
    "allowed_uri_times_many_attributes": "head = f'<svg {NS} viewBox=\"0 0 9 9\" "
    "xmlns:a=\"' + 'u' * 256 + '\">'\n"
    "payload = head + '<g ' + ' '.join(f'a:b{i}=\"\"' for i in range(380_000)) "
    "+ '/></svg>'",
}


@pytest.mark.parametrize("reader", READERS)
@pytest.mark.parametrize("name", HOSTILE)
def test_namespace_uris_cannot_multiply(reader, name):
    """R1, R3: URI length times names costs neither memory nor minutes."""
    expected = {"check_svg": ("invalid_image", "file_too_large"),
                "sanitise_svg": ("image_unreadable", "image_too_large")}
    assert outcome_within_limits(reader, HOSTILE[name]) in expected[reader]


def test_the_web_check_never_expands_names(monkeypatch):
    """R1: expat gets no namespace separator, so no URI is copied into a name."""
    options = []
    create = svg_scan.expat.ParserCreate

    def recording(*arguments, **named):
        """Note how the parser is made. Returns: the parser."""
        options.append((arguments, named))
        return create(*arguments, **named)

    # The check runs with the recording factory.
    monkeypatch.setattr(svg_scan.expat, "ParserCreate", recording)
    check_svg(svg("<g/>").encode())
    assert options == [((), {})]


@pytest.mark.parametrize("length", [256, 257])
@pytest.mark.parametrize(
    "template",
    ['<svg {ns} viewBox="0 0 9 9" xmlns:a="{uri}"><a:g/></svg>',
     '<svg xmlns="{uri}" viewBox="0 0 9 9"><g/></svg>'],
)
def test_namespace_uris_end_at_256_characters(length, template):
    """Both readers share the bound."""
    content = template.format(ns=NS, uri="u" * length)
    accepted = length == svg_names.MAX_URI_CHARS == 256
    # Upload check and engine name it with their own codes.
    assert code_of(content) == ("ok" if accepted else "invalid_image")
    assert engine_code_of(content) == ("ok" if accepted else "image_unreadable")


MALFORMED = {
    "element_prefix": svg("<a:g/>"),
    "attribute_prefix": svg('<g a:x="1"/>'),
    "prefix_of_a_closed_element": svg('<g xmlns:a="u"/><a:g/>'),
    "same_attribute_twice": svg('<g a:x="1" b:x="2"/>', 'xmlns:a="u" xmlns:b="u"'),
    "undeclared_again": svg('<g xmlns:a=""/>', 'xmlns:a="u"'),
    "xmlns_declared": svg("", 'xmlns:xmlns="u"'),
    "xml_rebound": svg("", 'xmlns:xml="u"'),
    "xml_namespace_borrowed": svg(
        "", 'xmlns:a="http://www.w3.org/XML/1998/namespace"'),
    "xmlns_namespace_borrowed": svg("", 'xmlns:a="http://www.w3.org/2000/xmlns/"'),
    "two_colons": svg("<a:b:g/>", 'xmlns:a="u"'),
    "empty_prefix": svg('<g :x="1"/>'),
    "empty_local_name": svg('<g a:="1"/>', 'xmlns:a="u"'),
    "digit_after_colon": svg('<g a:1="1"/>', 'xmlns:a="u"'),
    "separator_in_uri": svg("", 'xmlns:a="u}v"'),
}
WELL_FORMED = {
    "declared_on_the_same_element": svg('<a:g a:x="1" xmlns:a="u"/>'),
    "inherited": svg('<g><a:g/></g>', 'xmlns:a="u"'),
    "shadowed_and_restored": svg(
        '<g xmlns:a="v"><a:g/></g><a:g a:x="1" b:x="2"/>',
        'xmlns:a="u" xmlns:b="v"'),
    "default_undeclared": svg('<g xmlns=""><g/></g>'),
    "xml_prefix": svg('<text xml:space="preserve" xml:lang="de"/>'),
    "xml_declared_properly": svg(
        "", 'xmlns:xml="http://www.w3.org/XML/1998/namespace"'),
    "one_name_in_two_namespaces": svg(
        '<g x="0" a:x="1" b:x="2"/>', 'xmlns:a="u" xmlns:b="v"'),
    "two_prefixes_one_namespace": svg(
        '<g a:x="1" b:y="2"/>', 'xmlns:a="u" xmlns:b="u"'),
    "declarations_named_like_links": svg(
        "", 'xmlns:href="urn:a" xmlns:base="urn:b" xmlns:src="urn:c"'),
}


@pytest.mark.parametrize("name", MALFORMED)
def test_malformed_namespaces_end_in_a_clean_error(name):
    """Without namespace processing the check has to find these itself."""
    content = MALFORMED[name]
    with pytest.raises(ElementTree.ParseError):
        ElementTree.fromstring(content)  # noqa: S314 - own text
    assert code_of(content) == "invalid_image"
    assert engine_code_of(content) == "image_unreadable"


@pytest.mark.parametrize("name", WELL_FORMED)
def test_well_formed_namespaces_stay_accepted(name):
    """The own checks refuse nothing that the engine's parser takes."""
    content = WELL_FORMED[name]
    ElementTree.fromstring(content)  # noqa: S314 - own text
    assert code_of(content) == "ok"
    assert engine_code_of(content) == "ok"


def test_the_attributes_of_one_document_are_bounded(monkeypatch):
    """The bound counts all elements together, declarations included."""
    monkeypatch.setattr(svg_scan, "MAX_ATTRIBUTES", 5)
    # Three attributes on the root: namespace, viewBox and the extra one.
    within = svg('<g a="" b=""/>', 'id=""')
    beyond = svg('<g a="" b="" c=""/>', 'id=""')
    assert (code_of(within), engine_code_of(within)) == ("ok", "ok")
    # One attribute more is refused by both readers.
    assert code_of(beyond) == "file_too_large"
    assert engine_code_of(beyond) == "image_too_large"


@pytest.mark.parametrize("count", [1_000, 1_001])
def test_the_attributes_of_one_element_are_bounded(count):
    """The renderer compares each attribute with all before it."""
    attributes = " ".join(f'a{number}=""' for number in range(count))
    content = svg(f"<g {attributes}/>")
    # Each reader names the refusal with its own code.
    expected = ("ok", "ok") if count == 1_000 else (
        "file_too_large", "image_too_large")
    assert (code_of(content), engine_code_of(content)) == expected


def test_a_crowded_tag_is_refused_before_any_parser_runs(monkeypatch):
    """Expat would build all its attributes while nothing else can run."""
    def never(*_arguments, **_named):
        """Fail when a parser is made. Returns: nothing."""
        raise AssertionError("parsed a crowded tag")

    # Spread over lines and with both quotes, as XML allows.
    attributes = "".join(f"\n a{number} = '>'" for number in range(1_001))
    content = svg(f"<g{attributes}/>")
    monkeypatch.setattr(svg_scan.expat, "ParserCreate", never)
    assert code_of(content) == "file_too_large"


def test_many_equals_signs_in_text_are_no_crowded_tag():
    """Scripts, style sheets and embedded XML are full of them."""
    text = 'a="1" ' * 2_000
    content = svg(f"<desc><![CDATA[{text}]]></desc><g id='{'x=' * 2_000}'/>")
    assert (code_of(content), engine_code_of(content)) == ("ok", "ok")


def test_the_expanded_length_of_all_names_is_bounded(monkeypatch):
    """What the engine's tree would copy is counted, not only the names."""
    # The default namespace has 26 characters: root and one child fit.
    monkeypatch.setattr(svg_names, "MAX_EXPANDED_CHARS", 52)
    assert code_of(svg("<g/>")) == "ok"
    assert code_of(svg("<g/><g/>")) == "file_too_large"
    assert engine_code_of(svg("<g/><g/>")) == "image_too_large"


@pytest.mark.parametrize(
    ("depth", "code", "engine_code"),
    [(256, "ok", "ok"), (257, "invalid_image", "image_unreadable")],
)
def test_the_depth_bound_is_exact(depth, code, engine_code):
    """R9: 256 levels pass, the 257th does not."""
    groups = depth - 1  # the root is the first level
    content = svg("<g>" * groups + "</g>" * groups)
    assert (code_of(content), engine_code_of(content)) == (code, engine_code)


@pytest.mark.parametrize(
    "where", ['<path d="{value}"/>', "<text>{value}</text>",
              "<style>/*{value}*/</style>"])
def test_wide_text_with_many_escapes_is_refused(where):
    """Four bytes per character times "&gt;" would multiply the written tree."""
    value = ">" * (svg_scan.MAX_WIDE_GROWING + 1)
    plain = svg(where.format(value=value))
    wide = svg("<desc>\U0001F600</desc>" + where.format(value=value))
    # ASCII text of any length stays acceptable.
    assert (code_of(plain), engine_code_of(plain)) == ("ok", "ok")
    # The same text with one wide character elsewhere.
    assert code_of(wide) == "file_too_large"
    assert engine_code_of(wide) == "image_too_large"


def chunk(kind: bytes, body: bytes) -> bytes:
    """Frame one PNG chunk. Args: kind, body. Returns: bytes."""
    check = zlib.crc32(kind + body).to_bytes(4, "big")
    return len(body).to_bytes(4, "big") + kind + body + check


def png(width: int, height: int, before_header: bytes = b"") -> bytes:
    """A PNG that claims a size. Args: size, chunks before IHDR. Returns: bytes."""
    header = width.to_bytes(4, "big") + height.to_bytes(4, "big")
    header += bytes((8, 0, 0, 0, 0))
    parts = (before_header, chunk(b"IHDR", header),
             chunk(b"IDAT", zlib.compress(b"\0\0")), chunk(b"IEND", b""))
    # The signature comes before the chunks.
    return b"\x89PNG\r\n\x1a\n" + b"".join(parts)


def picture(content: bytes) -> str:
    """Image element with a data URL. Args: file. Returns: element."""
    text = base64.b64encode(content).decode()
    return svg(f'<image href="data:image/png;base64,{text}"/>')


def test_png_sizes_are_read_without_unpacking_anything(monkeypatch):
    """Thousands of compressed text chunks must not be inflated per picture."""
    def never(*_arguments, **_named):
        """Fail when Pillow is asked. Returns: nothing."""
        raise AssertionError("opened a PNG with Pillow")

    # Both sizes must come from the header bytes.
    monkeypatch.setattr(Image, "open", never)
    assert code_of(picture(png(20, 20))) == "ok"
    assert code_of(picture(png(30_000, 30_000))) == "too_many_pixels"


@pytest.mark.parametrize(
    "content",
    [png(20, 20, chunk(b"tEXt", b"a\0b")), png(0, 20), png(20, 20)[:20]],
    ids=["header_not_first", "no_width", "cut_off"],
)
def test_png_without_a_usable_header_is_refused(content):
    """The renderer needs IHDR first, so nothing else is measured."""
    assert code_of(picture(content)) == "invalid_image"


@pytest.mark.parametrize("length", [1, 2, 3])
def test_percent_escapes_survive_the_block_borders(length, monkeypatch):
    """Decoding in blocks gives the same bytes as decoding at once."""
    monkeypatch.setattr(svg_scan, "PERCENT_BLOCK", 7 + length)
    escaped = "".join(f"%{byte:02X}" for byte in png(30_000, 30_000))
    content = svg(f'<image href="data:image/png,{escaped}"/>')
    # A lost or doubled byte would break the header.
    assert code_of(content) == "too_many_pixels"


PAYLOADS = {
    # Blanks would become one object per base64 group.
    "data_url_blanks": "payload = f'<svg {NS} viewBox=\"0 0 9 9\">"
    "<image href=\"data:image/png;base64,' + 'AA ' * 1_700_000 + '\"/></svg>'",
    "data_url_percent": "payload = f'<svg {NS} viewBox=\"0 0 9 9\">"
    "<image href=\"data:image/png,' + '%41' * 1_700_000 + '\"/></svg>'",
}


@pytest.mark.parametrize("name", PAYLOADS)
@pytest.mark.parametrize("reader", READERS)
def test_long_data_urls_are_decoded_in_little_memory(reader, name, monkeypatch):
    """One object per escape or blank would take hundreds of megabytes."""
    monkeypatch.setattr(sys.modules[__name__], "MEMORY_MB", 70)
    refused = {"check_svg": "invalid_image", "sanitise_svg": "image_unreadable"}
    assert outcome_within_limits(reader, PAYLOADS[name]) == refused[reader]


def test_comments_between_text_cost_no_quadratic_time():
    """The engine's tree builder must not see them at all."""
    build = ("payload = f'<svg {NS} viewBox=\"0 0 9 9\"><style>' "
             "+ 'ab<!---->' * 580_000 + '</style></svg>'")
    assert outcome_within_limits("sanitise_svg", build) == "ok"


def test_a_view_box_of_a_million_numbers_is_not_split_up(monkeypatch):
    """A list of a million strings would take more than the limit."""
    monkeypatch.setattr(sys.modules[__name__], "MEMORY_MB", 100)
    build = ("payload = f'<svg {NS} viewBox=\"' + '11 ' * 1_700_000 + '\"/>'")
    assert outcome_within_limits("sanitise_svg", build) == "image_unreadable"


def test_text_with_comments_keeps_its_content():
    """Dropping the comments joins the text around them."""
    cleaned = sanitise_svg(svg("<style>.a{<!--x-->}</style><text>b<!---->c</text>")
                           .encode())
    assert ".a{}" in cleaned and ">bc<" in cleaned and "<!--" not in cleaned
