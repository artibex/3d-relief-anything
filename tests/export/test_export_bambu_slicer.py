"""Slice the written Bambu projects with the installed Bambu Studio.

Proves for every Bambu printer and variant, with several plates: clean
slice without warning or support, the intended filament on every layer and
part, the change heights, the printer's own machine G-code, moves outside
the bed only where the printer's templates have them, and a prime tower on
the bed beside the model. Skipped only when bambu-studio is missing.
"""

from __future__ import annotations

import json  # result.json of the slicer
import shutil  # find the slicer
import sys  # import the developer tools
from pathlib import Path  # files

# Test helpers of this folder.
import pytest
from export_files import settings
from export_gcode import Scan, outside_moves, scan
from export_models import BASE_MM, STEP_MM, stepped_model

# The package under test.
from relief_anything.contracts import VariantModel
from relief_anything.export import get_printer, write_variant

# Catalogue and layout give the expectations.
from relief_anything.export.bambu_settings import load_template
from relief_anything.export.catalogue import get_spec
from relief_anything.export.layout import require_placement

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import bambu_presets  # noqa: E402 - developer tool, not part of the package
from resolve_bambu_presets import PRINTERS, write_cube  # noqa: E402

pytestmark = [
    pytest.mark.slicer,
    pytest.mark.skipif(
        shutil.which(bambu_presets.CLI) is None,
        reason="bambu-studio is missing: the Bambu projects cannot be sliced",
    ),
]

VARIANTS = [("two", 2), ("swap", 5), ("parts", 4)]
# Eight filaments on three plates, on the printers with special bed shapes.
EXTRA = [
    (key, variant, 8)
    for key in ("p2s", "a1mini", "x1c", "h2d")
    for variant in ("swap", "parts")
]
CASES = [(key, *variant) for key in PRINTERS for variant in VARIANTS] + EXTRA
GCODE_KEYS = ("machine_start_gcode", "change_filament_gcode", "machine_end_gcode")
# Project settings the application sets on purpose.
INTENDED_DIFFERENCES = {
    "curr_bed_type",
    "different_settings_to_system",
    "enable_support",
    "support_type",
    "extruder_nozzle_stats",
}
TOLERANCE_MM = 0.15  # line centres this close to a colour border may be either


def _sizes(key: str, count: int) -> tuple[float, ...]:
    """Long sides of the test plates. Args: printer key; count. Returns: mm."""
    large = 100.0 if key == "a1mini" else 150.0
    sizes = (large, 80.0)
    return (*sizes, 50.0) if count == 8 else sizes


def _slice(project: Path) -> dict:
    """Slice all plates beside the project.

    Args: project 3MF. Returns: parsed result.json.
    """
    out = project.parent
    bambu_presets.run_cli(["--slice", "0", "--outputdir", str(out), str(project)], out)
    return json.loads((out / "result.json").read_text())


def _template_lines(machine: str) -> set[str]:
    """Comment-free lines of all G-code templates of a printer.

    Args: machine preset name. Returns: set of lines.
    """
    # These lines are the only ones allowed to leave the bed.
    lines = set()
    # Every G-code block of machine and includes.
    for name, value in bambu_presets.resolve_preset("machine", machine).items():
        if name.endswith("gcode") and isinstance(value, str):
            lines |= {" ".join(row.split(";")[0].split()) for row in value.splitlines()}
    return lines


def _box(segments: list, offset: tuple) -> tuple[float, float, float, float]:
    """Bounding box of extrusions on the plate.

    Args: segments; offset of the nozzle. Returns: x0, y0, x1, y1.
    """
    points = [p for segment in segments for p in (segment.start, segment.end)]
    xs, ys = zip(*points, strict=True)
    return (min(xs) + offset[0], min(ys) + offset[1],
            max(xs) + offset[0], max(ys) + offset[1])  # fmt: skip


def _nozzle_offset(project: Path) -> tuple[float, float]:
    """Shift between G-code and plate coordinates (2 mm in Y on X1 and P1).

    Args: project 3MF. Returns: (x, y) to add to G-code coordinates.
    """
    first = settings(project)["extruder_offset"][0]
    return tuple(float(value) for value in first.split("x"))


