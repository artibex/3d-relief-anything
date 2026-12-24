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

from bambu_presets import FLUSH_DIR
from bambu_templates import PRINTERS, build_template, write_cube

OUTPUT_DIR = (  # package data written by this tool
    Path(__file__).resolve().parents[1] / "src/relief_anything/export/resources/bambu"
)
FLUSH_FILES = ("flush_data_standard.txt", "flush_data_dual_standard.txt")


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
