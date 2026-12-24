"""Test double of relief_anything.engine: small, real behaviour, injectable faults.

Usage: pass ``Backends(engine="fake_engine", export="fake_export")``. Faults are
chosen with FAKE_ENGINE_FAULT (crash, hang, tree, memory, error, bug) or by the
text of FAKE_ENGINE_FAULT_FILE, which also knows "wait" (until the release file
exists); process ids are written into FAKE_ENGINE_PID_DIR when that variable is set.
"""
from __future__ import annotations

import io  # PNG bytes in memory
import math  # whole layers
import multiprocessing  # grandchild for the tree fault
import os  # faults and process ids
import time  # hanging and slow variants
from pathlib import Path  # image path

import numpy as np  # pixel arrays
import resvg_py  # rasterise SVG test images
from PIL import Image  # decode raster images

from relief_anything.contracts import (
    Analysis,
    ColourChange,
    Filament,
    MeshPart,
    PaletteColour,
    PlateModel,
    ReliefError,
    SurfacePreview,
    VariantModel,
)

SECRET_PATH = "/srv/secret/engine.py"  # noqa: S105 - a path, no password
# Stands for an internal path in error texts.  # must never reach a client


def load_image(path: Path) -> np.ndarray:
    """Read an image as RGBA, rasterising SVG.

    Args:
        path: Image file.

    Returns:
        Array of shape (height, width, 4).
    """
    if path.suffix == ".svg":
        png = resvg_py.svg_to_bytes(svg_string=path.read_text(), width=600)
        source = io.BytesIO(bytes(png))
    else:
        # Pillow reads raster files directly.
        source = path
    with Image.open(source) as image:
        return np.asarray(image.convert("RGBA")).copy()


def _stall(fault: str, fault_file: Path) -> None:
    """Keep a call busy for the faults that take time. Args: fault, its file."""
    if fault == "wait":
        # Held until the test says so: no time window decides what overlaps.
        release = fault_file.with_name(f"{fault_file.name}.release")
        while not release.exists():
            time.sleep(0.02)
    if fault in ("hang", "tree"):
        # Far longer than any limit under test.
        time.sleep(600)


def _fault() -> None:
    """Misbehave as FAKE_ENGINE_FAULT asks.

    Returns:
        Nothing when no fault is chosen.
    """
    fault = os.environ.get("FAKE_ENGINE_FAULT", "")
    # Warm workers keep their environment, so a test can switch faults by file.
    fault_file = Path(os.environ.get("FAKE_ENGINE_FAULT_FILE", "/nonexistent"))
    if fault_file.is_file():
        fault = fault_file.read_text().strip()
    pid_dir = os.environ.get("FAKE_ENGINE_PID_DIR")
    if pid_dir:
        # Tests look for this process later.
        (Path(pid_dir) / f"worker-{os.getpid()}").touch()
    if fault == "crash":
        os._exit(3)
    if fault == "error":
        # An expected failure with an internal detail.
        raise ReliefError("image_too_small", SECRET_PATH)
    if fault == "bug":
        raise RuntimeError(f"failed in {SECRET_PATH}")
    if fault == "memory":
        # Touch the pages so that the resident size really grows.
        hoard = []
        while True:
            hoard.append(np.ones(8_000_000))
            time.sleep(0.02)
    if fault == "tree":
        # A grandchild that outlives its parent unless the whole tree is killed.
        child = multiprocessing.get_context("spawn").Process(
            target=time.sleep, args=(600,)
        )
        child.start()
        (Path(pid_dir) / f"grandchild-{child.pid}").touch()
    _stall(fault, fault_file)


