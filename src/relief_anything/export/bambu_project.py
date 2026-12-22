"""Complete Bambu Studio project (3MF) without a slicer.

Usage: ``write_bambu_project(path, model, spec, placements)`` writes all
plates of a variant into one project: meshes, filament per part, project
settings, prime tower positions and, for layer variants, the filament
changes by height (``Metadata/custom_gcode_per_layer.xml``).
"""

from __future__ import annotations

import json  # project settings are JSON
import zipfile  # 3MF is a ZIP archive
from collections.abc import Iterator  # chunked mesh files
from pathlib import Path  # target file

# Data types and the shared package writers.
from relief_anything.contracts import PlateModel, VariantModel
from relief_anything.export.archive import (
    CORE_NS,
    MODEL_ENTRY,
    MODEL_REL,
    RELS_NS,
    XML_HEAD,
    add_entry,
    add_package_parts,
    create_archive,
)
from relief_anything.export.bambu_settings import (
    SettingsChoice,
    load_template,
    project_settings,
)

# Printer data, layout, mesh text and escaping.
from relief_anything.export.catalogue import PrinterSpec
from relief_anything.export.layout import Placement, plate_origin
from relief_anything.export.mesh_xml import object_xml
from relief_anything.export.naming import xml_attribute

# Namespaces of the 3MF production extension as Bambu Studio writes them.
MODEL_NAMESPACES = (
    f'xmlns="{CORE_NS}" '
    'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
    'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" '
    'requiredextensions="p"'
)
IDENTITY = "1 0 0 0 1 0 0 0 1 0 0 0"  # 3 x 4 transform of a component
PART_MATRIX = "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"  # 4 x 4 transform of a part


def mesh_entry(plate_number: int) -> str:
    """Archive name of a plate's mesh file.

    Args: plate_number 1-based. Returns: entry name.
    """
    return f"3D/Objects/object_{plate_number}.model"


def _mesh_file(plate: PlateModel, first_id: int) -> Iterator[bytes]:
    """All part meshes of one plate as a model file.

    Args: plate; first_id object id of its first part.
    Returns: iterator of encoded chunks.
    """
    yield (
        f'{XML_HEAD}<model unit="millimeter" {MODEL_NAMESPACES}>\n<resources>\n'
    ).encode()
    # Part ids continue across plates.
    for offset, part in enumerate(plate.parts):
        yield from object_xml(first_id + offset, [(part.vertices, part.faces)], "")
    yield b"</resources>\n<build/>\n</model>\n"


def _numbering(plates: tuple[PlateModel, ...]) -> list[tuple[int, int]]:
    """Object ids of a project.

    Args: plates. Returns: per plate (first part id, object id).
    """
    part_total = sum(len(plate.parts) for plate in plates)
    numbering, next_part = [], 1
    for index, plate in enumerate(plates):
        # The wrapping objects follow after all part ids.
        numbering.append((next_part, part_total + index + 1))
        next_part += len(plate.parts)
    return numbering


def _root_model(
    model: VariantModel,
    spec: PrinterSpec,
    placements: list[Placement],
    application: str,
) -> str:
    """3D/3dmodel.model: one object and build item per plate.

    Args: model; spec printer; placements per plate; application name that
    makes Studio read the project settings.
    Returns: XML text.
    """
    resources, items = [], []
    count = len(model.plates)
    for index, (first_id, object_id) in enumerate(_numbering(model.plates)):
        components = "".join(
            f'<component p:path="/{mesh_entry(index + 1)}" objectid="{first_id + k}" '
            f'transform="{IDENTITY}"/>'
            for k in range(len(model.plates[index].parts))
        )
        resources.append(
            f'<object id="{object_id}" type="model">'
            f"<components>{components}</components></object>\n"
        )
        # The item carries the plate's place in the grid plus the model spot.
        origin_x, origin_y = plate_origin(index, count, spec)
        x_mm, y_mm = placements[index].model
        items.append(
            f'<item objectid="{object_id}" transform="1 0 0 0 1 0 0 0 1 '
            f'{origin_x + x_mm:.6f} {origin_y + y_mm:.6f} 0" printable="1"/>\n'
        )
    return (
        f'{XML_HEAD}<model unit="millimeter" {MODEL_NAMESPACES}>\n'
        f'<metadata name="Application">{application}</metadata>\n'
        '<metadata name="BambuStudio:3mfVersion">1</metadata>\n'
        f"<resources>\n{''.join(resources)}</resources>\n"
        f"<build>\n{''.join(items)}</build>\n</model>\n"
    )


def _mesh_relationships(plate_count: int) -> str:
    """Relationships from the root model to the mesh files.

    Args: plate_count. Returns: XML text.
    """
    rows = "".join(
        f' <Relationship Target="/{mesh_entry(number)}" Id="rel-{number}" '
        f'Type="{MODEL_REL}"/>\n'
        for number in range(1, plate_count + 1)
    )
    return f'{XML_HEAD}<Relationships xmlns="{RELS_NS}">\n{rows}</Relationships>\n'


def _metadata(key: str, value: object, indent: str = "    ") -> str:
    """One <metadata> line of model_settings.config.

    Args: key; value any value; indent leading blanks. Returns: XML line.
    """
    return f'{indent}<metadata key="{key}" value={xml_attribute(str(value))}/>\n'


