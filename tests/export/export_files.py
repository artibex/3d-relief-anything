"""Helpers that open written files and check geometry, shared by the tests."""

from __future__ import annotations

import json  # project settings
import zipfile  # 3MF and STL archives
from pathlib import Path  # files
from xml.etree import ElementTree  # our own XML  # noqa: S405

import numpy as np  # mesh arrays
import trimesh  # independent mesh checks

NS = {
    "core": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02",
    "material": "http://schemas.microsoft.com/3dmanufacturing/material/2015/02",
}


def entry(path: Path, name: str) -> bytes:
    """One archive entry. Args: path ZIP; name entry. Returns: bytes."""
    with zipfile.ZipFile(path) as archive:
        return archive.read(name)


def names(path: Path) -> list[str]:
    """Entry names. Args: path ZIP. Returns: list."""
    with zipfile.ZipFile(path) as archive:
        return archive.namelist()


def xml(path: Path, name: str) -> ElementTree.Element:
    """Parse an XML entry. Args: path ZIP; name entry. Returns: root."""
    return ElementTree.fromstring(entry(path, name))  # noqa: S314 - own files


def settings(path: Path) -> dict:
    """Bambu project settings. Args: path 3MF. Returns: dict."""
    return json.loads(entry(path, "Metadata/project_settings.config"))


def all_xml_parses(path: Path) -> int:
    """Parse every XML part of a package.

    Args: path 3MF. Returns: number of parsed entries.
    """
    markup = (".model", ".rels", ".xml")
    wanted = [name for name in names(path) if name.endswith(markup)]
    # A parse error here fails the calling test.
    for name in wanted:
        xml(path, name)
    return len(wanted)


def meshes(root: ElementTree.Element) -> dict[str, trimesh.Trimesh]:
    """All mesh objects of a model file.

    Args: root <model>. Returns: object id -> mesh, vertices merged by position.
    """
    found = {}
    # Only objects with a mesh of their own count.
    for element in root.iterfind("core:resources/core:object", NS):
        mesh = element.find("core:mesh", NS)
        if mesh is None:
            continue
        # Vertex and triangle tables as written in the file.
        vertices = np.array(
            [
                [float(v.get(a)) for a in "xyz"]
                for v in mesh.iterfind(".//core:vertex", NS)
            ]
        )
        faces = np.array(
            [
                [int(t.get(a)) for a in ("v1", "v2", "v3")]
                for t in mesh.iterfind(".//core:triangle", NS)
            ]
        )
        found[element.get("id")] = trimesh.Trimesh(vertices, faces, process=False)
    return found


def stl_meshes(path: Path, folder: str) -> dict[str, trimesh.Trimesh]:
    """STL files of one folder, vertices merged like a slicer does.

    Args: path ZIP; folder name. Returns: file name -> mesh.
    """
    found = {}
    # Each entry of the folder is one binary STL.
    for name in names(path):
        if name.startswith(f"{folder}/"):
            data = np.frombuffer(
                entry(path, name),
                offset=84,
                dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")],
            )
            # STL repeats shared corners; merge them by position.
            corners = data["v"].reshape(-1, 3)
            faces = np.arange(len(corners)).reshape(-1, 3)
            # Keyed by file name for the filament order.
            mesh = trimesh.Trimesh(corners, faces, process=False)
            mesh.merge_vertices()
            found[name.split("/")[1]] = mesh
    return found
