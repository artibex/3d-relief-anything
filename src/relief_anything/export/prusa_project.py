"""PrusaSlicer project (3MF) for Prusa and all other printers.

Usage: ``write_prusa_project(path, model, plate, spec, placement, bodies)``.

The project holds the meshes with a filament per volume, layer heights,
bed shape and, for layer variants, the changes by height as colour
changes. PrusaSlicer turns those into M600 (manual change), which works
on every single-extruder printer; with an MMU or tool changer it pauses
for the same manual change. No start or end G-code is contained.
"""

from __future__ import annotations

from collections.abc import Iterator  # chunked model file
from pathlib import Path  # target file

# Data types and the shared package writers.
from relief_anything.contracts import PlateModel, VariantModel
from relief_anything.export.archive import (
    CORE_NS,
    MODEL_ENTRY,
    XML_HEAD,
    add_entry,
    add_package_parts,
    create_archive,
)

# Bodies, printer data and mesh text.
from relief_anything.export.bodies import Body
from relief_anything.export.catalogue import PrinterSpec

# Placement, mesh text and escaping.
from relief_anything.export.layout import Placement
from relief_anything.export.mesh_xml import object_xml
from relief_anything.export.naming import xml_attribute

SLIC3R_NS = "http://schemas.slic3r.org/3mf/2017/06"  # PrusaSlicer extension
MODEL_CONFIG_ENTRY = "Metadata/Slic3r_PE_model.config"  # volumes, filaments
CONFIG_ENTRY = "Metadata/Slic3r_PE.config"  # the few settings we know
CHANGES_ENTRY = "Metadata/Prusa_Slicer_custom_gcode_per_print_z.xml"
TOWER_ENTRY = "Metadata/Prusa_Slicer_wipe_tower_information.xml"
COLOUR_CHANGE_TYPE = 0  # CustomGCode::ColorChange, printed as M600
PURGE_MM3 = "140"  # purge volume of a filament change in PrusaSlicer
NOZZLE_MM = "0.4"  # the only nozzle size the reliefs are designed for
OBJECT_ID = 1  # one object per project
VOLUME_MATRIX = "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"  # identity


def _volumes(model: VariantModel, plate: PlateModel, bodies: list[Body]) -> list:
    """Meshes of the object with their names and filaments.

    Args: model; plate; bodies colour bodies, used for the parts variant.
    Returns: list of (name, extruder, vertices, faces).
    """
    # A layer variant prints one mesh with one extruder; M600 swaps by hand.
    if model.variant != "parts":
        return [(part.name, 1, part.vertices, part.faces) for part in plate.parts]
    return [
        (
            model.filaments[body.filament_index].name,
            body.filament_index + 1,
            body.vertices,
            body.faces,
        )
        for body in bodies
    ]


def _model_file(volumes: list, placement: Placement) -> Iterator[bytes]:
    """3D/3dmodel.model with all volumes in one mesh.

    Args: volumes from _volumes; placement on the bed.
    Returns: iterator of encoded chunks.
    """
    yield (
        f'{XML_HEAD}<model unit="millimeter" xml:lang="en-US" xmlns="{CORE_NS}" '
        f'xmlns:slic3rpe="{SLIC3R_NS}">\n'
        '<metadata name="slic3rpe:Version3mf">1</metadata>\n<resources>\n'
    ).encode()
    meshes = [(vertices, faces) for _, _, vertices, faces in volumes]
    yield from object_xml(OBJECT_ID, meshes, "")
    # The single build item places the model on the bed.
    x_mm, y_mm = placement.model
    yield (
        "</resources>\n<build>\n"
        f'<item objectid="{OBJECT_ID}" transform="1 0 0 0 1 0 0 0 1 '
        f'{x_mm:.6f} {y_mm:.6f} 0"/>\n</build>\n</model>\n'
    ).encode()


def _typed_metadata(kind: str, key: str, value: object) -> str:
    """One metadata line of the model config.

    Args: kind "object" or "volume"; key; value. Returns: XML line.
    """
    return f'<metadata type="{kind}" key="{key}" value={xml_attribute(str(value))}/>\n'


def _model_config(title: str, volumes: list) -> str:
    """Metadata/Slic3r_PE_model.config: triangle range and filament per volume.

    Args: title object name; volumes from _volumes. Returns: XML text.
    """
    blocks, first_triangle = [], 0
    for name, extruder, _, faces in volumes:
        # Volumes are consecutive triangle ranges of the one mesh.
        last_triangle = first_triangle + len(faces) - 1
        blocks.append(
            f'<volume firstid="{first_triangle}" lastid="{last_triangle}">\n'
            + _typed_metadata("volume", "name", name)
            + _typed_metadata("volume", "volume_type", "ModelPart")
            + _typed_metadata("volume", "matrix", VOLUME_MATRIX)
            + _typed_metadata("volume", "extruder", extruder)
            + "</volume>\n"
        )
        first_triangle = last_triangle + 1
    return (
        f'{XML_HEAD}<config>\n<object id="{OBJECT_ID}" instances_count="1">\n'
        + _typed_metadata("object", "name", title)
        + "".join(blocks)
        + "</object>\n</config>\n"
    )