def analyze_image(path: Path, options) -> Analysis:
    """Suggest the most frequent colours of the image as palette.

    Args:
        path: Image file.
        options: Colour count; 0 means four.

    Returns:
        Analysis with the darkest colour first.
    """
    _fault()
    pixels = load_image(path)
    opaque = pixels[pixels[:, :, 3] > 128][:, :3]
    # Coarse binning merges anti-aliasing shades with their core colour.
    bins, counts = np.unique(opaque // 48, axis=0, return_counts=True)
    order = np.argsort(counts)[::-1][: options.max_colours or 4]
    colours = []
    for index in order:
        # The median is the core colour of the bin.
        members = opaque[(opaque // 48 == bins[index]).all(axis=1)]
        rgb = tuple(int(value) for value in np.median(members, axis=0))
        colours.append((rgb, float(counts[index] / counts[order].sum())))
    colours.sort(key=lambda item: sum(item[0]))
    # Bottom to top, the darkest is the base.
    palette = tuple(
        PaletteColour(
            rgb,
            "#{:02X}{:02X}{:02X}".format(*rgb),
            share,
            "base" if position == 0 else "relief",
        )
        for position, (rgb, share) in enumerate(colours)
    )
    height, width = pixels.shape[:2]
    warnings = ("low_resolution",) if max(height, width) < 300 else ()
    return Analysis(width, height, "flat", False, palette, warnings)


def _hex_rgb(value: str) -> list[int]:
    """Split "#RRGGBB" into numbers.

    Args:
        value: Colour text.

    Returns:
        Red, green and blue.
    """
    return [int(value[start : start + 2], 16) for start in (1, 3, 5)]


def render_preview(path: Path, request, variant: str) -> bytes:
    """Paint every pixel in the filament colour of its nearest source colour.

    Args:
        path: Image file.
        request: Chosen palette.
        variant: "two" paints only base and relief colour.

    Returns:
        PNG bytes, transparent outside the motif.
    """
    _fault()
    pixels = load_image(path)
    palette = request.palette
    # Every image colour points to one filament colour.
    sources, targets = [], []
    for colour in palette:
        shown = colour
        # The two-colour version shows one colour per side.
        if variant == "two":
            side = [c for c in palette if c.two_colour_group == colour.two_colour_group]
            shown = side[0] if colour.two_colour_group == "base" else side[-1]
        for rgb in (colour.source_rgb, *colour.merged_rgbs):
            # Merged colours classify like the own one.
            sources.append(rgb)
            targets.append(_hex_rgb(shown.filament_hex))
    distance = pixels[:, :, None, :3].astype(int) - np.array(sources)
    nearest = (distance**2).sum(axis=3).argmin(axis=2)
    # Alpha stays, so the outside remains transparent.
    painted = np.dstack([np.array(targets)[nearest], pixels[:, :, 3]])
    buffer = io.BytesIO()
    Image.fromarray(painted.astype(np.uint8)).save(buffer, "PNG")
    return buffer.getvalue()


def preview_surface(path: Path, request, variant: str, max_px: int = 500):
    """Height picture with one level per colour, shaped like the real engine's.

    Args:
        path: Image file.
        request: Palette and sizes; the first long side counts.
        variant: "two" keeps only base and top colour.
        max_px: Longest side of the arrays.

    Returns:
        SurfacePreview.
    """
    _fault()
    pixels = load_image(path)
    step = max(1, -(-max(pixels.shape[:2]) // max_px))
    # Smaller arrays, like the real preview.
    pixels = pixels[::step, ::step]
    palette = request.palette
    sources = np.array([colour.source_rgb for colour in palette])
    distance = pixels[:, :, None, :3].astype(int) - sources
    # Nearest source colour decides the level.
    levels = (distance**2).sum(axis=3).argmin(axis=2).astype(np.uint8)
    # The two-colour version has only the base and one raised level.
    if variant == "two":
        sides = np.array([colour.two_colour_group == "relief" for colour in palette])
        levels = sides[levels].astype(np.uint8)
        palette = (palette[0], palette[-1])
    # Transparent pixels lie outside the plate.
    levels[pixels[:, :, 3] <= 128] = 255
    # Bands of five layers, stretched by the relief height.
    band = math.ceil(5 * request.relief_scale - 1e-6) * request.layer_mm
    tops = tuple(
        round(request.base_mm + i * band, 4) for i in range(len(palette))
    )
    # A soft slope on the top colour stands for the shading.
    ramp = np.tile(np.linspace(0, 255, levels.shape[1]), (levels.shape[0], 1))
    top_level = levels == len(palette) - 1
    texture = np.where(top_level & (request.texture_mm > 0), ramp, 0)
    height, width = levels.shape
    # The first size is the one shown.
    long_side = request.long_sides_mm[0]
    scale = long_side / max(width, height)
    return SurfacePreview(
        levels,
        texture.astype(np.uint8),
        tops,
        tuple(range(len(palette))),
        tuple(colour.filament_hex for colour in palette),
        (width * scale, height * scale),
        notes=("parts_bridged",) if request.frame_mm else (),
    )


def _box(x0: float, x1: float, depth: float, z0: float, z1: float):
    """Closed box as vertices and triangles.

    Args:
        x0: Left edge.
        x1: Right edge.
        depth: Extent in y.
        z0: Bottom.
        z1: Top.

    Returns:
        (vertices, faces) with outward winding.
    """
    vertices = np.array(
        [(x, y, z) for z in (z0, z1) for y in (0.0, depth) for x in (x0, x1)],
        dtype=np.float64,
    )
    quads = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4)]
    quads += [(2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    # Two triangles per side.
    faces = [t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))]
    return vertices, np.array(faces, dtype=np.int64)


def build_variant(path: Path, request, variant: str, progress, workers: int = 1):
    """Make one stepped block per colour.

    Args:
        path: Image file.
        request: Palette and sizes.
        variant: Which variant.
        progress: Progress callback.
        workers: Cores; only recorded, the result does not depend on it.

    Returns:
        VariantModel with one plate per size.
    """
    _fault()
    progress(0.1, "classify")
    time.sleep(float(os.environ.get("FAKE_ENGINE_DELAY", "0")))
    # Records which process built which variant with how many cores.
    pid_dir = os.environ.get("FAKE_ENGINE_PID_DIR")
    if pid_dir:
        (Path(pid_dir) / f"build-{variant}-{workers}-{os.getpid()}").touch()
    palette = request.palette
    # Only base and top colour in the two-colour version.
    if variant == "two":
        palette = (palette[0], palette[-1])
    filaments = tuple(
        Filament(f"Colour {index + 1}", colour.filament_hex)
        for index, colour in enumerate(palette)
    )
    plates, changes = [], []
    for long_side in request.long_sides_mm:
        width = long_side / len(palette)
        boxes = []
        for index in range(len(palette)):
            # Higher colours stand higher.
            top = request.base_mm + index * 0.6
            if variant == "parts":
                mesh = _box(index * width, (index + 1) * width, long_side, 0.0, top)
                boxes.append(MeshPart(f"part {index}", index, *mesh))
            else:
                # Layer variants stack their boxes without overlap.
                bottom = top - 0.6 if index else 0.0
                mesh = _box(index * width / 2, long_side, long_side, bottom, top)
                boxes.append(mesh)
        # Layer variants are one body; parts keep one body per colour.
        if variant != "parts":
            offsets = np.cumsum([0] + [len(mesh[0]) for mesh in boxes[:-1]])
            vertices = np.vstack([mesh[0] for mesh in boxes])
            faces = np.vstack(
                [mesh[1] + offset for mesh, offset in zip(boxes, offsets, strict=True)]
            )
            # One mesh with all boxes.
            boxes = [MeshPart("body", 0, vertices, faces)]
        height = request.base_mm + (len(palette) - 1) * 0.6
        size = (long_side, long_side, height)
        plates.append(PlateModel(f"{long_side:g} mm", size, tuple(boxes)))
    # Colour changes exist only for layer variants.
    if variant != "parts":
        changes = [
            ColourChange(request.base_mm + (i - 1) * 0.6 + request.layer_mm, i)
            for i in range(1, len(palette))
        ]
    progress(1.0, "mesh")
    return VariantModel(
        variant,
        filaments,
        tuple(plates),
        request.first_layer_mm,
        request.layer_mm,
        tuple(changes),
        notes=("parts_bridged",),
    )
