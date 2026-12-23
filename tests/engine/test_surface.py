"""The live 3D surface matches the build and reuses earlier work."""
# restore old file times, change single request fields
import os
from dataclasses import replace

import numpy as np
import pytest

# shared drawings and requests
from engine_helpers import BLACK, GOLD, RED, request_for, save, top_height

# drawing and neighbourhood filters
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

# public API and the cache internals under test
from relief_anything import engine
from relief_anything.contracts import ReliefError
from relief_anything.engine import preview
from relief_anything.engine.cache import CACHE, BoundedCache

SAMPLES = 150  # probed points per comparison
CLEARANCE_PX = 7  # window of one level around a probed pixel
TEXTURE_TOLERANCE_MM = 0.1  # reduced resolution of the shading


def metal_picture(strokes: int = 0) -> Image.Image:
    """Shaded gold field with a red block on black, optionally hatched.

    Args:
        strokes: Number of short dark strokes inside the gold.

    Returns:
        RGB image.
    """
    ramp = np.linspace(0, 1, 640)[None, :, None]  # curved metal
    dark, light = np.array((170, 125, 45)), np.array((250, 215, 130))
    gold = (dark + ramp * (light - dark)).repeat(480, axis=0)
    # black frame around the metal
    image = Image.new("RGB", (800, 600), BLACK)
    image.paste(Image.fromarray(gold.astype(np.uint8)), (80, 60))
    draw = ImageDraw.Draw(image)
    draw.rectangle((120, 120, 320, 300), fill=RED)  # flat second colour
    draw.rectangle((120, 360, 320, 500), fill=BLACK)  # ink colour
    for number in range(strokes):  # fur like hatching in rows
        x, y = 360 + 55 * (number % 6), 100 + 75 * (number // 6)
        draw.line((x, y, x + 10, y + 15), fill=BLACK, width=2)
    return image


def probe_points(surface) -> list:
    """Pixels whose neighbourhood has one level, spread over the plate.

    Args:
        surface: SurfacePreview.

    Returns:
        List of (row, column).
    """
    levels = surface.levels.astype(np.int16)  # signed for the filters
    calm = (ndi.maximum_filter(levels, CLEARANCE_PX)
            == ndi.minimum_filter(levels, CLEARANCE_PX))  # away from edges
    rows, cols = np.nonzero(calm & (surface.levels != 255))
    # seeded, so every run probes the same pixels
    chosen = np.random.default_rng(5).choice(len(rows), SAMPLES, False)
    return list(zip(rows[chosen], cols[chosen], strict=True))


def height_errors(surface, model, texture_mm: float) -> tuple:
    """Differences between preview and mesh at the probed points.

    Args:
        surface: SurfacePreview.
        model: VariantModel of the same request.
        texture_mm: Texture height of the request.

    Returns:
        (errors on flat pixels, errors on textured pixels) in mm.
    """
    rows, cols = surface.levels.shape
    flat, textured = [], []  # both kinds of points
    for row, col in probe_points(surface):
        x = (col + 0.5) * surface.size_mm[0] / cols  # picture -> model
        y = (rows - row - 0.5) * surface.size_mm[1] / rows  # y points up
        # the height formula of the SurfacePreview contract
        shade = surface.texture[row, col] / 255 * texture_mm
        wanted = surface.tops_mm[surface.levels[row, col]] + shade
        # parts variant: the highest body is the visible one
        built = max(top_height(part, x, y) for part in model.plates[0].parts)
        (textured if surface.texture[row, col] else flat).append(
            abs(built - wanted))
    return np.array(flat), np.array(textured)


@pytest.mark.parametrize(("variant", "strokes"), [
    ("swap", 0), ("swap", 30), ("parts", 0)])
def test_surface_heights_match_the_mesh(tmp_path, variant, strokes):
    """Same levels, plan and texture as the real build.

    Args:
        tmp_path: Folder.
        variant: One layer variant and one parts variant.
        strokes: Engraved strokes of the picture.
    """
    path = save(metal_picture(strokes), tmp_path, "metal.png")
    # both sliders away from their defaults
    request = request_for(path, long_sides_mm=(120.0,), relief_scale=1.5,
                          texture_mm=1.0)
    surface = engine.preview_surface(path, request, variant)
    # full resolution meshes as the reference
    model = engine.build_variant(path, request, variant, lambda *step: None)
    flat, textured = height_errors(surface, model, request.texture_mm)
    assert len(flat) and len(textured), "both kinds were probed"
    assert flat.max() < 0.02
    # shading is sampled more coarsely, so it gets more slack
    assert textured.max() < TEXTURE_TOLERANCE_MM
    # the picture as a whole: size, peak, filaments and the recess level
    size = model.plates[0].size_mm
    assert surface.size_mm == pytest.approx(size[:2], abs=0.6)
    # the shading reaches the slider value on both sides
    peak = surface.tops_mm[-1] + request.texture_mm
    assert size[2] == pytest.approx(peak, abs=0.02)
    assert surface.filament_hexes == tuple(f.hex for f in model.filaments)
    colours = len(surface.filament_hexes)
    # engraving adds exactly one level to one per colour
    assert len(surface.tops_mm) == colours + (1 if strokes else 0)
    assert surface.notes == model.notes


def test_surface_picture_is_limited_and_cropped(badge_png):
    """Small picture, outside marked, flat without texture.

    Args:
        badge_png: Flat logo.
    """
    request = request_for(badge_png, long_sides_mm=(160.0,), texture_mm=0.0)
    surface = engine.preview_surface(badge_png, request, "swap", max_px=200)
    # shape and types of the contract
    assert max(surface.levels.shape) == 200
    assert surface.levels.shape == surface.texture.shape
    assert surface.levels.dtype == surface.texture.dtype == np.uint8
    assert surface.levels[0, 0] == 255, "round plate: corner is outside"
    # no texture wanted, true size kept despite the small picture
    assert not surface.texture.any()
    assert max(surface.size_mm) == pytest.approx(160.0, abs=0.01)
    assert set(np.unique(surface.levels)) <= {255, *range(8)}
    assert len(surface.level_filaments) == len(surface.tops_mm)


@pytest.mark.parametrize("max_px", [0, 5000])
def test_surface_size_limit_is_checked(badge_png, max_px):
    """Args: badge_png, max_px."""
    # too small to show anything, or above the preview limit
    with pytest.raises(ReliefError) as raised:
        engine.preview_surface(
            badge_png, request_for(badge_png), "swap", max_px)
    assert raised.value.code == "invalid_request"


def test_only_shape_changes_classify_again(monkeypatch, badge_png):
    """Heights and filament colours reuse the maps; the outline does not.

    Args:
        monkeypatch: pytest patcher.
        badge_png: Flat logo.
    """
    CACHE.clear()  # earlier tests may have classified this badge
    runs, original = [], preview.classify_plate
    monkeypatch.setattr(preview, "classify_plate",
                        lambda task: runs.append(1) or original(task))
    request = request_for(badge_png)
    first = engine.preview_surface(badge_png, request, "swap")
    # other filament colours, same image colours
    recoloured = tuple(replace(entry, filament_hex="#336699")
                       for entry in request.palette)
    for changes in ({"relief_scale": 2.0}, {"texture_mm": 0.0},
                    {"base_mm": 3.0}, {"layer_mm": 0.2},
                    {"first_layer_mm": 0.24}, {"palette": recoloured}):
        engine.preview_surface(badge_png, replace(request, **changes), "swap")
    # "parts" classifies like "swap"
    engine.preview_surface(badge_png, request, "parts")
    assert len(runs) == 1
    # the reused maps still get the new heights
    taller = engine.preview_surface(
        badge_png, replace(request, relief_scale=2.0), "swap")
    assert taller.tops_mm[-1] > first.tops_mm[-1]
    # margin and outline change the 2D picture
    engine.preview_surface(
        badge_png, replace(request, margin_mm=6.0), "swap")
    engine.preview_surface(
        badge_png, replace(request, outline="rectangle"), "swap")
    assert len(runs) == 3


def test_an_edited_file_is_read_again(tmp_path):
    """Same name, size and modification time still count as a new file.

    Args:
        tmp_path: Folder.
    """
    def draw(left: int) -> None:
        """Gold square at one of two places. Args: left edge."""
        image = Image.new("RGB", (400, 400), BLACK)
        ImageDraw.Draw(image).rectangle((left, 100, left + 99, 199), fill=GOLD)
        image.save(tmp_path / "moving.bmp.png", compress_level=0)

    draw(40)  # first version of the upload
    path = tmp_path / "moving.bmp.png"
    before_status = path.stat()
    # one palette for both versions of the file
    request = request_for(path, background="keep", outline="rectangle")
    before = engine.preview_surface(path, request, "swap")
    draw(260)  # edit in place, then fake the old times
    os.utime(path, ns=(before_status.st_atime_ns, before_status.st_mtime_ns))
    assert path.stat().st_size == before_status.st_size
    after = engine.preview_surface(path, request, "swap")
    # the square moved, so the levels must differ
    assert not np.array_equal(before.levels, after.levels)


def test_cache_stays_within_its_limits():
    """Old entries leave first; shared arrays count once and are frozen."""
    cache = BoundedCache(max_bytes=250, max_entries=3)
    block = cache.get_or_make("a", lambda: np.zeros(100, np.uint8))
    # a second entry that holds the same array
    cache.get_or_make("same", lambda: (block, block))
    assert cache.stored_bytes() == 100
    # callers cannot damage what others will read
    with pytest.raises(ValueError):
        block[0] = 1
    # three more entries force the first ones out
    for name in "bcd":
        cache.get_or_make(name, lambda: np.zeros(100, np.uint8))
    assert cache.stored_bytes() <= 250
    # asking again for the first key computes anew
    made = []
    cache.get_or_make("a", lambda: made.append(1))
    assert made, "the oldest entry was dropped"
    # a result above the budget is returned but not kept
    huge = cache.get_or_make("huge", lambda: np.zeros(999, np.uint8))
    assert huge.size == 999 and cache.stored_bytes() <= 250