def _object_config(model: VariantModel, index: int, ids: tuple[int, int]) -> str:
    """<object> block with the filament of every part.

    Args: model; index plate number from 0; ids (first part id, object id).
    Returns: XML text.
    """
    plate = model.plates[index]
    first_id, object_id = ids
    parts = "".join(
        f'    <part id="{first_id + offset}" subtype="normal_part">\n'
        + _metadata("name", part.name, "      ")
        + _metadata("matrix", PART_MATRIX, "      ")
        + _metadata("extruder", part.filament_index + 1, "      ")
        + "    </part>\n"
        for offset, part in enumerate(plate.parts)
    )
    # A single part (layer variant) starts with its own filament.
    base = plate.parts[0].filament_index + 1 if len(plate.parts) == 1 else 1
    return (
        f'  <object id="{object_id}">\n'
        + _metadata("name", f"Relief {plate.title}")
        + _metadata("extruder", base)
        + f"{parts}  </object>\n"
    )


def _plate_config(model: VariantModel, index: int, object_id: int) -> str:
    """<plate> block listing its one object.

    Args: model; index plate number from 0; object_id on the plate.
    Returns: XML text.
    """
    return (
        "  <plate>\n"
        + _metadata("plater_id", index + 1)
        + _metadata("plater_name", model.plates[index].title)
        + _metadata("locked", "false")
        + "    <model_instance>\n"
        + _metadata("object_id", object_id, "      ")
        + _metadata("instance_id", 0, "      ")
        + "    </model_instance>\n  </plate>\n"
    )


def _model_settings(model: VariantModel) -> str:
    """Metadata/model_settings.config: objects, parts and plates.

    Args: model. Returns: XML text.
    """
    numbering = _numbering(model.plates)
    objects = "".join(
        _object_config(model, index, ids) for index, ids in enumerate(numbering)
    )
    # Bambu expects all objects before the first plate.
    plates = "".join(
        _plate_config(model, index, object_id)
        for index, (_, object_id) in enumerate(numbering)
    )
    return f"{XML_HEAD}<config>\n{objects}{plates}</config>\n"


def layer_change_xml(model: VariantModel) -> str:
    """Filament changes by height, the same list on every plate.

    Args: model layer variant with colour_changes.
    Returns: XML text of Metadata/custom_gcode_per_layer.xml.
    """
    # type 2 is a tool change, which an AMS performs as a filament change.
    rows = "".join(
        f'<layer top_z="{change.print_z_mm:.6g}" type="2" '
        f'extruder="{change.filament_index + 1}" '
        f"color={xml_attribute(model.filaments[change.filament_index].hex)} "
        'extra="" gcode="tool_change"/>\n'
        for change in model.colour_changes
    )
    blocks = "".join(
        f'<plate>\n<plate_info id="{number}"/>\n{rows}'
        '<mode value="MultiAsSingle"/>\n</plate>\n'
        for number in range(1, len(model.plates) + 1)
    )
    return f"{XML_HEAD}<custom_gcodes_per_layer>\n{blocks}</custom_gcodes_per_layer>\n"


def _settings_choice(
    model: VariantModel, placements: list[Placement]
) -> SettingsChoice:
    """The values of this build that go into the project settings.

    Args: model; placements per plate. Returns: SettingsChoice.
    """
    # Plates without a tower keep the slicer's default corner.
    towers = tuple(placement.tower or (15.0, 7.0) for placement in placements)
    return SettingsChoice(
        parts=model.variant == "parts",
        colours=tuple(filament.hex for filament in model.filaments),
        layer_mm=model.layer_mm,
        first_layer_mm=model.first_layer_mm,
        towers=towers,
    )


def _add_meshes(archive: zipfile.ZipFile, plates: tuple[PlateModel, ...]) -> None:
    """Stream one mesh file per plate into the archive.

    Args: archive open ZIP; plates. Returns: nothing.
    """
    for index, (first_id, _) in enumerate(_numbering(plates)):
        content = _mesh_file(plates[index], first_id)
        add_entry(archive, mesh_entry(index + 1), content)


def write_bambu_project(
    path: Path, model: VariantModel, spec: PrinterSpec, placements: list[Placement]
) -> None:
    """Write the multi-plate project of one variant.

    Args: path target; model variant; spec Bambu printer; placements one
    per plate. Returns: nothing.
    """
    version = load_template(spec.template)["bambu_studio_version"]
    settings = project_settings(spec.template, _settings_choice(model, placements))
    root = _root_model(model, spec, placements, f"BambuStudio-{version}")
    with create_archive(path) as archive:
        # Geometry first, then the descriptions that refer to it.
        add_package_parts(archive)
        add_entry(archive, MODEL_ENTRY, root)
        # The root model finds its mesh files through these.
        relations = _mesh_relationships(len(model.plates))
        add_entry(archive, "3D/_rels/3dmodel.model.rels", relations)
        _add_meshes(archive, model.plates)
        # Filament per part and the printer and process settings.
        add_entry(archive, "Metadata/model_settings.config", _model_settings(model))
        text = json.dumps(settings, indent=1)
        add_entry(archive, "Metadata/project_settings.config", text)
        # Only layer variants change the filament by height.
        if model.variant != "parts" and model.colour_changes:
            changes = layer_change_xml(model)
            add_entry(archive, "Metadata/custom_gcode_per_layer.xml", changes)