def _check_layers(result: Scan, model: VariantModel) -> None:
    """Layer heights and one layer per grid step up to the top.

    Args: result scan; model. Returns: nothing.
    """
    top = BASE_MM + STEP_MM * (len(model.filaments) - 1)
    count = round((top - model.first_layer_mm) / model.layer_mm) + 1
    # No layer may be missing or added.
    expected = [model.first_layer_mm + i * model.layer_mm for i in range(count)]
    assert result.layers == pytest.approx(expected, abs=1e-3)


def _check_bands(result: Scan, model: VariantModel) -> None:
    """Every layer prints with the filament of its height band.

    Args: result scan; model layer variant. Returns: nothing.
    """
    used = {}
    # Collect the tools of every layer.
    for segment in result.of("model"):
        used.setdefault(segment.z, set()).add(segment.tool)
    # Every layer has model extrusions.
    assert sorted(used) == pytest.approx(result.layers)
    for height, tools in used.items():
        passed = [c for c in model.colour_changes if height >= c.print_z_mm - 1e-3]
        wanted = passed[-1].filament_index if passed else 0
        # The band decides the only allowed filament.
        assert tools == {wanted}, f"layer at {height}"
    changes = [z for z, _ in result.changes if z > model.first_layer_mm + 1e-3]
    assert changes == pytest.approx([c.print_z_mm for c in model.colour_changes])


