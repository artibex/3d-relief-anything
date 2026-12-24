"""One set of limits: contract, schemas, engine, export, CLI, /api/config and page."""
from __future__ import annotations

import re  # slider tables of the page
from dataclasses import asdict  # palette as a request body

import pytest  # parametrised edges
from fastapi.testclient import TestClient  # the running app
from pydantic import ValidationError  # refusal of the schema

from relief_anything import cli  # command line bounds
from relief_anything.build import Backends
from relief_anything.contracts import (
    LIMITS,
    MAX_SIZES,
    PaletteColour,
    ReliefError,
    ReliefRequest,
)

# The layers under test.
from relief_anything.engine.levels import check_request
from relief_anything.export.catalogue import get_printer
from relief_anything.runtime.settings import Settings

# The service: its page, its schema and its settings.
from relief_anything.web.app import STATIC_DIR, create_app
from relief_anything.web.schemas import ReliefRequestIn

# Two colours, the least a request holds.
PALETTE = (
    PaletteColour((0, 0, 0), "#000000", 0.5, "base"),
    PaletteColour((255, 255, 255), "#FFFFFF", 0.5, "relief"),
)
# Settings that are one number of the request.
NUMBERS = tuple(
    name for name in LIMITS if name not in ("long_sides_mm", "bed_mm", "colours")
)
STEP_OUTSIDE = 0.001  # smallest step that leaves a range
# Every setting with both ends, and a value just beyond each end.
INSIDE = [
    (name, edge) for name in (*NUMBERS, "long_sides_mm") for edge in LIMITS[name]
]
OUTSIDE = [
    (name, edge + sign * STEP_OUTSIDE)
    for name in (*NUMBERS, "long_sides_mm")
    for edge, sign in zip(LIMITS[name], (-1, 1), strict=True)
]
# Command line options that check their value themselves.
CLI_OPTIONS = {
    "--size": "long_sides_mm",
    "--texture": "texture_mm",
    "--relief": "relief_scale",
    "--base": "base_mm",
    "--min-line": "min_feature_mm",
    # Layer heights of the print.
    "--first-layer": "first_layer_mm",
    "--layer": "layer_mm",
    "--parts-layer": "parts_layer_mm",
}


def request_values(name: str, value: float) -> dict:
    """Request fields with one setting changed."""
    return {name: (value,) if name == "long_sides_mm" else value}


def schema_accepts(changes: dict) -> bool:
    """Ask the API schema."""
    body = {"palette": [asdict(colour) for colour in PALETTE], **changes}
    # JSON knows lists only, the contract keeps tuples.
    for colour in body["palette"]:
        colour["merged_rgbs"] = list(colour["merged_rgbs"])
    # A refusal of pydantic is the only expected failure.
    try:
        ReliefRequestIn.model_validate(body)
    except ValidationError:
        return False
    return True


def engine_accepts(changes: dict) -> bool:
    """Ask the engine."""
    try:
        check_request(ReliefRequest(PALETTE, **changes), "swap")
    except ReliefError as error:
        # Any other code would hide a different problem.
        assert error.code == "invalid_request"
        return False
    return True


def cli_accepts(option: str, value: float) -> bool:
    """Parse one option of the build command."""
    command = ["build", "a.png", "--out", "out", option, f"{value:g}"]
    # argparse ends the program when it refuses a value.
    try:
        cli.build_parser().parse_args(command)
    except SystemExit:
        return False
    return True


def test_the_two_decided_ranges():
    """Long side and bed follow the decision of the owner."""
    assert tuple(LIMITS["long_sides_mm"]) == (20, 600)
    assert tuple(LIMITS["bed_mm"]) == (50, 1000)


def test_config_sends_exactly_the_contract_limits(tmp_path):
    """The page learns every bound from the server."""
    backends = Backends("fake_engine", "fake_export")
    with TestClient(create_app(Settings(data_dir=tmp_path), backends)) as client:
        sent = client.get("/api/config").json()["limits"]
    # JSON turns every range into a list.
    assert sent == {name: list(bounds) for name, bounds in LIMITS.items()}


@pytest.mark.parametrize(("name", "value"), INSIDE)
def test_schema_and_engine_accept_both_ends(name, value):
    """A value the page offers is never refused."""
    changes = request_values(name, value)
    assert schema_accepts(changes) and engine_accepts(changes)


