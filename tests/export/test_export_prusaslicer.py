"""Slice the PrusaSlicer projects with the real program.

PrusaSlicer is taken from the PATH, or from a container image named in
``RELIEF_PRUSA_SLICER_IMAGE`` (build it from
``tools/prusaslicer.Containerfile``). Without either the module is skipped.
"""

from __future__ import annotations

import os  # image name from the environment
import re  # broken coordinates
import shutil  # find the programs
import subprocess  # run the slicer
from pathlib import Path  # files

# Helpers and the package under test.
import pytest

# G-code reader and test models.
from export_gcode import scan
from export_models import stepped_model

from relief_anything.export import get_printer, write_variant

# Where PrusaSlicer comes from.
IMAGE = os.environ.get("RELIEF_PRUSA_SLICER_IMAGE", "")
NATIVE = shutil.which("prusa-slicer")
AVAILABLE = bool(NATIVE or (IMAGE and shutil.which("podman")))
# `make slicer-test` and CI set this: a missing slicer then fails instead of skipping.
REQUIRED = os.environ.get("RELIEF_REQUIRE_PRUSA_SLICER") == "1"
REPEATS = 3  # the tool change code once depended on uninitialised memory
BROKEN_MOVE = re.compile(r"[XY]-?(?:inf|nan|\d{5,})")
CASES = [("two", 2), ("swap", 8), ("parts", 4), ("parts", 8)]
PRINTERS = ["prusa_mk4s", "prusa_mini", "prusa_xl"]

pytestmark = [
    pytest.mark.slicer,
    pytest.mark.skipif(
        not AVAILABLE and not REQUIRED,
        reason="PrusaSlicer is missing: install prusa-slicer or set "
        "RELIEF_PRUSA_SLICER_IMAGE (see tools/prusaslicer.Containerfile)",
    ),
]


@pytest.fixture(autouse=True)
def slicer_present():
    """Fail where the slicer is required and nothing can run it.

    Args: none. Returns: nothing.
    """
    if not AVAILABLE:
        pytest.fail("PrusaSlicer is required here but neither program nor image exists")


def _slice(project: Path) -> None:
    """Slice one project into plain G-code beside it.

    Args: project 3MF. Returns: nothing.
    """
    target = project.with_suffix(".gcode")
    command = [NATIVE] if NATIVE else [
        "podman", "run", "--rm", "--network=none",
        "-v", f"{project.parent}:/work:Z", "-w", "/work", IMAGE, "prusa-slicer",
    ]  # fmt: skip
    arguments = ["--binary-gcode=0", "--export-gcode", "--output", target.name]
    completed = subprocess.run(  # noqa: S603 - fixed program
        [*command, *arguments, project.name],
        cwd=project.parent,
        capture_output=True,
        text=True,
        timeout=900,
    )
    assert completed.returncode == 0, completed.stdout[-2000:] + completed.stderr


@pytest.mark.parametrize("printer_id", PRINTERS)
@pytest.mark.parametrize(("variant", "count"), CASES, ids=lambda v: str(v))
def test_prusaslicer_prints_the_intended_colours(tmp_path, printer_id, variant, count):
    """Colour changes or tools arrive at the right heights, moves stay sane."""
    model = stepped_model(variant, count, (100.0,))
    files = write_variant(model, get_printer(printer_id), "t", tmp_path)
    project = next(f.path for f in files if f.kind == "prusa_3mf")
    # Slice repeatedly where the tower is involved.
    gcode = project.with_suffix(".gcode")
    # Undefined memory shows only now and then.
    for _ in range(REPEATS if variant == "parts" else 1):
        _slice(project)
        assert not BROKEN_MOVE.search(gcode.read_text(errors="replace"))
    result = scan(gcode)
    # No extrusion may leave the bed.
    bed_x, bed_y = get_printer(printer_id).bed_mm
    for segment in result.segments:
        if segment.group != "custom":
            assert all(0 <= x <= bed_x and 0 <= y <= bed_y for x, y in (
                segment.start, segment.end))  # fmt: skip
    steps = [b - a for a, b in zip(result.layers, result.layers[1:], strict=False)]
    assert result.layers[0] == pytest.approx(model.first_layer_mm)
    assert steps == pytest.approx([model.layer_mm] * len(steps))
    # Tool changes for parts, M600 for layer variants.
    if variant == "parts":
        _check_tools(result, count)
    else:
        assert result.pauses == pytest.approx(
            [c.print_z_mm for c in model.colour_changes]
        )
        assert not result.changes


def _check_tools(result, count: int) -> None:
    """Each filament is printed from the base top to its own step height.

    Args: result scan; count filaments. Returns: nothing.
    """
    heights = {}
    for segment in result.of("model"):
        heights.setdefault(segment.tool, []).append(segment.z)
    # All filaments appear.
    assert sorted(heights) == list(range(count))
    # Test model: base to 2.0 mm, colour k (from 1) up to 2.0 + 0.6 k mm.
    assert (min(heights[0]), max(heights[0])) == pytest.approx((0.2, 2.0))
    # Every column starts above the base.
    for tool in range(1, count):
        low, high = min(heights[tool]), max(heights[tool])
        assert (low, high) == pytest.approx((2.2, 2.0 + 0.6 * tool))
    assert result.of("tower"), "no wipe tower"
