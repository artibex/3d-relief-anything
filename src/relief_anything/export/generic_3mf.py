"""Neutral 3MF: core specification plus material colours.

Usage: ``write_generic_3mf(path, model, plate, bodies)`` writes one plate
as one object made of one coloured mesh per filament. No slicer settings
are contained, so every 3MF reader can open it.
"""

from __future__ import annotations

from collections.abc import Iterator  # chunked model file
from pathlib import Path  # target file

# Data types and the shared package writers.
from relief_anything.contracts import Filament, PlateModel, VariantModel
from relief_anything.export.archive import (
    CORE_NS,
    MODEL_ENTRY,
    XML_HEAD,
    add_entry,
    add_package_parts,
    create_archive,
)

# Coloured bodies and their XML.
from relief_anything.export.bodies import Body
from relief_anything.export.mesh_xml import object_xml
from relief_anything.export.naming import xml_attribute

MATERIAL_NS = "http://schemas.microsoft.com/3dmanufacturing/material/2015/02"
MATERIALS_ID = 1  # resource id of the base materials of the core spec
COLOURS_ID = 2  # resource id of the colour group of the materials spec
FIRST_OBJECT_ID = 3  # object ids follow the two property resources


def _properties_xml(filaments: tuple[Filament, ...]) -> str:
    """Filament names and colours in both standard notations.

    Args: filaments of the variant. Returns: XML text.
    """
    materials = "".join(
        f"<base name={xml_attribute(filament.name)} "
        f"displaycolor={xml_attribute(filament.hex.upper())}/>\n"
        for filament in filaments
    )
    colours = "".join(
        f"<m:color color={xml_attribute(filament.hex.upper())}/>\n"
        for filament in filaments
    )
    return (
        f'<basematerials id="{MATERIALS_ID}">\n{materials}</basematerials>\n'
        f'<m:colorgroup id="{COLOURS_ID}">\n{colours}</m:colorgroup>\n'
    )


def _model_file(
    model: VariantModel, plate: PlateModel, bodies: list[Body]
) -> Iterator[bytes]:
    """3D/3dmodel.model: coloured meshes joined by one assembly object.

    Args: model variant; plate; bodies one per filament.
    Returns: iterator of encoded chunks.
    """
    head = (
        f'{XML_HEAD}<model unit="millimeter" xml:lang="en-US" xmlns="{CORE_NS}" '
        f'xmlns:m="{MATERIAL_NS}">\n<resources>\n{_properties_xml(model.filaments)}'
    )
    yield head.encode()
    # One mesh object per filament, coloured through pid/pindex.
    for offset, body in enumerate(bodies):
        filament = model.filaments[body.filament_index]
        attributes = (
            f" name={xml_attribute(f'{filament.name} {filament.hex}')}"
            f' pid="{COLOURS_ID}" pindex="{body.filament_index}"'
        )
        # The mesh text is streamed, it can be large.
        meshes = [(body.vertices, body.faces)]
        yield from object_xml(FIRST_OBJECT_ID + offset, meshes, attributes)
    # One assembly keeps the heights; separate items would be dropped to the bed.
    assembly_id = FIRST_OBJECT_ID + len(bodies)
    components = "".join(
        f'<component objectid="{FIRST_OBJECT_ID + offset}"/>'
        for offset in range(len(bodies))
    )
    tail = (
        f'<object id="{assembly_id}" type="model" '
        f"name={xml_attribute(f'Relief {plate.title}')}>"
        f"<components>{components}</components></object>\n</resources>\n"
        f'<build>\n<item objectid="{assembly_id}"/>\n</build>\n</model>\n'
    )
    yield tail.encode()


def write_generic_3mf(
    path: Path, model: VariantModel, plate: PlateModel, bodies: list[Body]
) -> None:
    """Write one plate as a neutral 3MF.

    Args: path target; model variant; plate; bodies from colour_bodies.
    Returns: nothing.
    """
    with create_archive(path) as archive:
        add_package_parts(archive)
        add_entry(archive, MODEL_ENTRY, _model_file(model, plate, bodies))
