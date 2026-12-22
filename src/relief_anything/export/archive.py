"""Deterministic ZIP writing for 3MF and STL packages.

Usage: ``with create_archive(path) as archive: add_entry(archive, name,
chunks)``. Entries are streamed, time stamps are fixed (so equal input
gives equal bytes) and the file appears only when it is complete.
"""

from __future__ import annotations

import zipfile  # 3MF is a ZIP archive
from collections.abc import Iterable, Iterator  # streamed content
from contextlib import contextmanager  # commit on success only
from pathlib import Path  # target files

FIXED_TIME = (2026, 1, 1, 0, 0, 0)  # reproducible output
# Level 1 is several times faster than the default and about 20 % larger.
COMPRESS_LEVEL = 1
XML_HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n'  # start of every XML file
RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
MODEL_REL = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"
CORE_NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
MODEL_ENTRY = "3D/3dmodel.model"  # root part of every 3MF

# Content types of the two kinds of parts a 3MF package must declare.
CONTENT_TYPES = (
    f"{XML_HEAD}"
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
    ' <Default Extension="rels" ContentType='
    '"application/vnd.openxmlformats-package.relationships+xml"/>\n'
    ' <Default Extension="model" ContentType='
    '"application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
    "</Types>\n"
)


def relationships_xml(target: str) -> str:
    """Relationship file that points at one model part.

    Args: target part name without the leading slash.
    Returns: XML text of a .rels file.
    """
    return (
        f'{XML_HEAD}<Relationships xmlns="{RELS_NS}">\n'
        f' <Relationship Target="/{target}" Id="rel-1" Type="{MODEL_REL}"/>\n'
        "</Relationships>\n"
    )


@contextmanager
def create_archive(path: Path) -> Iterator[zipfile.ZipFile]:
    """Write a ZIP beside the target and move it there when complete.

    Args: path target file.
    Returns: context manager yielding the open archive.
    """
    partial = path.with_name(f"{path.name}.part")
    try:
        with zipfile.ZipFile(partial, "w") as archive:
            yield archive
        partial.replace(path)  # readers never see a half written file
    finally:
        partial.unlink(missing_ok=True)


def add_entry(
    archive: zipfile.ZipFile, name: str, content: str | bytes | Iterable[bytes]
) -> None:
    """Add one compressed entry, streaming large content.

    Args: archive open ZIP; name entry name; content text, bytes or chunks.
    Returns: nothing.
    """
    info = zipfile.ZipInfo(name, FIXED_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    info._compresslevel = COMPRESS_LEVEL  # type: ignore[attr-defined]  # 3.12 name
    info.external_attr = 0o644 << 16  # readable after unpacking
    if isinstance(content, str):
        content = content.encode("utf-8")
    chunks = (content,) if isinstance(content, bytes) else content
    # The size is unknown in advance, so allow large entries.
    with archive.open(info, "w", force_zip64=True) as stream:
        for chunk in chunks:
            stream.write(chunk)


def add_package_parts(archive: zipfile.ZipFile) -> None:
    """Add the two fixed files of every 3MF package.

    Args: archive open ZIP. Returns: nothing.
    """
    add_entry(archive, "[Content_Types].xml", CONTENT_TYPES)
    add_entry(archive, "_rels/.rels", relationships_xml(MODEL_ENTRY))
