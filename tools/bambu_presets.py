"""Read the presets of an installed Bambu Studio and run its CLI export.

Usage: imported by ``resolve_bambu_presets.py`` and by the slicer tests.
The CLI does not resolve preset inheritance itself, so this module does:
parent (``inherits``), then every ``include`` template, then own values.
"""

from __future__ import annotations

import json  # preset files and project settings
import subprocess  # run bambu-studio
import zipfile  # read the exported project
from pathlib import Path  # preset and work folders

PROFILE_ROOT = Path("/opt/bambustudio-bin/resources/profiles/BBL")  # system presets
FLUSH_DIR = Path("/opt/bambustudio-bin/resources/flush")  # measured flush volumes
CLI = "bambu-studio"  # slicer executable on the PATH
CLI_TIMEOUT_SECONDS = 1800  # exports and slices of large meshes
SETTINGS_ENTRY = "Metadata/project_settings.config"  # key/value JSON in the 3MF
# Keys of an included template that describe the template, not a setting.
TEMPLATE_META_KEYS = ("name", "instantiation", "type", "from", "setting_id")


def preset_path(kind: str, name: str) -> Path:
    """Find a system preset file, also in vendor subfolders.

    Args: kind preset folder; name preset name.
    Returns: path of the JSON file; raises FileNotFoundError.
    """
    direct = PROFILE_ROOT / kind / f"{name}.json"  # usual location
    if direct.exists():
        return direct
    nested = sorted((PROFILE_ROOT / kind).rglob(f"{name}.json"))
    # A missing preset would silently drop settings, so it is an error.
    if not nested:
        raise FileNotFoundError(f"preset not found: {kind}/{name}")
    return nested[0]


def resolve_preset(kind: str, name: str) -> dict:
    """Load a preset with its ``inherits`` chain and ``include`` templates.

    Args: kind 'machine', 'process' or 'filament'; name preset name.
    Returns: flat dict of all settings.
    """
    preset = json.loads(preset_path(kind, name).read_text())
    parent = preset.get("inherits")
    merged = resolve_preset(kind, parent) if parent else {}
    # Includes carry the printer's own G-code and must never be skipped.
    for template in preset.get("include", []):
        included = resolve_preset(kind, template)
        # The template must not rename the preset that includes it.
        for key in TEMPLATE_META_KEYS:
            included.pop(key, None)
        merged.update(included)
    merged.update(preset)  # own values win over everything
    merged.pop("inherits", None)
    merged.pop("include", None)
    return merged


def profile_version() -> str:
    """Version of the installed vendor bundle.

    Args: none. Returns: version string of BBL.json.
    """
    index = PROFILE_ROOT.parent / "BBL.json"  # vendor index file
    return json.loads(index.read_text())["version"]


def run_cli(arguments: list[str], work_dir: Path) -> str:
    """Run bambu-studio and fail loudly on a non-zero exit code.

    Args: arguments CLI arguments; work_dir working folder.
    Returns: combined stdout and stderr.
    """
    # The CLI writes result.json into the working folder, so keep it there.
    completed = subprocess.run(  # noqa: S603 - fixed program, own arguments
        [CLI, *arguments],
        cwd=work_dir,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=CLI_TIMEOUT_SECONDS,
    )
    output = completed.stdout + completed.stderr
    # Report the end of the log, where the slicer names the reason.
    if completed.returncode != 0:
        raise RuntimeError(f"{CLI} failed ({completed.returncode}): {output[-3000:]}")
    return output


def export_project(
    work_dir: Path,
    machine: str,
    process: str,
    filament: str,
    colours: list[str],
    mesh_file: Path,
) -> dict:
    """Let the CLI write a project and return its settings.

    Args: work_dir scratch folder; machine, process, filament preset names;
    colours one hex colour per filament slot; mesh_file input STL.
    Returns: parsed Metadata/project_settings.config.
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    presets = {
        "machine": resolve_preset("machine", machine),
        "process": resolve_preset("process", process),
    }
    # One filament file per slot, differing only in the colour.
    for slot, colour in enumerate(colours):
        preset = resolve_preset("filament", filament)
        preset["filament_colour"] = [colour]
        presets[f"filament_{slot}"] = preset
    # The CLI reads resolved presets from files.
    for label, preset in presets.items():
        (work_dir / f"{label}.json").write_text(json.dumps(preset))
    filaments = ";".join(f"filament_{slot}.json" for slot in range(len(colours)))
    # No orienting and no arranging: only the settings are wanted.
    run_cli(
        [
            "--orient", "0", "--arrange", "0",
            "--load-settings", "machine.json;process.json",
            "--load-filaments", filaments,
            "--export-3mf", "export.3mf",
            "--outputdir", str(work_dir),
            str(mesh_file),
        ],
        work_dir,
    )  # fmt: skip
    with zipfile.ZipFile(work_dir / "export.3mf") as archive:
        return json.loads(archive.read(SETTINGS_ENTRY))
