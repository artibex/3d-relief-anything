"""Drawing and probing helpers of the engine tests."""
from pathlib import Path

import numpy as np

# geometry and image tools
import shapely
from mesh_checks import as_manifold
from PIL import Image, ImageDraw

from relief_anything import engine

# public data types of the app
from relief_anything.contracts import AnalyzeOptions, ReliefRequest

WHITE, BLACK = (255, 255, 255), (10, 10, 12)
RED, BLUE = (200, 30, 40), (20, 60, 160)
GOLD, GREEN = (215, 170, 80), (30, 140, 70)


def save(image: Image.Image, folder: Path, name: str, **options) -> Path:
    """Write a test image.

    Args:
        image: Picture.
        folder: Target folder.
        name: File name, its suffix chooses the format.
        options: PIL save options.

    Returns:
        Path of the file.
    """
    path = folder / name  # inside the test's own folder
    image.save(path, **options)
    return path


def badge(size: int = 600) -> Image.Image:
    """Flat logo on white: blue disc, black ring, red square, thin lines.

    Args:
        size: Edge length in pixels.

    Returns:
        RGB image drawn at double resolution (anti-aliased).
    """
    big = size * 2  # supersampling gives soft edges
    image = Image.new("RGB", (big, big), WHITE)
    draw = ImageDraw.Draw(image)
    unit = big / 100  # percent of the edge
    draw.ellipse((5 * unit, 5 * unit, 95 * unit, 95 * unit), fill=BLACK)
    draw.ellipse((9 * unit, 9 * unit, 91 * unit, 91 * unit), fill=BLUE)
    draw.rectangle((30 * unit, 30 * unit, 70 * unit, 60 * unit), fill=RED)
    draw.line((20 * unit, 75 * unit, 80 * unit, 75 * unit), fill=BLACK,
              width=max(2, round(0.5 * unit)))  # thin line
    return image.resize((size, size), Image.LANCZOS)


def palette_of(path: Path, **options) -> tuple:
    """Suggested palette of an image.

    Args:
        path: Image.
        options: AnalyzeOptions fields.

    Returns:
        PaletteColour tuple.
    """
    return engine.analyze_image(path, AnalyzeOptions(**options)).palette


def request_for(path: Path, **changes) -> ReliefRequest:
    """Request with the suggested palette and a small, fast size.

    Args:
        path: Image.
        changes: ReliefRequest fields.

    Returns:
        ReliefRequest.
    """
    changes.setdefault("palette", palette_of(path))
    changes.setdefault("long_sides_mm", (60.0,))
    return ReliefRequest(**changes)


def build(path: Path, variant: str, workers: int = 1, **changes):
    """Build a variant with test defaults.

    Args:
        path: Image.
        variant: Variant id.
        workers: Cores.
        changes: ReliefRequest fields.

    Returns:
        (VariantModel, request).
    """
    request = request_for(path, **changes)  # suggested palette
    model = engine.build_variant(
        path, request, variant, lambda fraction, step: None, workers)
    return model, request


def section(part, z_mm: float):
    """Cross section of a part as shapely geometry.

    Args:
        part: MeshPart.
        z_mm: Height.

    Returns:
        (Multi)Polygon.
    """
    contours = as_manifold(part).slice(z_mm).to_polygons()  # rings
    shape = shapely.Polygon()  # even-odd combination of the rings
    for ring in contours:  # holes flip back to empty
        shape = shape.symmetric_difference(shapely.Polygon(ring).buffer(0))
    return shape


def filament_at_height(model, z_mm: float) -> int:
    """Filament that prints the layer at a height (layer variants).

    Args:
        model: VariantModel.
        z_mm: Height inside a layer.

    Returns:
        Filament index.
    """
    active = 0  # the first filament prints from the bed
    for change in model.colour_changes:  # ascending heights
        if z_mm > change.print_z_mm - model.layer_mm:
            active = change.filament_index
    return active


def top_height(part, x_mm: float, y_mm: float) -> float:
    """Highest surface of a part straight below a point.

    Args:
        part: MeshPart.
        x_mm: Position.
        y_mm: Position.

    Returns:
        Height, or -1 where the part has no material.
    """
    corner = part.vertices[part.faces]  # (M, 3, 3)
    a, b, c = corner[:, 0], corner[:, 1], corner[:, 2]  # corners
    v0, v1 = b[:, :2] - a[:, :2], c[:, :2] - a[:, :2]  # edges in plan
    v2 = np.array([x_mm, y_mm]) - a[:, :2]  # towards the probe
    area = v0[:, 0] * v1[:, 1] - v0[:, 1] * v1[:, 0]  # 0 for walls
    safe = np.where(np.abs(area) < 1e-12, 1.0, area)  # no division by 0
    s = (v2[:, 0] * v1[:, 1] - v2[:, 1] * v1[:, 0]) / safe  # weights
    t = (v0[:, 0] * v2[:, 1] - v0[:, 1] * v2[:, 0]) / safe
    hit = (np.abs(area) >= 1e-12) & (s >= 0) & (t >= 0) & (s + t <= 1)
    if not hit.any():  # outside the part
        return -1.0
    heights = a[:, 2] + s * (b[:, 2] - a[:, 2]) + t * (c[:, 2] - a[:, 2])
    return float(heights[hit].max())


def colour_at(model, x_mm: float, y_mm: float, plate: int = 0) -> str:
    """Filament colour seen from above at one point of the model.

    Args:
        model: VariantModel.
        x_mm: Position.
        y_mm: Position.
        plate: Plate index.

    Returns:
        Hex colour, or "" where there is no material.
    """
    parts = model.plates[plate].parts  # one or several bodies
    hits = [(top_height(part, x_mm, y_mm), part) for part in parts]
    height, part = max(hits, key=lambda entry: entry[0])  # what is seen
    if height < 0:  # nothing there
        return ""
    index = (part.filament_index if model.variant == "parts"
             else filament_at_height(model, height - 0.01))
    return model.filaments[index].hex
