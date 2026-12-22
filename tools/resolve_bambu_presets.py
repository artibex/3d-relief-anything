"""Create the Bambu project templates of the export package (developer tool).

Usage: ``python tools/resolve_bambu_presets.py`` on a machine with Bambu
Studio. For every printer it lets the CLI export a small cube with one,
two and three filaments, learns from the difference which settings hold
one block per filament, and stores one compact template per printer in
``src/relief_anything/export/resources/bambu/``. The application needs no
slicer at runtime; rerun this tool after a Bambu Studio update.
"""

from __future__ import annotations

import json  # template files
import shutil  # copy the flush data
import tempfile  # scratch folder of the CLI runs
from pathlib import Path  # output folders

from bambu_presets import (
    FLUSH_DIR,
    export_project,
    profile_version,
    resolve_preset,
)

OUTPUT_DIR = (  # package data written by this tool
    Path(__file__).resolve().parents[1] / "src/relief_anything/export/resources/bambu"
)
FLUSH_FILES = ("flush_data_standard.txt", "flush_data_dual_standard.txt")

# Template key -> machine, 0.12 mm process, 0.20 mm process, PLA Basic preset.
PRINTERS = {
    "p2s": ("Bambu Lab P2S 0.4 nozzle", "0.12mm High Quality @BBL P2S",
            "0.20mm Standard @BBL P2S", "Bambu PLA Basic @BBL P2S"),
    "p1s": ("Bambu Lab P1S 0.4 nozzle", "0.12mm High Quality @BBL X1C",
            "0.20mm Standard @BBL X1C", "Bambu PLA Basic @BBL P1S 0.4 nozzle"),
    "p1p": ("Bambu Lab P1P 0.4 nozzle", "0.12mm High Quality @BBL P1P",
            "0.20mm Standard @BBL P1P", "Bambu PLA Basic @BBL P1P"),
    "x1c": ("Bambu Lab X1 Carbon 0.4 nozzle", "0.12mm High Quality @BBL X1C",
            "0.20mm Standard @BBL X1C", "Bambu PLA Basic @BBL X1C"),
    "x1e": ("Bambu Lab X1E 0.4 nozzle", "0.12mm High Quality @BBL X1C",
            "0.20mm Standard @BBL X1C", "Bambu PLA Basic @BBL X1C"),
    "a1": ("Bambu Lab A1 0.4 nozzle", "0.12mm High Quality @BBL A1",
           "0.20mm Standard @BBL A1", "Bambu PLA Basic @BBL A1"),
    "a1mini": ("Bambu Lab A1 mini 0.4 nozzle", "0.12mm High Quality @BBL A1M",
               "0.20mm Standard @BBL A1M", "Bambu PLA Basic @BBL A1M"),
    "h2d": ("Bambu Lab H2D 0.4 nozzle", "0.12mm Fine @BBL H2D",
            "0.20mm Standard @BBL H2D", "Bambu PLA Basic @BBL H2D"),
}  # fmt: skip
# Settings that depend on the filament count but are not a repeated block.
COMPUTED_KEYS = ("flush_volumes_matrix", "inherits_group",
                 "different_settings_to_system", "filament_self_index")  # fmt: skip