@pytest.mark.parametrize(("name", "value"), OUTSIDE)
def test_schema_and_engine_refuse_beyond_the_ends(name, value):
    """Both layers draw the line at the same place."""
    changes = request_values(name, value)
    assert not schema_accepts(changes)
    assert not engine_accepts(changes)


def test_schema_and_engine_take_the_same_number_of_sizes():
    """One to MAX_SIZES plates per build."""
    most = tuple(20.0 + step for step in range(MAX_SIZES))
    # The full list passes; one more and none at all do not.
    for sizes, wanted in ((most, True), ((*most, 90.0), False), ((), False)):
        changes = {"long_sides_mm": sizes}
        assert schema_accepts(changes) is wanted
        assert engine_accepts(changes) is wanted


@pytest.mark.parametrize(("end", "step"), [(0, -STEP_OUTSIDE), (1, STEP_OUTSIDE)])
def test_export_and_schema_agree_on_the_bed(end, step):
    """The own printer bed has one range."""
    edge = LIMITS["bed_mm"][end]
    assert get_printer("custom", (edge, edge)).bed_mm == (edge, edge)
    assert schema_accepts({"bed_mm": [edge, edge]})
    # One step further both say no.
    with pytest.raises(ReliefError):
        get_printer("custom", (edge + step, edge + step))
    assert not schema_accepts({"bed_mm": [edge + step, edge + step]})


@pytest.mark.parametrize(("option", "name"), CLI_OPTIONS.items())
def test_cli_bounds_follow_the_contract(option, name):
    """Options with their own check use the same ends."""
    lowest, highest = LIMITS[name]
    assert cli_accepts(option, lowest) and cli_accepts(option, highest)
    # Just beyond either end the option is refused.
    assert not cli_accepts(option, lowest - STEP_OUTSIDE)
    assert not cli_accepts(option, highest + STEP_OUTSIDE)


def test_cli_offers_every_colour_count():
    """The colour choices of the command line are the range of the contract."""
    lowest, highest = (int(edge) for edge in LIMITS["colours"])
    assert cli_accepts("--colours", lowest) and cli_accepts("--colours", highest)
    # The choices are a range of the contract, so both neighbours are tried.
    assert not cli_accepts("--colours", lowest - 1)
    assert not cli_accepts("--colours", highest + 1)


def test_the_page_starts_with_the_defaults_of_the_contract():
    """A script cannot import Python, so its copies of the defaults are compared."""
    script = (STATIC_DIR / "js" / "state.js").read_text()
    printers = re.findall(r'DEFAULT_PRINTER = "(\w+)"', script)
    assert printers == [ReliefRequest.printer_id]
    # One "name: value," line per setting inside the object.
    block = script.split("export const DEFAULTS", 1)[1].split("});", 1)[0]
    copies = dict(re.findall(r'^  (\w+): "?([\w.]+)"?,', block, re.M))
    # The page calls the one long side "size_mm"; its variant list is a name.
    assert float(copies.pop("size_mm")) == ReliefRequest.long_sides_mm[0]
    assert copies.pop("variants") == "VARIANTS"
    shared = [name for name in copies if name in ReliefRequest.__dataclass_fields__]
    # Fewer would mean that the block was not read.
    assert len(shared) >= 12
    for name in shared:
        wanted = getattr(ReliefRequest, name)
        # Numbers are compared as numbers: the script writes 4 for 4.0.
        same = type(wanted)(copies[name]) == wanted
        assert same, name


def test_page_keeps_no_bounds_of_its_own():
    """Sliders and fields read their ends from /api/config."""
    scripts = "".join(
        (STATIC_DIR / "js" / name).read_text() for name in ("controls.js", "state.js")
    )
    # A number after min or max would be a second source.
    assert not re.search(r"\b(min|max):\s*[\d.]+", scripts)
    assert not re.search(r"(MIN|MAX)_COLOURS\s*=|SMALLEST_SIZE", scripts)
    # Every slider of the tables names a setting with a range.
    fields = re.findall(r'\["(\w+_mm)", "[\w-]+", [\d.]+\]', scripts)
    assert len(fields) >= 8 and set(fields) <= set(LIMITS)
