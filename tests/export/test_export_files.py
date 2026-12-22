"""Structure of every written format, checked without any slicer."""

# Models are changed with dataclass replace.
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

# Readers for the written packages.
from export_files import (
    NS,
    all_xml_parses,
    entry,
    meshes,
    names,
    settings,
    stl_meshes,
    xml,
)

# The package under test.
from export_models import COLOURS, stepped_model

from relief_anything.contracts import Filament, ReliefError
from relief_anything.export import get_printer, write_variant
from relief_anything.export.bambu_settings import load_template

# Variants and plate sizes of the shared exports.
VARIANTS = [("two", 2), ("swap", 5), ("parts", 4), ("parts", 8)]
SIZES = (100.0, 70.0, 50.0)
CHANGES = "Metadata/custom_gcode_per_layer.xml"
PRUSA_CHANGES = "Metadata/Prusa_Slicer_custom_gcode_per_print_z.xml"


@pytest.fixture(scope="module", params=VARIANTS, ids=lambda v: f"{v[0]}{v[1]}")
def bambu(request, tmp_path_factory):
    """A three-plate P2S export of one variant."""
    variant, count = request.param
    model = stepped_model(variant, count, SIZES)
    # Written once, read by many tests.
    out = tmp_path_factory.mktemp("bambu")
    files = write_variant(model, get_printer("bambu_p2s"), "test", out)
    return model, files


@pytest.fixture(scope="module", params=VARIANTS, ids=lambda v: f"{v[0]}{v[1]}")
def prusa(request, tmp_path_factory):
    """A two-plate MK4S export of one variant."""
    variant, count = request.param
    model = stepped_model(variant, count, SIZES[:2])
    # Written once, read by many tests.
    out = tmp_path_factory.mktemp("prusa")
    files = write_variant(model, get_printer("prusa_mk4s"), "test", out)
    return model, files


def _of_kind(files, kind):
    """Paths of one kind."""
    return [f.path for f in files if f.kind == kind]


def test_bambu_printers_get_one_project_and_neutral_files(bambu):
    """One multi-plate project, one neutral 3MF per size and one STL archive."""
    model, files = bambu
    assert [f.kind for f in files] == ["bambu_3mf"] + ["generic_3mf"] * 3 + ["stl_zip"]
    # Names are safe and no partial file is left.
    assert all(f.variant == model.variant for f in files)
    assert all(f.path.exists() and f.path.name.isascii() for f in files)
    assert not list(files[0].path.parent.glob("*.part"))


def test_bambu_project_has_a_plate_and_part_filaments_per_size(bambu):
    """Plates, object parts and their extruders match the model."""
    model, files = bambu
    project = files[0].path
    assert all_xml_parses(project) >= 7
    # Plates carry the titles of the model.
    config = xml(project, "Metadata/model_settings.config")
    plates = config.findall("plate")
    assert [p.find("metadata[@key='plater_name']").get("value") for p in plates] == [
        plate.title for plate in model.plates
    ]
    objects = config.findall("object")
    # Each part keeps its filament, counted from one.
    for plate, element in zip(model.plates, objects, strict=True):
        extruders = [
            int(part.find("metadata[@key='extruder']").get("value"))
            for part in element.findall("part")
        ]
        assert extruders == [part.filament_index + 1 for part in plate.parts]