# G-code blocks that must survive the export unchanged.
GCODE_KEYS = ("machine_start_gcode", "change_filament_gcode", "machine_end_gcode")
CUBE_FACETS = (  # corner indices of the twelve outward triangles
    (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
    (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7),
)  # fmt: skip


def write_cube(path: Path, side_mm: float = 20.0) -> Path:
    """Write an ASCII STL cube as CLI input.

    Args: path target file; side_mm edge length.
    Returns: path.
    """
    square = ((0, 0), (side_mm, 0), (side_mm, side_mm), (0, side_mm))
    corners = [(x, y, z) for z in (0, 2) for x, y in square]  # bottom, then top
    lines = ["solid cube"]
    # One facet block per triangle; the slicer recomputes the normals.
    for triangle in CUBE_FACETS:
        lines += ["facet normal 0 0 0", "outer loop"]
        lines += [f"vertex {x} {y} {z}" for x, y, z in (corners[i] for i in triangle)]
        lines += ["endloop", "endfacet"]
    # The closing line completes the ASCII STL.
    path.write_text("\n".join([*lines, "endsolid cube"]) + "\n")
    return path


def per_filament_strides(exports: list[dict]) -> dict[str, int]:
    """Find the settings that repeat one block per filament.

    Args: exports settings of runs with 1, 2 and 3 identical filaments.
    Returns: key -> block length; raises on an unexplained difference.
    """
    one = exports[0]
    strides = {}
    for key in sorted(set().union(*exports)):
        values = [settings.get(key) for settings in exports]
        if key in COMPUTED_KEYS or values[0] == values[1] == values[2]:
            continue
        # A per-filament list must be exactly the one-filament block repeated.
        repeats = isinstance(values[0], list) and all(
            values[count - 1] == values[0] * count for count in (2, 3)
        )
        if not repeats:
            raise RuntimeError(f"unexplained filament dependency: {key} {values}")
        # The one-filament run gives the block length.
        strides[key] = len(one[key])
    return strides


def check_gcode(settings: dict, machine: str) -> None:
    """Make sure the export holds the printer's own G-code.

    Args: settings exported project settings; machine preset name.
    Returns: nothing; raises when a block differs from the preset.
    """
    preset = resolve_preset("machine", machine)
    # A missing include would swap in generic G-code.
    wrong = [key for key in GCODE_KEYS if settings[key] != preset[key]]
    if wrong:
        raise RuntimeError(f"{machine}: export lost the printer G-code {wrong}")


def build_template(key: str, work_dir: Path, mesh_file: Path) -> dict:
    """Export both processes of one printer and merge them into a template.

    Args: key template key; work_dir scratch; mesh_file cube STL.
    Returns: dict with 'layers' settings, 'parts' differences and strides.
    """
    machine, layer_process, parts_process, filament = PRINTERS[key]
    profiles, strides = {}, {}
    for profile, process in (("layers", layer_process), ("parts", parts_process)):
        exports = [  # 1, 2 and 3 filaments of the same colour
            export_project(
                work_dir / f"{key}_{profile}_{count}",
                machine,
                process,
                filament,
                ["#808080"] * count,
                mesh_file,
            )  # fmt: skip
            for count in (1, 2, 3)
        ]
        check_gcode(exports[0], machine)
        profiles[profile] = exports[0]
        strides[profile] = per_filament_strides(exports)
    # One stride table serves both processes, so they must agree.
    if strides["layers"] != strides["parts"]:
        raise RuntimeError(f"{key}: processes disagree on per-filament keys")
    # The parts process is stored as differences only.
    layers = profiles["layers"]
    differences = {
        name: value
        for name, value in profiles["parts"].items()
        if layers.get(name) != value
    }
    return {
        "machine": machine,
        "bambu_studio_version": layers["version"],
        "profile_version": profile_version(),
        "per_filament": strides["layers"],
        "layers": layers,
        "parts": differences,
    }


def notice_text(version: str, bundle: str) -> str:
    """Licence note stored beside the generated data.

    Args: version Bambu Studio version; bundle profile bundle version.
    Returns: text of the NOTICE file.
    """
    return (
        "The files in this directory are derived from Bambu Studio "
        f"{version} (profile bundle BBL {bundle}):\n"
        "resources/profiles/BBL and resources/flush.\n\n"
        "Bambu Studio is Copyright (C) Bambu Lab and contributors and is "
        "licensed under the\nGNU Affero General Public License, version 3 "
        "(AGPL-3.0). Source code and the original\nprofiles: "
        f"https://github.com/bambulab/BambuStudio (tag v{version}).\n\n"
        "They were resolved and compacted by tools/resolve_bambu_presets.py. "
        "This project is\ndistributed under AGPL-3.0-or-later, see LICENSE.\n"
    )


def main() -> None:
    """Write all templates, the flush data and the licence note.

    Args: none. Returns: nothing.
    """
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        work_dir = Path(scratch)
        # All CLI runs share one scratch folder and input cube.
        mesh_file = write_cube(work_dir / "cube.stl")
        templates = {key: build_template(key, work_dir, mesh_file) for key in PRINTERS}
    # One compact JSON per printer, sorted for readable diffs.
    for key, template in templates.items():
        text = json.dumps(template, indent=0, sort_keys=True)
        (OUTPUT_DIR / f"{key}.json").write_text(text + "\n")
        print(f"{key}: {len(template['layers'])} settings")
    # The measured purge volumes are needed at runtime.
    for name in FLUSH_FILES:
        shutil.copyfile(FLUSH_DIR / name, OUTPUT_DIR / name)
    # All templates come from the same installation.
    installed = next(iter(templates.values()))
    # The licence note names the source version.
    notice = notice_text(
        installed["bambu_studio_version"], installed["profile_version"]
    )
    (OUTPUT_DIR / "NOTICE").write_text(notice)


if __name__ == "__main__":
    main()