def _check_parts(
    result: Scan,
    model: VariantModel,
    corner: tuple[float, float],
    size: tuple[float, float],
) -> None:
    """Every extrusion uses the filament of the part it lies in.

    Args: result scan; model parts variant; corner of the model in G-code
    coordinates; size (width, depth). Returns: nothing.
    """
    count = len(model.filaments)
    step = min(size) / (2 * count + 2)  # ring width of the test model
    used, wrong = {}, []
    for segment in result.of("model"):
        # Position of the line middle inside the model.
        x_mm = (segment.start[0] + segment.end[0]) / 2 - corner[0]
        y_mm = (segment.start[1] + segment.end[1]) / 2 - corner[1]
        inset = min(x_mm, y_mm, size[0] - x_mm, size[1] - y_mm)
        used.setdefault(segment.z, set()).add(segment.tool)
        # The base is filament 0 everywhere, above it each ring has its own.
        in_base = segment.z <= BASE_MM + 1e-3
        allowed = {0} if in_base else {
            min(max(int((inset + slack) // step), 0), count - 1)
            for slack in (-TOLERANCE_MM, TOLERANCE_MM)
        }  # fmt: skip
        if segment.tool not in allowed:
            wrong.append((segment.z, segment.tool, round(inset, 2)))
    # No line may use a foreign filament.
    assert not wrong, wrong[:5]
    for height, tools in used.items():
        middle = height - model.layer_mm / 2
        # A layer must also use every colour that reaches it.
        present = {k for k in range(1, count) if middle < BASE_MM + STEP_MM * k}
        assert tools == (present if middle > BASE_MM else {0}), f"layer {height}"


def _check_bed(
    result: Scan, key: str, corner: tuple, size: tuple, offset: tuple
) -> None:
    """Model and tower lie on the usable bed and do not touch.

    Args: result scan; key printer; corner and size of the model; offset of
    the nozzle. Returns: nothing.
    """
    spec = get_spec(get_printer(f"bambu_{key}"))
    # The dual nozzle bed starts inside its plate.
    low_x, low_y = spec.origin_mm
    high_x, high_y = low_x + spec.info.bed_mm[0], low_y + spec.info.bed_mm[1]
    # The model lands where the layout put it.
    model = _box(result.of("model"), offset)
    assert model == pytest.approx(
        (corner[0], corner[1], corner[0] + size[0], corner[1] + size[1]), abs=0.5
    )
    tower = _box(result.of("tower"), offset)
    # Nothing may hang over the usable bed.
    for box in (model, tower):
        assert box[0] >= low_x and box[1] >= low_y
        assert box[2] <= high_x and box[3] <= high_y
    apart = max(model[0] - tower[2], tower[0] - model[2],
                model[1] - tower[3], tower[1] - model[3])  # fmt: skip
    assert apart >= 2.0
    # X1 and P1 printers keep the front-left corner free for the cutter.
    blocked_x, blocked_y = spec.exclude_mm
    assert tower[0] >= blocked_x or tower[1] >= blocked_y


@pytest.mark.parametrize(("key", "variant", "count"), CASES, ids=str)
def test_bambu_studio_slices_the_project_as_intended(tmp_path, key, variant, count):
    """Real slice of a multi-plate project, checked plate by plate."""
    model = stepped_model(variant, count, _sizes(key, count))
    printer = get_printer(f"bambu_{key}")
    # The project is the first file.
    project = write_variant(model, printer, "t", tmp_path)[0].path
    report = _slice(project)
    assert report["error_string"] == "Success."
    assert len(report["sliced_plates"]) == len(model.plates)
    # Printer facts that each plate is checked against.
    spec = get_spec(printer)
    offset = _nozzle_offset(project)
    official = _template_lines(PRINTERS[key][0])
    for number, (plate, sliced) in enumerate(
        zip(model.plates, report["sliced_plates"], strict=True), start=1
    ):
        assert sliced.get("warning_message", "") == ""
        gcode = tmp_path / f"plate_{number}.gcode"
        # The manual support switch must create nothing.
        assert "; FEATURE: Support" not in gcode.read_text(errors="replace")
        result = scan(gcode)
        size = plate.size_mm[:2]
        corner = require_placement(spec, size, variant, count).model
        traced = (corner[0] - offset[0], corner[1] - offset[1])  # G-code corner
        _check_layers(result, model)
        # Colour is checked by position or by height.
        if variant == "parts":
            _check_parts(result, model, traced, size)
        else:
            _check_bands(result, model)
        # Then placement, tower and travel.
        _check_bed(result, key, corner, size, offset)
        assert outside_moves(gcode, spec.plate_mm) <= official


@pytest.mark.parametrize("key", PRINTERS)
def test_project_holds_the_printer_gcode(tmp_path, key):
    """The machine G-code equals the installed preset with its templates."""
    model = stepped_model("two", 2)
    project = write_variant(model, get_printer(f"bambu_{key}"), "t", tmp_path)[0].path
    # Compare with a fresh resolution of the preset.
    written = settings(project)
    preset = bambu_presets.resolve_preset("machine", PRINTERS[key][0])
    for name in GCODE_KEYS:
        assert written[name] == preset[name], name


@pytest.mark.parametrize("key", PRINTERS)
@pytest.mark.parametrize(("variant", "count"), [("swap", 5), ("parts", 8)], ids=str)
def test_settings_equal_the_cli_export(tmp_path, key, variant, count):
    """Key by key the project settings are what Bambu Studio itself writes."""
    model = stepped_model(variant, count, (80.0,))
    project = write_variant(model, get_printer(f"bambu_{key}"), "t", tmp_path)[0].path
    # Export the same input with the CLI.
    mine = settings(project)
    machine, layer_process, parts_process, filament = PRINTERS[key]
    theirs = bambu_presets.export_project(
        tmp_path / "cli",
        machine,
        parts_process if variant == "parts" else layer_process,
        filament,
        [f.hex for f in model.filaments],
        write_cube(tmp_path / "cube.stl"),
    )
    # The CLI keeps its default tower corner, so take over ours.
    theirs["wipe_tower_x"] = mine["wipe_tower_x"]
    theirs["wipe_tower_y"] = mine["wipe_tower_y"]
    different = {
        name for name in set(mine) | set(theirs) if mine.get(name) != theirs.get(name)
    }
    # Anything else would be a mistake in the generator.
    assert different - INTENDED_DIFFERENCES == set()
    assert set(load_template(key)["layers"]) == set(mine)