def test_bambu_plates_sit_in_the_plate_grid(bambu):
    """The build items of three plates lie in two columns and two rows."""
    _, files = bambu
    root = xml(files[0].path, "3D/3dmodel.model")
    assert root.find("core:metadata[@name='Application']", NS).text.startswith(
        "BambuStudio-"
    )
    # Offsets of the build items in the project.
    offsets = [
        [float(v) for v in item.get("transform").split()[9:11]]
        for item in root.iterfind("core:build/core:item", NS)
    ]
    stride = 256 * 1.2
    cells = [(int(x // stride), int(y // stride)) for x, y in offsets]
    assert cells == [(0, 0), (1, 0), (0, -1)]


def test_bambu_meshes_are_closed(bambu):
    """Rounded coordinates keep every part watertight."""
    model, files = bambu
    for number, plate in enumerate(model.plates, start=1):
        root = xml(files[0].path, f"3D/Objects/object_{number}.model")
        # Parsing merges equal positions, as a slicer does.
        found = list(meshes(root).values())
        assert len(found) == len(plate.parts)
        for mesh, part in zip(found, plate.parts, strict=True):
            mesh.merge_vertices()
            # No triangle may get lost in the text.
            assert mesh.is_watertight
            assert len(mesh.faces) == len(part.faces)


def test_bambu_settings_are_filled_for_the_filaments(bambu):
    """Per-filament lists, flush matrix, towers, layer heights and supports."""
    model, files = bambu
    config = settings(files[0].path)
    # Colours in slot order.
    count = len(model.filaments)
    assert config["filament_colour"] == [f.hex for f in model.filaments]
    # Every per-filament list grows with the filaments.
    strides = load_template("p2s")["per_filament"]
    assert all(len(config[key]) == n * count for key, n in strides.items())
    matrix = np.array(config["flush_volumes_matrix"], int).reshape(count, count)
    # No purge for staying, some purge for every change.
    assert (np.diag(matrix) == 0).all()
    assert (matrix[~np.eye(count, dtype=bool)] > 0).all()
    assert len(config["inherits_group"]) == count + 2
    assert len(config["different_settings_to_system"]) == count + 2
    # One tower per plate and the chosen grid.
    assert len(config["wipe_tower_x"]) == len(model.plates)
    assert float(config["layer_height"]) == model.layer_mm
    assert float(config["initial_layer_print_height"]) == model.first_layer_mm
    assert config["curr_bed_type"] == "Textured PEI Plate"
    # Changed keys are listed for Studio.
    assert (config["enable_support"], config["support_type"]) == ("1", "tree(manual)")
    assert "enable_support" in config["different_settings_to_system"][0]


def test_bambu_project_keeps_the_printer_gcode(bambu):
    """Start, change and end G-code are those of the P2S, not a generic one."""
    _, files = bambu
    config = settings(files[0].path)
    # The template was checked against the preset.
    template = load_template("p2s")["layers"]
    for key in ("machine_start_gcode", "change_filament_gcode", "machine_end_gcode"):
        assert config[key] == template[key]
    assert "P2S" in config["machine_start_gcode"][:200]


def test_bambu_colour_changes_only_for_layer_variants(bambu):
    """Layer variants change by height on every plate, parts never."""
    model, files = bambu
    project = files[0].path
    # Parts colour by object, never by height.
    if model.variant == "parts":
        assert CHANGES not in names(project)
        return
    # The same change list on every plate.
    plates = xml(project, CHANGES).findall("plate")
    assert len(plates) == len(model.plates)
    for plate in plates:
        assert plate.find("mode").get("value") == "MultiAsSingle"
        # Height, filament slot and tool change type.
        found = [
            (float(row.get("top_z")), int(row.get("extruder")), row.get("type"))
            for row in plate.findall("layer")
        ]
        assert found == [
            (c.print_z_mm, c.filament_index + 1, "2") for c in model.colour_changes
        ]


def test_neutral_3mf_colours_every_object(bambu):
    """One closed object per filament with its colour, joined in one assembly."""
    model, files = bambu
    path = _of_kind(files, "generic_3mf")[0]
    root = xml(path, "3D/3dmodel.model")
    # Colour group and base materials list all filaments.
    colours = [
        c.get("color")
        for c in root.iterfind("core:resources/material:colorgroup/material:color", NS)
    ]
    assert colours == [f.hex for f in model.filaments]
    assert len(root.findall("core:resources/core:basematerials/core:base", NS)) == len(
        colours
    )
    # Coloured meshes, then the assembly that joins them.
    objects = root.findall("core:resources/core:object", NS)
    used = [int(o.get("pindex")) for o in objects if o.get("pid")]
    assert used == list(range(len(model.filaments)))
    assert len(objects[-1].findall("core:components/core:component", NS)) == len(used)
    # One item keeps the parts together.
    assert len(root.findall("core:build/core:item", NS)) == 1
    assert all(mesh.is_watertight for mesh in meshes(root).values())


def test_stl_archive_has_one_closed_body_per_filament(bambu):
    """The STL files together have the model's volume and stack correctly."""
    model, files = bambu
    archive = _of_kind(files, "stl_zip")[0]
    solids = stl_meshes(archive, "100_mm")
    # Every body is closed on its own.
    assert len(solids) == len(model.filaments)
    assert all(mesh.is_watertight for mesh in solids.values())
    # Nothing is lost or doubled by the cutting.
    total = sum(mesh.volume for mesh in solids.values())
    expected = sum(_volume(part.vertices, part.faces) for part in model.plates[0].parts)
    assert total == pytest.approx(expected, rel=1e-5)
    if model.variant != "parts":
        ranges = [mesh.bounds[:, 2] for _, mesh in sorted(solids.items())]
        # Neighbouring bodies meet at the change height.
        for change, lower, upper in zip(
            model.colour_changes, ranges, ranges[1:], strict=False
        ):
            boundary = change.print_z_mm - model.layer_mm
            assert lower[1] == pytest.approx(boundary, abs=1e-5)
            assert upper[0] == pytest.approx(boundary, abs=1e-5)


def _volume(vertices, faces):
    """Signed volume of a closed mesh."""
    a, b, c = (vertices[np.asarray(faces)[:, i]] for i in range(3))
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6)


def test_print_notes_are_bilingual_with_layer_numbers(bambu):
    """German and English notes name heights, layers and the filament order."""
    model, files = bambu
    text = entry(_of_kind(files, "stl_zip")[0], "README.txt").decode()
    assert "Druckhinweise" in text and "Print notes" in text
    # Layer height and filament order are named.
    assert f"{model.layer_mm:g} mm" in text
    for number, filament in enumerate(model.filaments, start=1):
        assert f"{number}: {filament.name} {filament.hex}" in text
    if model.variant == "parts":
        assert "AMS/MMU" in text
    else:
        # 2.12 mm is the 17th layer of 0.2 + n x 0.12 mm.
        assert "from layer 17 (top at 2.12 mm): 2:" in text
        assert "ab Schicht 17 (Oberkante 2.12 mm): 2:" in text


def test_other_printers_get_a_prusa_project_per_size(prusa):
    """PrusaSlicer projects replace the Bambu project."""
    model, files = prusa
    assert [f.kind for f in files] == (
        ["prusa_3mf"] * 2 + ["generic_3mf"] * 2 + ["stl_zip"]
    )
    # Every project is well formed.
    for path in _of_kind(files, "prusa_3mf"):
        assert all_xml_parses(path) >= 2


def _prusa_config(path):
    """Keys of Slic3r_PE.config."""
    lines = entry(path, "Metadata/Slic3r_PE.config").decode().splitlines()
    return dict(line[2:].split(" = ", 1) for line in lines if " = " in line)


def test_prusa_project_assigns_volumes_and_filaments(prusa):
    """Triangle ranges cover the mesh and carry the filament numbers."""
    model, files = prusa
    path = _of_kind(files, "prusa_3mf")[0]
    mesh = next(iter(meshes(xml(path, "3D/3dmodel.model")).values()))
    # The ranges must be consecutive and complete.
    volumes = xml(path, "Metadata/Slic3r_PE_model.config").findall("object/volume")
    ranges = [(int(v.get("firstid")), int(v.get("lastid"))) for v in volumes]
    # First and last triangle are covered.
    assert ranges[0][0] == 0
    assert ranges[-1][1] == len(mesh.faces) - 1
    assert all(a[1] + 1 == b[0] for a, b in zip(ranges, ranges[1:], strict=False))
    # Parts use one tool each, layers a single one.
    extruders = [int(v.find("metadata[@key='extruder']").get("value")) for v in volumes]
    if model.variant == "parts":
        assert extruders == list(range(1, len(model.filaments) + 1))
    else:
        assert extruders == [1]


def test_prusa_project_holds_only_known_settings(prusa):
    """Layer heights and bed, never start or end G-code."""
    model, files = prusa
    config = _prusa_config(_of_kind(files, "prusa_3mf")[0])
    # Heights and bed, no foreign G-code.
    assert float(config["layer_height"]) == model.layer_mm
    assert float(config["first_layer_height"]) == model.first_layer_mm
    assert config["bed_shape"] == "0x0,250x0,250x210,0x210"
    assert not {"start_gcode", "end_gcode", "start_filament_gcode"} & set(config)
    # Parts need one extruder per filament.
    count = len(model.filaments)
    # Parts get a tower position instead of changes.
    if model.variant == "parts":
        assert config["nozzle_diameter"] == ",".join(["0.4"] * count)
        # Sizes PrusaSlicer reads per filament.
        assert len(config["wiping_volumes_matrix"].split(",")) == count**2
        assert config["extruder_offset"] == ",".join(["0x0"] * count)
        # Without the tower switch the filaments would be merged into one.
        assert config["wipe_tower"] == "1"
    else:
        assert config["nozzle_diameter"] == "0.4"
        assert "wipe_tower" not in config


def test_prusa_colour_changes_are_m600_for_one_extruder(prusa):
    """Layer variants carry ColorChange entries at the change heights."""
    model, files = prusa
    path = _of_kind(files, "prusa_3mf")[0]
    if model.variant == "parts":
        assert PRUSA_CHANGES not in names(path)
        # The tower position replaces the changes.
        tower = xml(path, "Metadata/Prusa_Slicer_wipe_tower_information.xml")
        assert float(tower.get("position_x")) > 0
        return
    # One colour change per band.
    root = xml(path, PRUSA_CHANGES)
    rows = root.findall("code")
    assert root.find("mode").get("value") == "SingleExtruder"
    # M600 on the single extruder at every change.
    assert [float(r.get("print_z")) for r in rows] == [
        c.print_z_mm for c in model.colour_changes
    ]
    assert {(r.get("type"), r.get("gcode"), r.get("extruder")) for r in rows} == {
        ("0", "M600", "1")
    }


def test_user_text_cannot_break_xml_or_paths(tmp_path):
    """Hostile stem, titles and names end up escaped and inside out_dir."""
    model = stepped_model("parts", 3)
    evil = '"/><x a="&\x01'
    model = replace(
        model,
        filaments=tuple(Filament(evil, hex_) for hex_ in COLOURS[:3]),
        plates=(replace(model.plates[0], title="../../" + evil),),
    )
    # Both project formats escape on their own.
    for printer in ("bambu_p2s", "prusa_mk4s"):
        files = write_variant(model, get_printer(printer), "../" + evil, tmp_path)
        for item in files:
            assert item.path.parent == tmp_path
            assert item.path.name.isascii()
            # Entries stay inside their archive.
            if item.kind != "stl_zip":
                all_xml_parses(item.path)
            else:
                assert not any(n.startswith(("/", "..")) for n in names(item.path))


def test_output_is_reproducible(tmp_path):
    """The same model gives the same bytes."""
    model = stepped_model("swap", 4)
    printer = get_printer("bambu_x1c")
    # Two runs into separate folders.
    # The root model holds the position.
    first = write_variant(model, printer, "a", tmp_path / "one")
    second = write_variant(model, printer, "a", tmp_path / "two")
    for left, right in zip(first, second, strict=True):
        assert left.path.read_bytes() == right.path.read_bytes()


def test_meshes_off_the_origin_are_moved_to_their_place(tmp_path):
    """A shifted mesh is placed like one that starts at the origin."""
    model = stepped_model("two", 2)
    plate = model.plates[0]
    moved = tuple(
        replace(p, vertices=p.vertices + np.array([50.0, -20.0, 0.0]))
        for p in plate.parts
    )
    # The same geometry, only moved.
    shifted = replace(model, plates=(replace(plate, parts=moved),))
    printer = get_printer("bambu_p2s")
    # Compare the build transforms.
    first = write_variant(model, printer, "a", tmp_path / "one")[0].path
    second = write_variant(shifted, printer, "a", tmp_path / "two")[0].path
    assert entry(first, "3D/3dmodel.model") == entry(second, "3D/3dmodel.model")


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (
            {"filaments": (Filament("a", "red"), Filament("b", "#000000"))},
            "invalid_colour",
        ),
        ({"filaments": (Filament("a", "#000000"),) * 9}, "too_many_colours"),
        ({"plates": ()}, "empty_model"),
    ],
)  # fmt: skip
def test_unusable_models_are_refused(tmp_path, change, code):
    """Bad input raises a code and writes nothing."""
    model = replace(stepped_model("two", 2), **change)
    # The error comes before any file.
    with pytest.raises(ReliefError) as error:
        write_variant(model, get_printer("bambu_p2s"), "a", tmp_path / "out")
    assert error.value.code == code
    assert not (tmp_path / "out").exists()


def test_too_large_model_writes_nothing(tmp_path):
    """The fit is checked before the first file."""
    model = stepped_model("swap", 3, (100.0, 400.0))
    # The second plate does not fit the bed.
    with pytest.raises(ReliefError) as error:
        write_variant(model, get_printer("bambu_p2s"), "a", tmp_path / "out")
    assert error.value.code == "plate_too_small"
    assert not (tmp_path / "out").exists()


def test_eight_filaments_on_every_printer(tmp_path):
    """Every catalogue entry writes a complete set of files."""
    from relief_anything.export import list_printers

    model = stepped_model("parts", 8, (60.0,))
    # Project kind follows has_full_project.
    for printer in list_printers():
        files = write_variant(model, printer, "a", tmp_path / printer.printer_id)
        assert [f.kind for f in files][-2:] == ["generic_3mf", "stl_zip"]
        assert files[0].kind == (
            "bambu_3mf" if printer.has_full_project else "prusa_3mf"
        )