def _bed_shape(bed_mm: tuple[float, float]) -> str:
    """Rectangular bed_shape value. Args: bed_mm. Returns: text."""
    width, depth = (f"{value:g}" for value in bed_mm)
    return f"0x0,{width}x0,{width}x{depth},0x{depth}"


def _purge_matrix(count: int) -> str:
    """Purge volume for every filament pair, PrusaSlicer's default value.

    Args: count filaments. Returns: comma separated row-major matrix.
    """
    # PrusaSlicer's built-in matrix only covers five filaments and crashes above.
    return ",".join(
        "0" if row == column else PURGE_MM3
        for row in range(count)
        for column in range(count)
    )


def _config_values(
    model: VariantModel, spec: PrinterSpec, placement: Placement
) -> dict[str, str]:
    """The settings the application really knows.

    Args: model; spec printer; placement with the tower corner.
    Returns: key -> value.
    """
    colours = [filament.hex.upper() for filament in model.filaments]
    parts = model.variant == "parts"
    # A layer variant has one extruder that starts with the base colour.
    if not parts:
        colours = [colours[model.plates[0].parts[0].filament_index]]
    values = {
        "printer_technology": "FFF",
        "layer_height": f"{model.layer_mm:g}",
        "first_layer_height": f"{model.first_layer_mm:g}",
        "bed_shape": _bed_shape(spec.info.bed_mm),
        "max_print_height": f"{spec.info.height_mm:g}",
        "nozzle_diameter": ",".join([NOZZLE_MM] * len(colours)),
        "extruder_colour": ";".join(colours),
        "filament_colour": ";".join(colours),
    }
    if parts and placement.tower:
        # The wipe tower needs relative extrusion and an E reset per layer.
        values |= {
            "single_extruder_multi_material": "0" if spec.tool_changer else "1",
            # No priming lines and no skirt: the tower primes every filament.
            "single_extruder_multi_material_priming": "0",
            "skirts": "0",
            # One row per filament: its size tells the tower how many there are.
            "wiping_volumes_matrix": _purge_matrix(len(colours)),
            # Read per filament without a bounds check; one value gives
            # undefined tool change moves.
            "extruder_offset": ",".join(["0x0"] * len(colours)),
            "wipe_tower": "1",
            "wipe_tower_x": f"{placement.tower[0]:g}",
            "wipe_tower_y": f"{placement.tower[1]:g}",
            "use_relative_e_distances": "1",
            "layer_gcode": "G92 E0",
        }
    return values


def _config_file(values: dict[str, str]) -> str:
    """Metadata/Slic3r_PE.config text.

    Args: values key -> value. Returns: comment style ini text.
    """
    lines = [f"; {key} = {value}" for key, value in sorted(values.items())]
    return "\n".join(["; generated by relief-anything", "", *lines]) + "\n"


def change_file(model: VariantModel) -> str:
    """Colour changes by height for a single-extruder printer.

    Args: model layer variant. Returns: XML text.
    """
    rows = "".join(
        f'<code print_z="{change.print_z_mm:.6g}" type="{COLOUR_CHANGE_TYPE}" '
        'extruder="1" '
        f"color={xml_attribute(model.filaments[change.filament_index].hex.upper())} "
        'extra="" gcode="M600"/>\n'
        for change in model.colour_changes
    )
    return (
        f'{XML_HEAD}<custom_gcodes_per_print_z bed_idx="0">\n{rows}'
        '<mode value="SingleExtruder"/>\n</custom_gcodes_per_print_z>\n'
    )


def _tower_file(corner: tuple[float, float]) -> str:
    """Wipe tower position as PrusaSlicer 2.9 stores it.

    Args: corner (x, y) in mm. Returns: XML text.
    """
    return (
        f'{XML_HEAD}<wipe_tower_information bed_idx="0" '
        f'position_x="{corner[0]:g}" position_y="{corner[1]:g}" rotation_deg="0"/>\n'
    )


def write_prusa_project(
    path: Path,
    model: VariantModel,
    plate: PlateModel,
    spec: PrinterSpec,
    placement: Placement,
    bodies: list[Body],
) -> None:
    """Write one plate as a PrusaSlicer project.

    Args: path target; model; plate; spec printer; placement on the bed;
    bodies colour bodies of the plate. Returns: nothing.
    """
    volumes = _volumes(model, plate, bodies)
    with create_archive(path) as archive:
        # The geometry and which triangles belong to which filament.
        add_package_parts(archive)
        add_entry(archive, MODEL_ENTRY, _model_file(volumes, placement))
        title = f"Relief {plate.title}"
        add_entry(archive, MODEL_CONFIG_ENTRY, _model_config(title, volumes))
        # Settings, then the changes or the tower of the variant.
        config = _config_values(model, spec, placement)
        add_entry(archive, CONFIG_ENTRY, _config_file(config))
        # Layer variants change by height, parts need the tower.
        if model.variant != "parts" and model.colour_changes:
            add_entry(archive, CHANGES_ENTRY, change_file(model))
        elif placement.tower:
            add_entry(archive, TOWER_ENTRY, _tower_file(placement.tower))
