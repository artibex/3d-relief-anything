"""Preview image and the height rules."""
import io  # PNG bytes from memory
from dataclasses import replace

import numpy as np
import pytest

# shared drawings and requests
from engine_helpers import BLACK, BLUE, RED, badge, request_for, save
from PIL import Image, ImageDraw

from relief_anything import engine
from relief_anything.engine.levels import band_layers


def decode(data: bytes) -> np.ndarray:
    """Read a PNG.

    Args:
        data: PNG bytes.

    Returns:
        RGBA array.
    """
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGBA"))


def pixel(image: np.ndarray, x_share: float, y_share: float) -> tuple:
    """Colour at a relative position.

    Args:
        image: RGBA array.
        x_share: 0 to 1 from the left.
        y_share: 0 to 1 from the top.

    Returns:
        RGBA tuple.
    """
    row = int(y_share * (image.shape[0] - 1))
    return tuple(int(v) for v in image[row, int(x_share * (
        image.shape[1] - 1))])


@pytest.mark.parametrize("variant", ["two", "swap", "parts"])
def test_preview_shows_filament_colours(badge_png, variant):
    """Transparent outside, filament colours inside. Args: see fixtures."""
    request = request_for(badge_png, long_sides_mm=(160.0,))
    image = decode(engine.render_preview(badge_png, request, variant))
    assert max(image.shape[:2]) <= 1200
    # the corner lies outside the round plate
    assert pixel(image, 0.01, 0.01)[3] == 0
    used = {tuple(c) for c in image[image[..., 3] == 255][:, :3]}
    wanted = {tuple(int(c.filament_hex[i:i + 2], 16) for i in (1, 3, 5))
              for c in request.palette}
    assert used <= wanted
    # the two colour version uses both filaments
    if variant == "two":
        assert len(used) == 2
    else:
        red = pixel(image, 0.5, 0.45)
        assert red[:3] == pytest.approx(RED, abs=8) and red[3] == 255


@pytest.mark.parametrize("target", [BLACK, BLUE])
def test_merged_colour_prints_in_the_chosen_entry(badge_png, target):
    """The user decides, not the colour distance. Args: see fixtures."""
    request = request_for(badge_png, long_sides_mm=(160.0,))
    # palette entries closest to the two drawn colours
    red, chosen = (min(request.palette, key=lambda entry, want=wanted: sum(
        abs(a - b) for a, b in zip(entry.source_rgb, want, strict=True)))
        for wanted in (RED, target))
    merged = replace(chosen, merged_rgbs=(red.source_rgb,))
    palette = tuple(merged if entry is chosen else entry
                    for entry in request.palette if entry is not red)
    image = decode(engine.render_preview(
        badge_png, replace(request, palette=palette), "swap"))
    # the former red square shows the filament it was merged into
    wanted = tuple(int(chosen.filament_hex[i:i + 2], 16) for i in (1, 3, 5))
    assert pixel(image, 0.5, 0.45)[:3] == wanted


def test_preview_of_a_large_upload_is_limited(tmp_path):
    """The long side never exceeds 1200 px. Args: tmp_path."""
    path = save(badge(1800), tmp_path, "large.png")
    request = request_for(path, long_sides_mm=(400.0,))
    image = decode(engine.render_preview(path, request, "swap"))
    # large plates are shrunk to the limit
    assert 800 < max(image.shape[:2]) <= 1200


@pytest.mark.parametrize(("colour", "below", "layers"), [
    ("#FFFFFF", "#000000", 10),  # white over black: 1.2 mm
    ("#F5E642", "#C12E1F", 10),  # light yellow over red
    ("#E4BD68", "#000000", 5),  # gold covers with 0.6 mm
    ("#000000", "#FFFFFF", 5),  # dark over light covers easily
    ("#FFFFFF", "#EEEEEE", 5),  # nothing shines through
])
def test_band_thickness(colour, below, layers):
    """Light colours over dark ones need more layers. Args: parameters."""
    assert band_layers(colour, below, 0.12) == layers


def test_band_thickness_with_coarse_layers():
    """The thickness in mm is kept for other layer heights."""
    assert band_layers("#FFFFFF", "#000000", 0.2) == 6
    assert band_layers("#000000", "#FFFFFF", 0.2) == 3


def test_glints_on_shaded_gold_disappear(tmp_path):
    """A white speck on metal prints gold, a white field stays white.

    Args:
        tmp_path: Folder.
    """
    ramp = np.linspace(0, 1, 500)[None, :, None]  # soft metal shading
    dark, light = np.array((150, 105, 30)), np.array((245, 205, 120))
    metal = (dark + ramp * (light - dark)).repeat(500, axis=0)
    image = Image.new("RGB", (900, 600), (0, 0, 0))
    image.paste(Image.fromarray(metal.astype(np.uint8)), (50, 50))
    # add the two white spots
    draw = ImageDraw.Draw(image)
    draw.ellipse((290, 290, 299, 299), fill=(255, 255, 255))  # glint
    draw.rectangle((650, 50, 850, 550), fill=(255, 255, 255))  # field
    path = save(image, tmp_path, "glint.png")
    request = request_for(path, long_sides_mm=(100.0,), background="keep",
                          outline="rectangle", margin_mm=0.0)
    picture = decode(engine.render_preview(path, request, "swap"))
    glint = pixel(picture, 294 / 900, 294 / 600)  # centre of the speck
    assert glint[0] - glint[2] > 60, f"still a white dot: {glint}"
    assert pixel(picture, 750 / 900, 0.5)[:3] == (255, 255, 255)
