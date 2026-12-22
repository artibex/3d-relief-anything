"""Test images drawn by code, and helpers shared by the engine tests."""
from pathlib import Path

import numpy as np
import pytest

# geometry and image tools
import shapely
from mesh_checks import as_manifold
from PIL import Image, ImageDraw, ImageFilter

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


@pytest.fixture(scope="session")
def pictures(tmp_path_factory) -> Path:
    """Folder for images shared by several tests.

    Args:
        tmp_path_factory: pytest factory.

    Returns:
        Folder path.
    """
    return tmp_path_factory.mktemp("pictures")


@pytest.fixture(scope="session")
def badge_png(pictures) -> Path:
    """The standard flat logo.

    Args:
        pictures: Shared folder.

    Returns:
        Path.
    """
    return save(badge(), pictures, "badge.png")


@pytest.fixture(scope="session")
def ring_png(pictures) -> Path:
    """Gold ring with a real hole on transparency.

    Args:
        pictures: Shared folder.

    Returns:
        Path.
    """
    image = Image.new("RGBA", (500, 500), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((20, 20, 480, 480), fill=(*GOLD, 255))
    # cut the hole out of the disc
    draw.ellipse((140, 140, 360, 360), fill=(0, 0, 0, 0))
    return save(image, pictures, "ring.png")


@pytest.fixture(scope="session")
def letters_png(pictures) -> Path:
    """Separate block letters, far apart, on white.

    Args:
        pictures: Shared folder.

    Returns:
        Path.
    """
    image = Image.new("RGB", (900, 260), WHITE)
    draw = ImageDraw.Draw(image)
    for left in (20, 380, 740):  # three separate "I"
        draw.rectangle((left, 40, left + 140, 220), fill=BLACK)
        draw.rectangle((left + 40, 90, left + 100, 170), fill=RED)
    return save(image, pictures, "letters.png")


@pytest.fixture(scope="session")
def noisy_jpg(pictures) -> Path:
    """The logo with grain and strong JPEG compression.

    Args:
        pictures: Shared folder.

    Returns:
        Path.
    """
    pixels = np.asarray(badge(), np.float32)  # clean drawing
    noise = np.random.default_rng(7).normal(0, 7, pixels.shape)  # seeded
    noisy = np.clip(pixels + noise, 0, 255).astype(np.uint8)
    return save(Image.fromarray(noisy), pictures, "noisy.jpg", quality=55)


@pytest.fixture(scope="session")
def photo_png(pictures) -> Path:
    """Photo-like picture: soft colour clouds and texture everywhere.

    Args:
        pictures: Shared folder.

    Returns:
        Path.
    """
    generator = np.random.default_rng(3)  # reproducible
    coarse = generator.integers(0, 256, (7, 9, 3), np.uint8)
    cloud = Image.fromarray(coarse).resize((540, 420), Image.BICUBIC)
    grain = generator.normal(0, 9, (420, 540, 3))  # film grain
    pixels = np.clip(np.asarray(cloud, np.float32) + grain, 0, 255)
    image = Image.fromarray(pixels.astype(np.uint8))
    return save(image.filter(ImageFilter.GaussianBlur(0.6)), pictures,
                "photo.png")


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
